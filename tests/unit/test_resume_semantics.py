"""Tests for Packet 6.8: Partial execution and resume semantics (INV-04, INV-11, D-93).

Covers:
- No automatic resume without explicit command
- Explicit categorization: completed, rolled_back, skipped, failed, cancelled, outcome_unknown
- /resume re-checks postconditions of failed/unknown steps with read-only queries
- Never re-runs a step whose postcondition already holds (satisfied_by_inspection)
- Allows retry only after read-only verification confirms mutation did not take place
- Fails closed on unknown-outcome mutation without verifiable postconditions (negative control)
- Rejects resume on already completed plans (negative control)
"""

from __future__ import annotations

import pathlib

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    TurnResult,
)
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.resume import (
    ResumeCoordinator,
    StepResumeStatus,
    UnsafeResumeError,
)


def create_sqlite_context(db_path: str) -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


@pytest.fixture
def sqlite_setup(tmp_path: pathlib.Path):
    db_file = tmp_path / "test_resume.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.execute_unit(
        "CREATE TABLE users (id INT PRIMARY KEY, name TEXT);", _ticket_verified=True
    )
    yield adapter
    adapter.disconnect()


def test_resume_skips_already_completed_steps(sqlite_setup: SqliteEngineAdapter) -> None:
    """Steps that already succeeded are preserved and never re-executed upon resume (D-93)."""
    adapter = sqlite_setup
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    event_bus = EventBus(redactor=Redactor())
    orchestrator = SessionOrchestrator(
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1", gateway=gateway, event_bus=event_bus
    )
    coordinator = ResumeCoordinator()

    step1 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        category="bounded_write",
        purpose="Insert user alice",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 1}},
            )
        ],
        dependencies=[],
        consumes_prior_results=False,
    )
    step2 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA2",
        category="bounded_write",
        purpose="Insert user bob",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 2}},
            )
        ],
        dependencies=[step1.step_id],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA0",
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2],
    )

    # Simulate prior turn where Step 1 completed, but Step 2 was skipped
    adapter.execute_unit("INSERT INTO users VALUES (1, 'alice');", _ticket_verified=True)
    prior_turn = TurnResult(
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA0",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        summary="Plan partially completed (1/2 steps).",
        plan_id=plan.plan_id,
        outcome="Partial",
        step_results=[
            {"step_id": step1.step_id, "status": "ok", "rows_affected": 1},
            {"step_id": step2.step_id, "status": "skipped", "rows_affected": 0},
        ],
        duration_ms=10.0,
    )

    resume_result = coordinator.build_resume_plan(plan, prior_turn, adapter)
    assert resume_result.statuses[step1.step_id] == StepResumeStatus.ALREADY_COMPLETED
    assert resume_result.statuses[step2.step_id] == StepResumeStatus.READY_TO_RUN
    assert resume_result.resumed_plan is not None
    assert len(resume_result.resumed_plan.steps) == 1
    assert resume_result.resumed_plan.steps[0].step_id == step2.step_id

    # Execute resumed plan
    final_turn = orchestrator.execute_plan(
        resume_result.resumed_plan,
        step_sql_map={step2.step_id: "INSERT INTO users VALUES (2, 'bob');"},
    )
    assert final_turn.outcome == "Success"

    # Both users exist
    check_res = adapter.execute_unit("SELECT COUNT(*) AS c FROM users;", _ticket_verified=True)
    assert check_res.rows[0]["c"] == 2


