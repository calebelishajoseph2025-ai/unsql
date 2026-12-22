"""Capability-aware atomic import execution, rollback recovery, and rejected rows (Packet 9.5).

Implements D-98, INV-02, INV-04, INV-10, and INV-11.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from unsql.domain.contracts import Actor, ExecutionResult
from unsql.domain.errors import ErrorCode, UnsqlError, ValidationError
from unsql.domain.ids import generate_id
from unsql.io.import_planner import ImportPlanBundle, RejectedImportRow
from unsql.io.paths import PathPolicy, resolve_export_path
from unsql.runtime.gateway import ExecutionGateway


@dataclass(frozen=True)
class AtomicityAssessment:
    """Pre-execution capability assessment for an import plan (ROADMAP 9.5)."""

    engine: str
    has_ddl_steps: bool
    transactional_ddl_supported: bool
    savepoints_supported: bool
    is_fully_atomic: bool
    disclosure: str


@dataclass(frozen=True)
class ImportExecutionReport:
    """Comprehensive execution outcome report for a file import (D-98)."""

    plan_id: str
    table_name: str
    status: Literal["committed", "rolled_back", "partial_non_atomic", "failed"]
    atomicity: AtomicityAssessment
    rows_read: int
    rows_inserted: int
    rows_rejected: int
    rejected_rows_file: Path | None = None
    step_results: list[ExecutionResult] = field(default_factory=list)
    error_message: str | None = None


def assess_import_atomicity(
    gateway: ExecutionGateway,
    bundle: ImportPlanBundle,
) -> AtomicityAssessment:
    """Assess whether the import plan can run in a single atomic transaction (ROADMAP 9.5)."""
    caps = gateway.context.capabilities
    engine = gateway.context.engine
    has_ddl = any(
        step.category in ("structural", "destructive_structural") for step in bundle.plan.steps
    )

    if has_ddl and not caps.transactional_ddl:
        return AtomicityAssessment(
            engine=engine,
            has_ddl_steps=True,
            transactional_ddl_supported=False,
            savepoints_supported=caps.savepoints,
            is_fully_atomic=False,
            disclosure=(
                f"Non-atomic DDL disclosure: engine '{engine}' does not support "
                "transactional DDL. CREATE/DROP TABLE steps will auto-commit and "
                "cannot be rolled back if a subsequent INSERT batch fails."
            ),
        )

    return AtomicityAssessment(
        engine=engine,
        has_ddl_steps=has_ddl,
        transactional_ddl_supported=caps.transactional_ddl,
        savepoints_supported=caps.savepoints,
        is_fully_atomic=True,
        disclosure=(
            f"Full single-transaction atomicity on engine '{engine}': "
            "all DDL and INSERT batches will commit or roll back together (D-98)."
        ),
    )


def _write_rejected_rows_file(
    rejected_rows: list[RejectedImportRow],
    *,
    table_name: str,
    path_policy: PathPolicy,
    actor: Actor,
    gateway: ExecutionGateway,
) -> Path | None:
    """Write rejected rows to an exclusive JSONL file under `path_policy.export_dir` (D-98)."""
    if not rejected_rows:
        return None

    short_id = generate_id("rej_")[4:14].lower()
    rel_name = f"{table_name}_rejected_{short_id}.jsonl"
    resolved = resolve_export_path(
        rel_name,
        policy=path_policy,
        actor=actor,
        overwrite_approved=False,
        audit_writer=gateway.audit_writer,
    )
    resolved.canonical_path.parent.mkdir(parents=True, exist_ok=True)
    with resolved.canonical_path.open("x", encoding="utf-8", newline="\n") as f:
        for row in rejected_rows:
            rec = {
                "row_number": row.row_number,
                "reason": row.reason,
                "raw_values": row.raw_values,
            }
            f.write(json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n")
    return resolved.canonical_path


def execute_import_plan(  # noqa: PLR0911
    *,
    gateway: ExecutionGateway,
    bundle: ImportPlanBundle,
    path_policy: PathPolicy,
    actor: Actor | None = None,
    allow_non_atomic_ddl: bool = False,
) -> ImportExecutionReport:
    """Execute a planned file import through `ExecutionGateway` in one transaction (D-98)."""
    eff_actor = actor or Actor(id="user:operator", kind="operator")
    atomicity = assess_import_atomicity(gateway, bundle)

    if not atomicity.is_fully_atomic and not allow_non_atomic_ddl:
        raise ValidationError(
            message=(
                f"{atomicity.disclosure} Set allow_non_atomic_ddl=True after "
                "operator confirmation to proceed."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    rejected_file = _write_rejected_rows_file(
        bundle.rejected_rows,
        table_name=bundle.proposal_schema.table_name,
        path_policy=path_policy,
        actor=eff_actor,
        gateway=gateway,
    )

    step_results: list[ExecutionResult] = []
    rows_inserted = 0
    is_sqlite = gateway.context.engine == "sqlite"

    if atomicity.is_fully_atomic:
        gateway.begin(immediate=is_sqlite)
        try:
            for step, prop in zip(bundle.plan.steps, bundle.proposals, strict=True):
                resp = gateway.execute(
                    prop.sql,
                    prop.parameters,
                    step_id=prop.step_id,
                    plan_id=bundle.plan.plan_id,
                    purpose=step.purpose,
                    actor=eff_actor,
                    transactional=True,
                )
                step_results.append(resp.result)
                if resp.status != "ok":
                    gateway.rollback()
                    return ImportExecutionReport(
                        plan_id=bundle.plan.plan_id,
                        table_name=bundle.proposal_schema.table_name,
                        status="rolled_back",
                        atomicity=atomicity,
                        rows_read=bundle.rows_read,
                        rows_inserted=0,
                        rows_rejected=len(bundle.rejected_rows),
                        rejected_rows_file=rejected_file,
                        step_results=step_results,
                        error_message=resp.error_message or "Import step failed",
                    )
                if step.category == "bounded_write":
                    rows_inserted += resp.rows_affected
            gateway.commit()
            return ImportExecutionReport(
                plan_id=bundle.plan.plan_id,
                table_name=bundle.proposal_schema.table_name,
                status="committed",
                atomicity=atomicity,
                rows_read=bundle.rows_read,
                rows_inserted=rows_inserted,
                rows_rejected=len(bundle.rejected_rows),
                rejected_rows_file=rejected_file,
                step_results=step_results,
                error_message=None,
            )
        except UnsqlError as exc:
            gateway.rollback()
            return ImportExecutionReport(
                plan_id=bundle.plan.plan_id,
                table_name=bundle.proposal_schema.table_name,
                status="rolled_back",
                atomicity=atomicity,
                rows_read=bundle.rows_read,
                rows_inserted=0,
                rows_rejected=len(bundle.rejected_rows),
                rejected_rows_file=rejected_file,
                step_results=step_results,
                error_message=exc.message,
            )

    # Non-atomic DDL path (when explicitly acknowledged on engines without transactional DDL)
    ddl_pairs = [
        (s, p)
        for s, p in zip(bundle.plan.steps, bundle.proposals, strict=True)
        if s.category in ("structural", "destructive_structural")
    ]
    dml_pairs = [
        (s, p)
        for s, p in zip(bundle.plan.steps, bundle.proposals, strict=True)
        if s.category not in ("structural", "destructive_structural")
    ]

    try:
        for step, prop in ddl_pairs:
            resp = gateway.execute(
                prop.sql,
                prop.parameters,
                step_id=prop.step_id,
                plan_id=bundle.plan.plan_id,
                purpose=step.purpose,
                actor=eff_actor,
            )
            step_results.append(resp.result)
            if resp.status != "ok":
                return ImportExecutionReport(
                    plan_id=bundle.plan.plan_id,
                    table_name=bundle.proposal_schema.table_name,
                    status="failed",
                    atomicity=atomicity,
                    rows_read=bundle.rows_read,
                    rows_inserted=0,
                    rows_rejected=len(bundle.rejected_rows),
                    rejected_rows_file=rejected_file,
                    step_results=step_results,
                    error_message=resp.error_message or "DDL step failed",
                )
    except UnsqlError as exc:
        return ImportExecutionReport(
            plan_id=bundle.plan.plan_id,
            table_name=bundle.proposal_schema.table_name,
            status="failed",
            atomicity=atomicity,
            rows_read=bundle.rows_read,
            rows_inserted=0,
            rows_rejected=len(bundle.rejected_rows),
            rejected_rows_file=rejected_file,
            step_results=step_results,
            error_message=exc.message,
        )

    gateway.begin(immediate=is_sqlite)
    try:
        for step, prop in dml_pairs:
            resp = gateway.execute(
                prop.sql,
                prop.parameters,
                step_id=prop.step_id,
                plan_id=bundle.plan.plan_id,
                purpose=step.purpose,
                actor=eff_actor,
                transactional=True,
            )
            step_results.append(resp.result)
            if resp.status != "ok":
                gateway.rollback()
                return ImportExecutionReport(
                    plan_id=bundle.plan.plan_id,
                    table_name=bundle.proposal_schema.table_name,
                    status="partial_non_atomic",
                    atomicity=atomicity,
                    rows_read=bundle.rows_read,
                    rows_inserted=0,
                    rows_rejected=len(bundle.rejected_rows),
                    rejected_rows_file=rejected_file,
                    step_results=step_results,
                    error_message=resp.error_message or "DML step failed after non-atomic DDL",
                )
            rows_inserted += resp.rows_affected
        gateway.commit()
        return ImportExecutionReport(
            plan_id=bundle.plan.plan_id,
            table_name=bundle.proposal_schema.table_name,
            status="committed",
            atomicity=atomicity,
            rows_read=bundle.rows_read,
            rows_inserted=rows_inserted,
            rows_rejected=len(bundle.rejected_rows),
            rejected_rows_file=rejected_file,
            step_results=step_results,
            error_message=None,
        )
    except UnsqlError as exc:
        gateway.rollback()
        return ImportExecutionReport(
            plan_id=bundle.plan.plan_id,
            table_name=bundle.proposal_schema.table_name,
            status="partial_non_atomic",
            atomicity=atomicity,
            rows_read=bundle.rows_read,
            rows_inserted=0,
            rows_rejected=len(bundle.rejected_rows),
            rejected_rows_file=rejected_file,
            step_results=step_results,
            error_message=exc.message,
        )
