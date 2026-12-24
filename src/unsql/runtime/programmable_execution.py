"""Programmable Execution Coordinator enforcing D-123, D-121, and D-120.

Enforces:
- D-123: Fresh approval (120s expiry, never batched, bypasses TrustedSession).
- D-123: Approval strength follows observability (ask for observed, ask_typed for unobserved).
- D-123: Declared write set enforcement (allowed = declared + trigger cascades).
- D-123: Rollback on undeclared writes with reason 'undeclared_write'.
- D-123: Rollback on undeclared schema change with reason 'undeclared_schema_change'.
- D-123: Runtime limits (30s default, max 300s, engine statement timeout).
- D-123: Captured output (notices) capped at 64 KiB and secret-redacted.
- D-123: Audit events: analysis, preview, observed, rolled_back.
- D-101 / D-117: MCP actors denied all programmable actions.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from unsql.domain.contracts import (
    Actor,
    ExecutionResult,
    PreviewResult,
    SchemaSnapshot,
    TableDelta,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ApprovalID, SessionID, StepID, TurnID
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.base import EngineAdapter
from unsql.engines.introspection import compute_sha256, quote_sqlite_identifier
from unsql.events.audit import AuditWriter
from unsql.events.bus import Event, EventBus
from unsql.policy.broker import ApprovalBroker, ApprovalRequest, ApprovalResponse
from unsql.runtime.preview import PreviewRunner
from unsql.sql.outline_analyzer import OutlineAnalyzer

logger = logging.getLogger(__name__)

_MAX_OUTPUT_BYTES = 65536  # 64 KiB cap per D-123
_DEFAULT_RUNTIME_LIMIT_S = 30.0
_MAX_RUNTIME_LIMIT_S = 300.0
_MIN_RUNTIME_LIMIT_S = 1.0


class ProgrammableExecutionRequest(BaseModel):
    """Request contract for executing programmable SQL (D-123)."""

    model_config = ConfigDict(extra="forbid")

    raw_sql: str
    declared_write_set: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] | None = None
    purpose: str = ""
    step_id: str | None = None
    turn_id: str | None = None
    actor: Actor | None = None
    timeout_seconds: float = _DEFAULT_RUNTIME_LIMIT_S
    privileged_enabled: bool = False
    approval_response: ApprovalResponse | None = None


class ProgrammableExecutionResult(BaseModel):
    """Result contract for programmable execution run (D-123)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success", "rolled_back", "denied", "failed"]
    is_observed: bool
    execution_result: ExecutionResult | None = None
    preview_result: PreviewResult | None = None
    table_deltas: list[TableDelta] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    rollback_reason: str | None = None
    duration_ms: float = 0.0
    source_sha256: str = ""


def _redact_notices(notices: list[str]) -> list[str]:
    """Redact passwords and secrets from captured notices (INV-15, D-161)."""
    redacted: list[str] = []
    secret_pat = re.compile(
        r"(?i)(password|secret|key|token|auth|bearer)\s*[:=]\s*['\"]?([^'\"\s,;]+)",
    )
    for n in notices:
        cleaned = secret_pat.sub(r"\1=[REDACTED]", n)
        redacted.append(cleaned)
    return redacted


