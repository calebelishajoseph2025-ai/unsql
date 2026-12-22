"""Transaction Coordinator and Projected Schema Baseline (INV-06, D-91, D-92).

Coordinates:
- Atomic plan preparation: all statements generated, analyzed, and approved before BEGIN.
- Deterministic schema projection for DDL (CREATE TABLE, ALTER TABLE, DROP TABLE, INDEX).
- Atomic transaction execution with per-step savepoints under a 30s cap.
- Comparison of live objects inside transaction against projected schema (fail closed on mismatch).
- Full transaction rollback upon any step failure in all_or_nothing plans.
- Short-transaction isolation per mutating step in per_step plans.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import sqlglot
from sqlglot import exp

from unsql.domain.contracts import (
    Plan,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TurnResult,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import TurnID
from unsql.engines.introspection import compute_sha256
from unsql.events.bus import EventBus
from unsql.policy.modes import ExecutionMode
from unsql.runtime.dag import PlanDAG
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingSnapshot


class UnsupportedProjectionError(Exception):
    """Raised when a DDL statement cannot be deterministically projected into SchemaSnapshot."""


def _recompute_table_fingerprint(tbl: TableMetadata) -> TableMetadata:
    """Recompute deterministic object fingerprint for TableMetadata."""
    tbl_dict = {
        "name": tbl.name,
        "columns": [c.model_dump() for c in tbl.columns],
        "constraints": [k.model_dump() for k in tbl.constraints],
        "indexes": [i.model_dump() for i in tbl.indexes],
    }
    new_fp = compute_sha256(tbl_dict)
    return tbl.model_copy(update={"object_fingerprint": new_fp})


def _recompute_schema_fingerprint(
    snapshot: SchemaSnapshot, tables: list[TableMetadata]
) -> SchemaSnapshot:
    """Recompute overall schema fingerprint given updated tables list."""
    sorted_tables = sorted(tables, key=lambda t: t.name)
    schema_dict = {
        "tables": [t.object_fingerprint for t in sorted_tables],
        "views": [v.object_fingerprint for v in snapshot.views],
        "triggers": [tr.object_fingerprint for tr in snapshot.triggers],
        "routines": [r.object_fingerprint for r in snapshot.routines],
    }
    new_schema_fp = compute_sha256(schema_dict)
    return snapshot.model_copy(
        update={
            "tables": sorted_tables,
            "schema_fingerprint": new_schema_fp,
        }
    )


def project_schema_after_statement(  # noqa: PLR0911, PLR0912, PLR0915
    snapshot: SchemaSnapshot,
    sql: str,
    dialect: str = "sqlite",
) -> SchemaSnapshot:
    """Deterministically apply analyzed statement effects to SchemaSnapshot (D-91).

    Supports:
    - CREATE TABLE: adds new TableMetadata with parsed columns.
    - ALTER TABLE ADD COLUMN: appends TableColumn to existing TableMetadata.
    - DROP TABLE: removes TableMetadata.
    - CREATE INDEX: adds TableIndex to target TableMetadata.
    - DROP INDEX: removes TableIndex from target TableMetadata.
    - DML (INSERT, UPDATE, DELETE, SELECT): leaves schema unchanged.
    - Unsupported / unprojectable constructs raise UnsupportedProjectionError.
    """
    try:
        sg_d = {"postgresql": "postgres", "mariadb": "mysql", "mssql": "tsql", "sqlserver": "tsql"}.get(dialect.lower(), dialect.lower())
        parsed = sqlglot.parse_one(sql, read=sg_d)
    except Exception as exc:
        msg = f"Failed to parse statement for projection: {exc}"
        raise UnsupportedProjectionError(msg) from exc

    if parsed is None:
        return snapshot

    # Unsupported DDL kinds fail closed per D-91
    if isinstance(parsed, exp.Command) or parsed.find(exp.Command):
        cmd_err = "Commands and triggers cannot be projected into atomic schema baseline."
        raise UnsupportedProjectionError(cmd_err)

    if isinstance(parsed, exp.Create) and str(parsed.kind).upper() not in ("TABLE", "INDEX"):
        raise UnsupportedProjectionError(
            f"CREATE {parsed.kind} cannot be projected into atomic schema baseline."
        )

    # 1. DML statements leave schema unchanged
    if isinstance(parsed, (exp.Insert, exp.Update, exp.Delete, exp.Select)):
        return snapshot

    tables_by_name = {t.name: t for t in snapshot.tables}

    # 2. CREATE TABLE
    if isinstance(parsed, exp.Create) and parsed.kind == "TABLE":
        schema_expr = parsed.this
        table_name = schema_expr.this.name if hasattr(schema_expr, "this") else schema_expr.name

        cols: list[TableColumn] = []
        pk_cols: list[str] = []

        for col_def in getattr(schema_expr, "expressions", []):
            if isinstance(col_def, exp.ColumnDef):
                col_name = col_def.this.name
                col_type = col_def.kind.sql() if col_def.kind else "TEXT"
                is_pk = bool(col_def.find(exp.PrimaryKeyColumnConstraint))
                is_not_null = bool(col_def.find(exp.NotNullColumnConstraint)) or is_pk

                if is_pk:
                    pk_cols.append(col_name)

                cols.append(
                    TableColumn(
                        name=col_name,
                        data_type=col_type,
                        nullable=not is_not_null,
                        default_value=None,
                        sensitive=False,
                    )
                )

        constraints: list[TableConstraint] = []
        if pk_cols:
            constraints.append(
                TableConstraint(
                    name=f"pk_{table_name}",
                    type="primary_key",
                    columns=sorted(pk_cols),
                )
            )

        new_tbl = TableMetadata(
            name=table_name,
            row_level_security=False,
            columns=cols,
            constraints=constraints,
            indexes=[],
            object_fingerprint="0" * 64,
        )
        new_tbl = _recompute_table_fingerprint(new_tbl)
        tables_by_name[table_name] = new_tbl
        return _recompute_schema_fingerprint(snapshot, list(tables_by_name.values()))

    # 3. ALTER TABLE ADD COLUMN
    if isinstance(parsed, exp.Alter):
        table_name = parsed.this.name
        if table_name not in tables_by_name:
            raise UnsupportedProjectionError(
                f"ALTER TABLE references non-existent table '{table_name}'."
            )

        existing_tbl = tables_by_name[table_name]
        col_defs = list(parsed.find_all(exp.ColumnDef))
        if not col_defs:
            msg = "Only ALTER TABLE ADD COLUMN is supported in projection."
            raise UnsupportedProjectionError(msg)

        updated_cols = list(existing_tbl.columns)
        for col_def in col_defs:
            col_name = col_def.this.name
            col_type = col_def.kind.sql() if col_def.kind else "TEXT"
            is_pk = bool(col_def.find(exp.PrimaryKeyColumnConstraint))
            is_not_null = bool(col_def.find(exp.NotNullColumnConstraint)) or is_pk

            updated_cols.append(
                TableColumn(
                    name=col_name,
                    data_type=col_type,
                    nullable=not is_not_null,
                    default_value=None,
                    sensitive=False,
                )
            )

        updated_tbl = existing_tbl.model_copy(update={"columns": updated_cols})
        tables_by_name[table_name] = _recompute_table_fingerprint(updated_tbl)
        return _recompute_schema_fingerprint(snapshot, list(tables_by_name.values()))

    # 4. DROP TABLE
    if isinstance(parsed, exp.Drop) and parsed.kind == "TABLE":
        tbl_node = parsed.this or parsed.find(exp.Table)
        if tbl_node:
            table_name = tbl_node.name
            tables_by_name.pop(table_name, None)
        return _recompute_schema_fingerprint(snapshot, list(tables_by_name.values()))

    # 5. CREATE INDEX
    if isinstance(parsed, exp.Create) and parsed.kind == "INDEX":
        index_node = parsed.this
        index_name = index_node.this.name
        target_table_expr = index_node.find(exp.Table)
        if target_table_expr is None or target_table_expr.name not in tables_by_name:
            raise UnsupportedProjectionError("CREATE INDEX references non-existent table.")

        target_table = target_table_expr.name
        idx_cols: list[str] = [col.this.name for col in index_node.find_all(exp.Column)]
        new_idx = TableIndex(
            name=index_name,
            columns=idx_cols,
            unique=parsed.args.get("unique", False),
            partial=False,
        )
        existing_tbl = tables_by_name[target_table]
        updated_indexes = [*list(existing_tbl.indexes), new_idx]
        updated_tbl = existing_tbl.model_copy(update={"indexes": updated_indexes})
        tables_by_name[target_table] = _recompute_table_fingerprint(updated_tbl)
        return _recompute_schema_fingerprint(snapshot, list(tables_by_name.values()))

    # 6. DROP INDEX
    if isinstance(parsed, exp.Drop) and parsed.kind == "INDEX":
        tbl_node = parsed.find(exp.Table)
        index_name = (
            parsed.this.name
            if parsed.this is not None
            else (tbl_node.name if tbl_node is not None else None)
        )
        if index_name:
            for t_name, tbl in list(tables_by_name.items()):
                remaining = [i for i in tbl.indexes if i.name != index_name]
                if len(remaining) != len(tbl.indexes):
                    updated_tbl = tbl.model_copy(update={"indexes": remaining})
                    tables_by_name[t_name] = _recompute_table_fingerprint(updated_tbl)
        return _recompute_schema_fingerprint(snapshot, list(tables_by_name.values()))

    raise UnsupportedProjectionError(f"Unsupported DDL construct for schema projection: {sql}")


class TransactionCoordinator:
    """Coordinates atomic plans and per-step transaction strategies (D-91)."""

    def __init__(
        self,
        gateway: ExecutionGateway,
        *,
        event_bus: EventBus | None = None,
    ) -> None:
        self.gateway = gateway
        self.event_bus = event_bus

    def check_atomic_eligibility(self, plan: Plan) -> None:
        """Validate whether a plan is eligible for all_or_nothing transaction (D-91)."""
        adapter = self.gateway.adapter
        caps = adapter.capabilities

        if not caps.transactions or not caps.savepoints:
            raise PolicyError(
                f"Engine '{caps.engine_type}' does not support transactions or savepoints. "
                "Plan must use 'per_step'.",
                error_code=ErrorCode.POLICY_DENIED,
            )

        if any(step.consumes_prior_results for step in plan.steps):
            raise PolicyError(
                "Plan consumes prior runtime results and cannot run as all_or_nothing. "
                "Use 'per_step'.",
                error_code=ErrorCode.POLICY_DENIED,
            )

        has_ddl = any(
            step.category in ("structural", "destructive_structural") for step in plan.steps
        )
        if has_ddl and not caps.ddl_transactions:
            raise PolicyError(
                f"Engine '{caps.engine_type}' does not support transactional DDL. "
                "Plan must use 'per_step'.",
                error_code=ErrorCode.POLICY_DENIED,
            )

    def execute_atomic_plan(
        self,
        plan: Plan,
        grounding: GroundingSnapshot,
        step_sql_map: dict[str, str],
        *,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
    ) -> TurnResult:
        """Execute all_or_nothing plan inside a single transaction with savepoints (D-91)."""
        self.check_atomic_eligibility(plan)
        tid = turn_id or TurnID.generate().value
        start_time = time.perf_counter()
        adapter = self.gateway.adapter
        dag = PlanDAG(plan)
        dialect = adapter.context.engine

        topo_order = [s.step_id for s in dag.topological_order()]

        # 1. Deterministic projected schema baseline calculation
        current_projection = grounding.schema_snapshot
        projected_schemas: dict[str, SchemaSnapshot] = {}

        for sid in topo_order:
            raw_sql = step_sql_map[sid]
            projected_schemas[sid] = current_projection
            current_projection = project_schema_after_statement(
                current_projection, raw_sql, dialect=dialect
            )

        # 2. Begin atomic transaction
        adapter.begin()
        step_results: list[dict[str, Any]] = []

        try:
            for sid in topo_order:
                step = dag.step_map[sid]
                raw_sql = step_sql_map[sid]
                expected_proj = projected_schemas[sid]

                # Check live state inside transaction against expected projection
                live_snapshot = adapter.introspect()
                for tgt in step.targets:
                    live_t = next((t for t in live_snapshot.tables if t.name == tgt.name), None)
                    proj_t = next((t for t in expected_proj.tables if t.name == tgt.name), None)
                    if (live_t is None) != (proj_t is None):
                        raise PolicyError(
                            f"Live state mismatch inside transaction for target '{tgt.name}'.",
                            error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                        )
                    if live_t and proj_t and live_t.object_fingerprint != proj_t.object_fingerprint:
                        raise PolicyError(
                            f"Live state fingerprint mismatch for target '{tgt.name}'.",
                            error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                        )

                # Step-level savepoint (D-91)
                clean_sid = sid.replace("-", "_")
                sp_name = f"sp_{clean_sid}"
                adapter.create_savepoint(sp_name)

                try:
                    gw_resp = self.gateway.execute(
                        raw_sql,
                        step_id=sid,
                        turn_id=tid,
                        mode=mode,
                        postconditions=step.postconditions,
                        require_verification=True,
                        transactional=True,
                    )
                    if gw_resp.status != "ok":
                        err_text = (
                            (gw_resp.result.error_message if gw_resp.result else None)
                            or gw_resp.error_code
                            or "Execution error"
                        )
                        raise PolicyError(
                            err_text,
                            error_code=ErrorCode.POLICY_DENIED,
                        )
                    adapter.release_savepoint(sp_name)
                    step_results.append(
                        {
                            "step_id": sid,
                            "status": "ok",
                            "rows_affected": gw_resp.rows_affected,
                            "rows": gw_resp.rows,
                            "columns": gw_resp.columns,
                        }
                    )
                except Exception as step_exc:
                    adapter.rollback_savepoint(sp_name)
                    raise step_exc

            # Commit entire atomic transaction
            adapter.commit()
            dur = (time.perf_counter() - start_time) * 1000.0
            return TurnResult(
                turn_id=tid,
                session_id=self.gateway.session_id,
                summary=f"Atomic plan {plan.plan_id} completed successfully.",
                plan_id=plan.plan_id,
                outcome="Success",
                step_results=step_results,
                duration_ms=round(dur, 2),
            )
        except Exception as exc:
            # Full rollback on any step failure (D-91)
            adapter.rollback()
            dur = (time.perf_counter() - start_time) * 1000.0
            rolled_back_results = [
                {
                    "step_id": sid,
                    "status": "rolled_back",
                    "error": str(exc),
                }
                for sid in topo_order
            ]
            return TurnResult(
                turn_id=tid,
                session_id=self.gateway.session_id,
                summary=f"Atomic plan {plan.plan_id} failed and was completely rolled back: {exc}",
                plan_id=plan.plan_id,
                outcome="Failed",
                step_results=rolled_back_results,
                duration_ms=round(dur, 2),
            )

    def execute_per_step_plan(  # noqa: PLR0912
        self,
        plan: Plan,
        grounding: GroundingSnapshot,
        step_sql_map: dict[str, str],
        *,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
    ) -> TurnResult:
        """Execute plan with short transactions per mutating step (D-91)."""
        tid = turn_id or TurnID.generate().value
        start_time = time.perf_counter()
        adapter = self.gateway.adapter
        dag = PlanDAG(plan)

        completed_ids: set[str] = set()
        failed_ids: set[str] = set()
        step_results: list[dict[str, Any]] = []

        while True:
            ready_ids = dag.get_ready_step_ids(completed=completed_ids, failed=failed_ids)
            if not ready_ids:
                break

            for sid in ready_ids:
                step = dag.step_map[sid]
                raw_sql = step_sql_map[sid]
                is_mutation = step.category in (
                    "bounded_write",
                    "broad_write",
                    "structural",
                    "destructive_structural",
                )

                if is_mutation:
                    adapter.begin()

                try:
                    gw_resp = self.gateway.execute(
                        raw_sql,
                        step_id=sid,
                        turn_id=tid,
                        mode=mode,
                        postconditions=step.postconditions,
                        require_verification=True,
                        transactional=is_mutation,
                    )
                    if gw_resp.status != "ok":
                        err_text = (
                            (gw_resp.result.error_message if gw_resp.result else None)
                            or gw_resp.error_code
                            or "Execution error"
                        )
                        raise PolicyError(
                            err_text,
                            error_code=ErrorCode.POLICY_DENIED,
                        )

                    if is_mutation:
                        adapter.commit()

                    completed_ids.add(sid)
                    step_results.append(
                        {
                            "step_id": sid,
                            "status": "ok",
                            "rows_affected": gw_resp.rows_affected,
                            "rows": gw_resp.rows,
                            "columns": gw_resp.columns,
                        }
                    )
                except Exception as step_exc:
                    if is_mutation:
                        adapter.rollback()
                    failed_ids.add(sid)
                    step_results.append(
                        {
                            "step_id": sid,
                            "status": "error",
                            "error": str(step_exc),
                        }
                    )
                    if plan.failure_policy == "stop_on_first_error":
                        break

            if plan.failure_policy == "stop_on_first_error" and failed_ids:
                break

        # Cascade invalidation
        blocked_ids = dag.get_blocked_step_ids(failed_ids)
        for bid in blocked_ids:
            step_results.append(
                {
                    "step_id": bid,
                    "status": "blocked_by_failure",
                    "rows_affected": 0,
                    "error": "Step was blocked_by_failure",
                }
            )

        dur = (time.perf_counter() - start_time) * 1000.0
        outcome: Literal["Success", "Partial", "Failed"]
        if len(completed_ids) == len(plan.steps):
            outcome = "Success"
            summary = f"Plan {plan.plan_id} completed successfully."
        elif completed_ids:
            outcome = "Partial"
            summary = (
                f"Plan {plan.plan_id} partially completed "
                f"({len(completed_ids)}/{len(plan.steps)} steps)."
            )
        else:
            outcome = "Failed"
            summary = f"Plan {plan.plan_id} execution failed."

        return TurnResult(
            turn_id=tid,
            session_id=self.gateway.session_id,
            summary=summary,
            plan_id=plan.plan_id,
            outcome=outcome,
            step_results=step_results,
            duration_ms=round(dur, 2),
        )
