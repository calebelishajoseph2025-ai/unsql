"""Unit tests for Phase 6 Packet 6.2: Plan Validation & Atomicity Gate.

Enforces:
- Atomicity rules (D-91): all_or_nothing rejected if step consumes prior results
  or engine lacks transactional DDL.
- Target verification against live grounding or earlier created tables (INV-05).
- Fail-closed rejection of hallucinated targets and unsafe identifiers (INV-04).
- Plan completeness, dependency integrity, and size limits.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from unsql.domain.contracts import (
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    SchemaSnapshot,
    TableColumn,
    TableMetadata,
)
from unsql.domain.ids import PlanID, StepID
from unsql.engines.sqlite import SQLITE_CAPABILITIES
from unsql.runtime.grounding import GroundingSnapshot
from unsql.runtime.plan_validator import (
    PlanValidationError,
    PlanValidator,
)


def make_grounding(
    table_names: list[str] | None = None,
    transactional_ddl: bool = True,
) -> GroundingSnapshot:
    tables = [
        TableMetadata(
            name=tname,
            row_level_security=False,
            columns=[
                TableColumn(
                    name="id",
                    data_type="INTEGER",
                    nullable=False,
                    default_value=None,
                    sensitive=False,
                )
            ],
            constraints=[],
            indexes=[],
            object_fingerprint="0" * 64,
        )
        for tname in (table_names or ["users", "orders"])
    ]
    raw_schema = SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-06T12:00:00Z",
        schema_fingerprint="a" * 64,
        tables=tables,
        views=[],
        triggers=[],
        routines=[],
    )
    capabilities = SQLITE_CAPABILITIES.model_copy(update={"ddl_transactions": transactional_ddl})
    return GroundingSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        schema_snapshot=raw_schema,
        raw_schema=raw_schema,
        capabilities=capabilities,
        schema_fingerprint=raw_schema.schema_fingerprint,
        captured_at=datetime.now(UTC),
        context_text="Tables: " + ", ".join(t.name for t in tables),
    )


def make_step(
    step_id: str,
    target_name: str = "users",
    category: str = "bounded_write",
    dependencies: list[str] | None = None,
    consumes_prior_results: bool = False,
) -> PlanStep:
    return PlanStep(
        step_id=step_id,
        category=category,  # type: ignore[arg-type]
        purpose=f"Step purpose for {target_name}",
        targets=[PlanTarget(name=target_name, kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": target_name})],
        dependencies=dependencies or [],
        consumes_prior_results=consumes_prior_results,
    )


def make_plan(
    steps: list[PlanStep],
    atomicity: str = "per_step",
) -> Plan:
    return Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="a" * 64,
        assumptions=["Standard plan"],
        atomicity=atomicity,  # type: ignore[arg-type]
        failure_policy="stop_on_first_error",
        steps=steps,
    )


def test_valid_plan_passes_validation() -> None:
    """A valid multi-step plan referencing existing grounded tables passes."""
    grounding = make_grounding(["users", "orders"])
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = make_step(s1_id, "users")
    s2 = make_step(s2_id, "orders", dependencies=[s1_id])
    plan = make_plan([s1, s2])

    validator = PlanValidator()
    validator.validate(plan, grounding)


def test_atomicity_consumes_prior_results_rejected() -> None:
    """all_or_nothing plan with step consuming prior results is rejected (D-91)."""
    grounding = make_grounding(["users"])
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = make_step(s1_id, "users")
    s2 = make_step(
        s2_id,
        "users",
        dependencies=[s1_id],
        consumes_prior_results=True,
    )
    plan = make_plan([s1, s2], atomicity="all_or_nothing")

    validator = PlanValidator()
    with pytest.raises(PlanValidationError, match=r"(?i)consumes prior results.*all_or_nothing"):
        validator.validate(plan, grounding)


def test_atomicity_non_transactional_ddl_rejected() -> None:
    """all_or_nothing plan with DDL on engine lacking transactional_ddl is rejected (D-91)."""
    grounding = make_grounding(["users"], transactional_ddl=False)
    s1_id = StepID.generate().value

    s1 = make_step(s1_id, "users", category="destructive_structural")
    plan = make_plan([s1], atomicity="all_or_nothing")

    validator = PlanValidator()
    with pytest.raises(PlanValidationError, match=r"(?i)transactional ddl.*all_or_nothing"):
        validator.validate(plan, grounding)


def test_hallucinated_target_table_rejected() -> None:
    """Target table not existing in grounding schema is rejected fail-closed (INV-04, INV-05)."""
    grounding = make_grounding(["users"])
    s1_id = StepID.generate().value

    s1 = make_step(s1_id, "ghost_table")
    plan = make_plan([s1])

    validator = PlanValidator()
    with pytest.raises(PlanValidationError, match=r"(?i)target 'ghost_table'.*not found"):
        validator.validate(plan, grounding)


def test_target_created_by_earlier_step_allowed() -> None:
    """Target created by an earlier topological DDL step is valid for subsequent steps."""
    grounding = make_grounding(["users"])  # audit_log does not exist initially
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    # s1 creates audit_log
    s1 = make_step(s1_id, "audit_log", category="structural")
    # s2 writes to audit_log
    s2 = make_step(s2_id, "audit_log", category="bounded_write", dependencies=[s1_id])

    plan = make_plan([s1, s2])
    validator = PlanValidator()
    validator.validate(plan, grounding)


def test_target_used_before_created_rejected() -> None:
    """Using a target before the step that creates it in topological order is rejected."""
    grounding = make_grounding(["users"])
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    # s1 writes to audit_log (which does not exist yet)
    s1 = make_step(s1_id, "audit_log", category="bounded_write")
    # s2 creates audit_log
    s2 = make_step(s2_id, "audit_log", category="structural", dependencies=[s1_id])

    plan = make_plan([s1, s2])
    validator = PlanValidator()
    with pytest.raises(PlanValidationError, match=r"(?i)target 'audit_log'.*not found"):
        validator.validate(plan, grounding)


def test_unsafe_identifier_rejected() -> None:
    """Plan target with injection payloads or invalid characters is rejected."""
    grounding = make_grounding(["users"])
    s1_id = StepID.generate().value

    s1 = make_step(s1_id, "users; DROP TABLE users; --")
    plan = make_plan([s1])

    validator = PlanValidator()
    with pytest.raises(PlanValidationError, match=r"(?i)unsafe identifier"):
        validator.validate(plan, grounding)


def test_oversized_plan_rejected() -> None:
    """Plan exceeding max_steps limit is rejected requiring chunking."""
    grounding = make_grounding(["users"])
    steps = [make_step(StepID.generate().value, "users") for _ in range(55)]
    plan = make_plan(steps)

    validator = PlanValidator(max_steps=50)
    with pytest.raises(PlanValidationError, match=r"(?i)exceeds maximum allowed steps"):
        validator.validate(plan, grounding)
