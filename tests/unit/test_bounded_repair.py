"""Unit tests for Phase 6 Packet 6.6: Bounded Repair Loop.

Enforces:
- Per-step (max 2 repairs, 3 total attempts) and per-turn (max 6 repairs) budgets (D-90).
- Policy-denied statements never consume repair budget (D-90).
- Repaired SQL re-enters full parsing, static analysis, and policy pipeline (INV-12).
- Repaired SQL cannot inherit prior approval if action fingerprint changed (INV-12).
- Repaired SQL that broadens scope requires fresh explicit approval (INV-12, Exit Criterion 3).
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    PlanStep,
    PlanTarget,
    Postcondition,
    StatementProposal,
)
from unsql.domain.errors import PolicyError
from unsql.domain.ids import StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import (
    ApprovalBroker,
    HeadlessDenyApprovalBroker,
)
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.repair import (
    RepairBudgetExceededError,
    RepairBudgetTracker,
    RepairCoordinator,
)


def make_context(
    db_path: str = ":memory:",
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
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
def sqlite_adapter(tmp_path: Path) -> Generator[SqliteEngineAdapter, None, None]:
    db_file = tmp_path / "test_repair.db"
    ctx = make_context(db_path=str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, balance REAL);")
    raw.execute("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, note TEXT);")
    raw.execute("INSERT INTO users (id, username, balance) VALUES (1, 'alice', 100.0);")
    raw.commit()
    yield adapter
    adapter.disconnect()


def test_repair_budget_per_step_and_per_turn() -> None:
    """Repair budget enforces max 2 repairs per step and max 6 repairs per turn (D-90)."""
    tracker = RepairBudgetTracker(max_step_repairs=2, max_turn_repairs=6)
    step1 = "stp_01M6SD00000000000000000001"

    # Step 1: 1st repair attempt ok
    tracker.record_repair_attempt(step1)
    assert tracker.get_step_repairs(step1) == 1
    assert tracker.get_turn_repairs() == 1

    # Step 1: 2nd repair attempt ok
    tracker.record_repair_attempt(step1)
    assert tracker.get_step_repairs(step1) == 2
    assert tracker.get_turn_repairs() == 2

    # Step 1: 3rd repair attempt exceeds per-step budget of 2!
    with pytest.raises(RepairBudgetExceededError, match=r"Step .* repair budget of 2 exceeded"):
        tracker.record_repair_attempt(step1)

    # Policy denial never consumes repair budget per D-90!
    tracker.record_repair_attempt(step1, is_policy_denial=True)
    assert tracker.get_step_repairs(step1) == 2
    assert tracker.get_turn_repairs() == 2

    # Different steps consume turn budget up to 6
    for i in range(2, 6):
        step_id = f"stp_01M6SD0000000000000000000{i}"
        tracker.record_repair_attempt(step_id)

    assert tracker.get_turn_repairs() == 6

    # 7th repair attempt exceeds turn budget of 6!
    step_extra = "stp_01M6SD00000000000000000099"
    with pytest.raises(RepairBudgetExceededError, match="Turn repair budget of 6 exceeded"):
        tracker.record_repair_attempt(step_extra)


@pytest.mark.invariant("INV-12", "positive")
def test_inv12_repaired_sql_revalidates_and_reapproves(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Repaired statement re-enters full validation, analysis, and policy pipeline (INV-12)."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    planner = SingleStepPlanner()
    coordinator = RepairCoordinator(gateway, planner=planner)

    step_id = StepID.generate().value
    step = PlanStep(
        step_id=step_id,
        category="bounded_write",
        purpose="Update balance with correct column",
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
    grounding = GroundingManager().capture(sqlite_adapter)

    # Initial invalid proposal with wrong column name
    invalid_proposal = StatementProposal(
        step_id=step_id,
        sql="UPDATE users SET non_existent_col = 50 WHERE id = 1;",
        parameters={},
        expected_kind="write",
        intended_resources=[],
        explanation="Initial broken statement",
    )

    # Simulated candidate repair with valid column name
    repaired_sql = "UPDATE users SET balance = 50.0 WHERE id = 1;"

    repair_result = coordinator.apply_repair(
        step=step,
        failed_proposal=invalid_proposal,
        repaired_sql=repaired_sql,
        grounding=grounding,
        error_context="no such column: non_existent_col",
    )

    assert repair_result.status == "ok"
    assert repair_result.rows_affected == 1

    # Verify directly in SQLite
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT balance FROM users WHERE id = 1;")
    assert cur.fetchone()[0] == 50.0


@pytest.mark.invariant("INV-12", "negative")
def test_inv12_repair_cannot_broaden_scope_without_reapproval(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Repaired statement cannot broaden scope to another table without fresh approval (INV-12)."""
    # ask-on-mutation mode with headless deny broker asserts broad writes fail closed
    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-mutation", approval_broker=broker)
    planner = SingleStepPlanner()
    coordinator = RepairCoordinator(gateway, planner=planner)

    step_id = StepID.generate().value
    step = PlanStep(
        step_id=step_id,
        category="bounded_write",
        purpose="Update alice balance only",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    grounding = GroundingManager().capture(sqlite_adapter)

    failed_proposal = StatementProposal(
        step_id=step_id,
        sql="UPDATE users SET balance = 50 WHERE id = 999;",
        parameters={},
        expected_kind="write",
        intended_resources=[],
        explanation="Initial attempt",
    )

    # Repaired statement attempts to write to a different table 'audit_log'
    scope_broadening_sql = "INSERT INTO audit_log (id, note) VALUES (1, 'broadened scope');"

    # Must NOT inherit approval and must be denied by policy
    with pytest.raises(PolicyError, match="Action requires approval"):
        coordinator.apply_repair(
            step=step,
            failed_proposal=failed_proposal,
            repaired_sql=scope_broadening_sql,
            grounding=grounding,
            error_context="rows affected 0",
        )