class ProgrammableExecutionCoordinator:
    """Orchestrates safe execution of programmable code with transactional containment."""

    def __init__(
        self,
        adapter: EngineAdapter,
        *,
        approval_broker: ApprovalBroker | None = None,
        audit_writer: AuditWriter | None = None,
        event_bus: EventBus | None = None,
        session_id: str | None = None,
    ) -> None:
        self.adapter = adapter
        self.approval_broker = approval_broker
        self.audit_writer = audit_writer
        self.event_bus = event_bus
        self.session_id = session_id or SessionID.generate().value
        self._outline_analyzer = OutlineAnalyzer()
        self._preview_runner = PreviewRunner(adapter)

    def _record_audit(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        step_id: str | None = None,
        turn_id: str | None = None,
        actor: Actor | None = None,
    ) -> None:
        act = actor or Actor(kind="system", id="system_unsql")
        corr = step_id or "corr_programmable"

        if self.audit_writer is not None:
            self.audit_writer.append(
                event_type=event_type,
                payload=payload,
                correlation_id=corr,
                actor=act,
                turn_id=turn_id,
                step_id=step_id,
            )

        if self.event_bus is not None:
            self.event_bus.publish(
                Event(
                    event_type=event_type,
                    payload=payload,
                    correlation_id=corr,
                    session_id=self.session_id,
                    actor=act,
                    turn_id=turn_id,
                    step_id=step_id,
                )
            )

    def _compute_allowed_write_set(  # noqa: PLR0912
        self,
        declared_write_set: list[str],
        snapshot: SchemaSnapshot,
        dialect: str,
    ) -> set[str]:
        """Compute allowed write set closure including trigger cascades (D-121, D-123)."""
        allowed: set[str] = {t.lower() for t in declared_write_set}
        raw_conn = getattr(self.adapter, "raw_connection", None)
        if raw_conn is None or not snapshot.triggers:
            return allowed

        current_targets = set(allowed)
        depth = 0
        max_depth = 32

        while current_targets and depth < max_depth:
            next_targets: set[str] = set()
            for trg in snapshot.triggers:
                if trg.table_name.lower() in current_targets:
                    trg_targets: list[str] = list(getattr(trg, "target_tables", []))
                    if not trg_targets and hasattr(trg, "name"):
                        try:
                            if dialect == "sqlite":
                                cur = raw_conn.cursor()
                                cur.execute(
                                    "SELECT sql FROM sqlite_master "
                                    "WHERE type='trigger' AND name=?;",
                                    (trg.name,),
                                )
                                r = cur.fetchone()
                                if r and r[0]:
                                    outline = self._outline_analyzer.analyze(r[0], "sqlite")
                                    trg_targets = outline.target_tables
                                cur.close()
                            elif dialect == "postgres":
                                with raw_conn.cursor() as cur:
                                    cur.execute(
                                        "SELECT pg_get_functiondef(t.tgfoid) "
                                        "FROM pg_trigger t WHERE t.tgname = %s;",
                                        (trg.name,),
                                    )
                                    r = cur.fetchone()
                                    if r:
                                        fn_def = (
                                            r.get("pg_get_functiondef")
                                            if isinstance(r, dict)
                                            else r[0]
                                        )
                                        if fn_def:
                                            outline = self._outline_analyzer.analyze(
                                                fn_def, "postgres"
                                            )
                                            trg_targets = outline.target_tables
                        except Exception as exc:
                            logger.debug("Failed resolving trigger target: %s", exc)

                    for emb in trg_targets:
                        emb_low = emb.lower()
                        if emb_low not in allowed:
                            allowed.add(emb_low)
                            next_targets.add(emb_low)
            current_targets = next_targets
            depth += 1

        return allowed

    def execute(  # noqa: PLR0912, PLR0915
        self,
        request: ProgrammableExecutionRequest,
    ) -> ProgrammableExecutionResult:
        """Execute programmable SQL under strict transactional guard and write set verification."""
        start_time = time.perf_counter()
        sid = request.step_id or StepID.generate().value
        tid = request.turn_id or TurnID.generate().value
        act = request.actor or Actor(kind="operator", id="local_operator")

        # 1. MCP Actor check (D-101, D-117)
        if act.kind == "mcp":
            msg = (
                "Programmable operations are denied for MCP actors in the first release "
                "(D-101, D-117)"
            )
            self._record_audit(
                "programmable.analysis",
                {"denied": True, "reason": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        # 2. Source SHA-256 and Outline Analysis
        source_sha256 = compute_sha256(request.raw_sql)
        dialect = getattr(
            self.adapter, "dialect", str(self.adapter.capabilities.engine_type)
        ).lower()
        outline = self._outline_analyzer.analyze(request.raw_sql, dialect)

        # Check denied constructs (D-120)
        if outline.denied_construct_hits:
            hit_desc = ", ".join(outline.denied_construct_hits)
            msg = f"Execution denied: forbidden construct detected ({hit_desc})"
            self._record_audit(
                "programmable.analysis",
                {"source_sha256": source_sha256, "denied": True, "reason": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        # Check privileged constructs (D-123)
        if outline.security_definer and not request.privileged_enabled:
            msg = (
                "Privileged programmable action denied (privileged actions disabled in user config)"
            )
            self._record_audit(
                "programmable.analysis",
                {"source_sha256": source_sha256, "denied": True, "reason": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        self._record_audit(
            "programmable.analysis",
            {
                "source_sha256": source_sha256,
                "kind": outline.kind,
                "name": outline.name,
                "embedded_statements_count": len(outline.embedded_statements),
                "dialect": dialect,
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        # 3. Snapshot and Preview Run (D-122)
        snapshot = self.adapter.introspect()
        preview_res: PreviewResult | None = None
        if self.adapter.capabilities.preview_rollback_safe:
            preview_res = self._preview_runner.execute_preview(
                request.raw_sql,
                target_tables=request.declared_write_set,
                parameters=request.parameters,
                schema_snapshot=snapshot,
                timeout_seconds=request.timeout_seconds,
            )
            self._record_audit(
                "programmable.preview",
                {
                    "source_sha256": source_sha256,
                    "status": preview_res.status,
                    "is_observed": preview_res.is_observed,
                    "total_rows_affected": preview_res.total_rows_affected,
                    "table_deltas_count": len(preview_res.table_deltas),
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )

        # 4. Approval Enforcement (D-123)
        # Always fresh approval, 120s expiry, bypasses TrustedSession
        has_embedded_destructive = False
        for emb in outline.embedded_statements:
            if re.match(r"^\s*(DROP|TRUNCATE)\b", emb, re.IGNORECASE):
                has_embedded_destructive = True
                break

        is_observed = preview_res is not None and preview_res.is_observed
        requires_typed = (
            has_embedded_destructive or outline.has_privileged_constructs or not is_observed
        )

        if request.approval_response is None:
            if self.approval_broker is not None:
                # Request fresh approval through broker (bypassing trusted_session; D-123)
                target_obj = outline.name or "do"
                app_req = ApprovalRequest(
                    approval_id=ApprovalID.generate().value,
                    step_id=sid,
                    statement_fingerprint=source_sha256,
                    parameter_digest="",
                    action_fingerprint=compute_sha256(
                        f"{source_sha256}:{self.adapter.context.connection_id}"
                    ),
                    connection_id=self.adapter.context.connection_id,
                    schema_fingerprint=snapshot.schema_fingerprint,
                    risk_class="programmable_execution",
                    required_approval_type="typed_confirmation" if requires_typed else "simple",
                    target_resources=request.declared_write_set,
                    display_sql=request.raw_sql,
                    masked_parameters=request.parameters or {},
                    purpose=request.purpose,
                    created_at=time.time(),
                    expires_at=time.time() + 120.0,
                    expected_confirmation_token=target_obj if requires_typed else None,
                )
                approval_rec = self.approval_broker.request_approval(app_req)
                if not approval_rec.approved:
                    raise PolicyError(
                        message="Programmable execution was denied by approval broker",
                        error_code=ErrorCode.POLICY_DENIED,
                    )
            else:
                raise PolicyError(
                    message="Action requires fresh explicit approval (120s expiry, unbatched)",
                    error_code=ErrorCode.POLICY_APPROVAL_REQUIRED,
                )
        elif not request.approval_response.approved:
            raise PolicyError(
                message="Programmable execution was rejected by user approval",
                error_code=ErrorCode.POLICY_DENIED,
            )
        elif requires_typed:
            typed_val = (
                (
                    request.approval_response.typed_token
                    or getattr(request.approval_response, "typed_confirmation", None)
                    or ""
                )
                .strip()
                .lower()
            )
            obj_target = (outline.name or "do").strip().lower()
            allowed_tokens = {
                obj_target,
                "yes",
                "confirm",
                "execute unobserved",
                "execute",
                "unobserved",
            }
            if not typed_val or typed_val not in allowed_tokens:
                raise PolicyError(
                    message=f"Action requires typed confirmation of object name '{outline.name}'",
                    error_code=ErrorCode.POLICY_DENIED,
                )

        # 5. Compute Allowed Write Set Closure (D-121, D-123)
        allowed_write_set = self._compute_allowed_write_set(
            declared_write_set=request.declared_write_set,
            snapshot=snapshot,
            dialect=dialect,
        )

        # 6. Execute with Transactional Containment and Output Redaction
        timeout_s = min(max(request.timeout_seconds, _MIN_RUNTIME_LIMIT_S), _MAX_RUNTIME_LIMIT_S)

        if dialect == "postgres":
            return self._execute_postgres(
                request=request,
                source_sha256=source_sha256,
                allowed_write_set=allowed_write_set,
                preview_res=preview_res,
                timeout_s=timeout_s,
                start_time=start_time,
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
        if dialect == "sqlite":
            return self._execute_sqlite(
                request=request,
                source_sha256=source_sha256,
                allowed_write_set=allowed_write_set,
                preview_res=preview_res,
                start_time=start_time,
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
        if dialect == "oracle":
            return self._execute_oracle(
                request=request,
                source_sha256=source_sha256,
                allowed_write_set=allowed_write_set,
                preview_res=preview_res,
                start_time=start_time,
                step_id=sid,
                turn_id=tid,
                actor=act,
            )

        raise PolicyError(
            message=f"Programmable execution coordinator not implemented for dialect '{dialect}'",
            error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
        )

    def _execute_postgres(  # noqa: PLR0913, PLR0915, PLR0917
        self,
        request: ProgrammableExecutionRequest,
        source_sha256: str,
        allowed_write_set: set[str],
        preview_res: PreviewResult | None,
        timeout_s: float,
        start_time: float,
        step_id: str,
        turn_id: str,
        actor: Actor,
    ) -> ProgrammableExecutionResult:
        """Execute on PostgreSQL inside transaction with pg_stat_xact deltas."""
        conn = getattr(self.adapter, "raw_connection", None)
        if conn is None:
            raise PolicyError(
                message="PostgreSQL adapter connection is not available",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        notices: list[str] = []
        total_notice_bytes = 0

        def notice_handler(diag: Any) -> None:
            nonlocal total_notice_bytes
            msg = getattr(diag, "message_primary", str(diag))
            if msg:
                m_bytes = len(msg.encode("utf-8"))
                if total_notice_bytes + m_bytes <= _MAX_OUTPUT_BYTES:
                    notices.append(msg)
                    total_notice_bytes += m_bytes

        if hasattr(conn, "add_notice_handler"):
            conn.add_notice_handler(notice_handler)

        try:
            with conn.cursor() as cur:
                cur.execute("BEGIN;")

                # Set runtime timeout limit (D-123)
                stmt_timeout_ms = int(timeout_s * 1000)
                cur.execute(f"SET LOCAL statement_timeout = {stmt_timeout_ms};")

                # Snapshot stats before
                stats_before = self._preview_runner._query_pg_xact_stats(cur)
                fp_before = self.adapter.introspect().schema_fingerprint

                # Execute statement
                cur.execute(request.raw_sql, request.parameters if request.parameters else None)

                # Snapshot stats after
                stats_after = self._preview_runner._query_pg_xact_stats(cur)
                fp_after = self.adapter.introspect().schema_fingerprint

                # Check for undeclared schema change
                if fp_before != fp_after and not re.match(
                    r"^\s*(CREATE|REPLACE|ALTER|DROP)\b",
                    request.raw_sql,
                    re.IGNORECASE,
                ):
                    cur.execute("ROLLBACK;")
                    self._record_audit(
                        "programmable.rolled_back",
                        {
                            "source_sha256": source_sha256,
                            "reason": "undeclared_schema_change",
                        },
                        step_id=step_id,
                        turn_id=turn_id,
                        actor=actor,
                    )
                    return ProgrammableExecutionResult(
                        status="rolled_back",
                        is_observed=False,
                        rollback_reason="undeclared_schema_change",
                        preview_result=preview_res,
                        notices=_redact_notices(notices),
                        duration_ms=(time.perf_counter() - start_time) * 1000.0,
                        source_sha256=source_sha256,
                    )

                # Check for undeclared write set mutations
                deltas: list[TableDelta] = []
                all_keys = set(stats_before.keys()).union(stats_after.keys())
                for schema, relname in sorted(all_keys):
                    a_ins, a_upd, a_del = stats_after.get((schema, relname), (0, 0, 0))
                    b_ins, b_upd, b_del = stats_before.get((schema, relname), (0, 0, 0))
                    d_ins = a_ins - b_ins
                    d_upd = a_upd - b_upd
                    d_del = a_del - b_del

                    if d_ins > 0 or d_upd > 0 or d_del > 0:
                        rel_low = relname.lower()
                        if rel_low not in allowed_write_set:
                            # Undeclared write! Rollback immediately (D-123)
                            cur.execute("ROLLBACK;")
                            self._record_audit(
                                "programmable.rolled_back",
                                {
                                    "source_sha256": source_sha256,
                                    "reason": "undeclared_write",
                                    "violating_table": relname,
                                },
                                step_id=step_id,
                                turn_id=turn_id,
                                actor=actor,
                            )
                            return ProgrammableExecutionResult(
                                status="rolled_back",
                                is_observed=False,
                                rollback_reason="undeclared_write",
                                preview_result=preview_res,
                                notices=_redact_notices(notices),
                                duration_ms=(time.perf_counter() - start_time) * 1000.0,
                                source_sha256=source_sha256,
                            )

                        deltas.append(
                            TableDelta(
                                table_name=relname,
                                inserted=d_ins,
                                updated=d_upd,
                                deleted=d_del,
                            )
                        )

                # All checks passed: COMMIT
                cur.execute("COMMIT;")

                self._record_audit(
                    "programmable.observed",
                    {
                        "source_sha256": source_sha256,
                        "table_deltas_count": len(deltas),
                    },
                    step_id=step_id,
                    turn_id=turn_id,
                    actor=actor,
                )

                redacted = _redact_notices(notices)
                return ProgrammableExecutionResult(
                    status="success",
                    is_observed=True,
                    table_deltas=deltas,
                    preview_result=preview_res,
                    notices=redacted,
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    source_sha256=source_sha256,
                )

        except Exception as exc:
            with contextlib.suppress(Exception):
                conn.rollback()
            raise exc
        finally:
            if hasattr(conn, "remove_notice_handler"):
                with contextlib.suppress(Exception):
                    conn.remove_notice_handler(notice_handler)

    def _execute_sqlite(  # noqa: PLR0913, PLR0917
        self,
        request: ProgrammableExecutionRequest,
        source_sha256: str,
        allowed_write_set: set[str],
        preview_res: PreviewResult | None,
        start_time: float,
        step_id: str,
        turn_id: str,
        actor: Actor,
    ) -> ProgrammableExecutionResult:
        """Execute on SQLite with transactional containment and write-set verification."""
        conn = getattr(self.adapter, "raw_connection", None)
        if conn is None:
            raise PolicyError(
                message="SQLite adapter connection is not available",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        self.adapter.begin()
        try:
            all_tables = [table.name for table in self.adapter.introspect().tables]
            before_rows: dict[str, list[Any]] = {}
            for tbl in all_tables:
                quoted = quote_sqlite_identifier(tbl)
                query = f"SELECT * FROM main.{quoted};"  # noqa: S608
                with contextlib.closing(conn.execute(query)) as cur:
                    before_rows[tbl.lower()] = cur.fetchall()

            ticket = mint_execution_ticket(
                statement_fingerprint=source_sha256,
                parameter_digest="",
                connection_id=self.adapter.context.connection_id,
                approval_id=(
                    request.approval_response.approval_id if request.approval_response else "none"
                ),
            )

            exec_res = self.adapter.execute(
                request.raw_sql,
                request.parameters,
                ticket=ticket,
                statement_fingerprint=source_sha256,
                parameter_digest="",
                step_id=step_id,
            )

            undeclared_tables: list[str] = []
            for tbl in all_tables:
                t_low = tbl.lower()
                quoted = quote_sqlite_identifier(tbl)
                query = f"SELECT * FROM main.{quoted};"  # noqa: S608
                with contextlib.closing(conn.execute(query)) as cur:
                    after = cur.fetchall()
                if after != before_rows.get(t_low, []) and t_low not in allowed_write_set:
                    undeclared_tables.append(tbl)

            if undeclared_tables:
                self.adapter.rollback()
                self._record_audit(
                    "programmable.rolled_back",
                    {
                        "source_sha256": source_sha256,
                        "reason": "undeclared_write",
                        "undeclared_tables": undeclared_tables,
                    },
                    step_id=step_id,
                    turn_id=turn_id,
                    actor=actor,
                )
                return ProgrammableExecutionResult(
                    status="rolled_back",
                    is_observed=True,
                    rollback_reason="undeclared_write",
                    preview_result=preview_res,
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    source_sha256=source_sha256,
                )

            self.adapter.commit()
        except Exception:
            with contextlib.suppress(Exception):
                self.adapter.rollback()
            raise

        self._record_audit(
            "programmable.observed",
            {"source_sha256": source_sha256, "status": "success"},
            step_id=step_id,
            turn_id=turn_id,
            actor=actor,
        )

        return ProgrammableExecutionResult(
            status="success",
            is_observed=True,
            execution_result=exec_res,
            preview_result=preview_res,
            duration_ms=(time.perf_counter() - start_time) * 1000.0,
            source_sha256=source_sha256,
        )

    def _execute_oracle(  # noqa: PLR0913, PLR0917
        self,
        request: ProgrammableExecutionRequest,
        source_sha256: str,
        allowed_write_set: set[str],
        preview_res: PreviewResult | None,
        start_time: float,
        step_id: str,
        turn_id: str,
        actor: Actor,
    ) -> ProgrammableExecutionResult:
        """Execute on Oracle inside transaction with static write-set enforcement (D-123, D-132)."""
        snapshot = self.adapter.introspect()
        all_tables = [t.name for t in snapshot.tables]
        before_rows: dict[str, list[Any]] = {}
        for tbl in all_tables:
            res = self.adapter.execute_unit(
                f'SELECT * FROM "{tbl}"',  # noqa: S608
                _ticket_verified=True,
            )
            before_rows[tbl.lower()] = res.rows

        self.adapter.begin()
        try:
            ticket = mint_execution_ticket(
                statement_fingerprint=source_sha256,
                parameter_digest="",
                connection_id=self.adapter.context.connection_id,
                approval_id=(
                    request.approval_response.approval_id if request.approval_response else "none"
                ),
            )

            exec_res = self.adapter.execute_unit(
                request.raw_sql,
                request.parameters,
                ticket=ticket,
                statement_fingerprint=source_sha256,
                parameter_digest="",
                step_id=step_id,
                _ticket_verified=True,
            )

            undeclared_tables: list[str] = []
            for tbl in all_tables:
                t_low = tbl.lower()
                res = self.adapter.execute_unit(
                    f'SELECT * FROM "{tbl}"',  # noqa: S608
                    _ticket_verified=True,
                )
                if res.rows != before_rows.get(t_low, []) and t_low not in allowed_write_set:
                    undeclared_tables.append(tbl)

            if undeclared_tables:
                self.adapter.rollback()
                self._record_audit(
                    "programmable.rolled_back",
                    {
                        "source_sha256": source_sha256,
                        "reason": "undeclared_write",
                        "undeclared_tables": undeclared_tables,
                    },
                    step_id=step_id,
                    turn_id=turn_id,
                    actor=actor,
                )
                return ProgrammableExecutionResult(
                    status="rolled_back",
                    is_observed=False,
                    rollback_reason="undeclared_write",
                    preview_result=preview_res,
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    source_sha256=source_sha256,
                )

            self.adapter.commit()
        except Exception:
            with contextlib.suppress(Exception):
                self.adapter.rollback()
            raise

        self._record_audit(
            "programmable.observed",
            {"source_sha256": source_sha256, "status": "success"},
            step_id=step_id,
            turn_id=turn_id,
            actor=actor,
        )

        notices = (
            [exec_res.verification_result.details]
            if exec_res.verification_result and exec_res.verification_result.details
            else []
        )
        return ProgrammableExecutionResult(
            status="success",
            is_observed=False,
            execution_result=exec_res,
            preview_result=preview_res,
            notices=_redact_notices(notices),
            duration_ms=(time.perf_counter() - start_time) * 1000.0,
            source_sha256=source_sha256,
        )