@pytest.mark.invariant("INV-11", "positive")
def test_resume_verifies_unknown_outcome_already_applied(sqlite_setup: SqliteEngineAdapter) -> None:
    """If unknown-outcome mutation postcondition holds, never re-run it (D-93, INV-11)."""
    adapter = sqlite_setup
    coordinator = ResumeCoordinator()

    step1 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA3",
        category="bounded_write",
        purpose="Insert user charlie",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 3}},
            )
        ],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1],
    )

    # In database, the insert did actually happen before connection dropped
    adapter.execute_unit("INSERT INTO users VALUES (3, 'charlie');", _ticket_verified=True)

    prior_turn = TurnResult(
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        summary="Ended with unknown outcome",
        plan_id=plan.plan_id,
        outcome="Unknown",
        step_results=[
            {
                "step_id": step1.step_id,
                "status": "outcome_unknown",
                "error": "Connection reset by peer mid-write",
            }
        ],
        duration_ms=5.0,
    )

    resume_result = coordinator.build_resume_plan(plan, prior_turn, adapter)
    # Inspection detected row exists: never re-run
    assert resume_result.statuses[step1.step_id] == StepResumeStatus.SATISFIED_BY_INSPECTION
    # Resumed plan has no remaining steps to execute
    assert resume_result.resumed_plan is None


@pytest.mark.invariant("INV-11", "positive")
def test_resume_verifies_unknown_outcome_not_applied_and_runs(
    sqlite_setup: SqliteEngineAdapter,
) -> None:
    """If read-only check proves mutation was not applied, resume allows retry (D-93, INV-11)."""
    adapter = sqlite_setup
    coordinator = ResumeCoordinator()

    step1 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA4",
        category="bounded_write",
        purpose="Insert user dave",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 4}},
            )
        ],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA2",
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1],
    )

    # In database, the row does NOT exist
    prior_turn = TurnResult(
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA2",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        summary="Ended with unknown outcome",
        plan_id=plan.plan_id,
        outcome="Unknown",
        step_results=[
            {
                "step_id": step1.step_id,
                "status": "outcome_unknown",
                "error": "Connection drop",
            }
        ],
        duration_ms=5.0,
    )

    resume_result = coordinator.build_resume_plan(plan, prior_turn, adapter)
    # Inspection confirmed row is absent: safe to run
    assert resume_result.statuses[step1.step_id] == StepResumeStatus.READY_TO_RUN
    assert resume_result.resumed_plan is not None
    assert len(resume_result.resumed_plan.steps) == 1
    assert resume_result.resumed_plan.steps[0].step_id == step1.step_id


@pytest.mark.invariant("INV-04", "negative")
def test_negative_unsafe_resume_unknown_without_postconditions_fails_closed(
    sqlite_setup: SqliteEngineAdapter,
) -> None:
    """Negative control: Unknown-outcome step without postconditions fails closed on resume."""
    adapter = sqlite_setup
    coordinator = ResumeCoordinator()

    step1 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA5",
        category="bounded_write",
        purpose="Insert without postconditions",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],  # No postconditions!
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA3",
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1],
    )

    prior_turn = TurnResult(
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA3",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        summary="Ended with unknown outcome",
        plan_id=plan.plan_id,
        outcome="Unknown",
        step_results=[
            {
                "step_id": step1.step_id,
                "status": "outcome_unknown",
                "error": "Severed socket",
            }
        ],
        duration_ms=5.0,
    )

    with pytest.raises(UnsafeResumeError) as exc_info:
        coordinator.build_resume_plan(plan, prior_turn, adapter)

    assert "cannot safely resume" in str(exc_info.value).lower()
    assert step1.step_id in str(exc_info.value)


@pytest.mark.invariant("INV-04", "negative")
def test_negative_cannot_resume_completed_plan(sqlite_setup: SqliteEngineAdapter) -> None:
    """Negative control: /resume rejects execution if prior plan already completed with Success."""
    adapter = sqlite_setup
    coordinator = ResumeCoordinator()

    step1 = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA6",
        category="bounded_write",
        purpose="Insert user eve",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA4",
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1],
    )

    prior_turn = TurnResult(
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA4",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        summary="Completed successfully",
        plan_id=plan.plan_id,
        outcome="Success",
        step_results=[{"step_id": step1.step_id, "status": "ok", "rows_affected": 1}],
        duration_ms=5.0,
    )

    with pytest.raises(ValueError, match="already successfully completed"):
        coordinator.build_resume_plan(plan, prior_turn, adapter)
