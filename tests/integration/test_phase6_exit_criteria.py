"""Phase 6 Exit Criteria end-to-end integration test suite.

Verifies all 7 exit criteria from ROADMAP.md:
1. A real SQLite multi-step request with dependencies reaches the exact expected final state.
2. A forced middle failure demonstrates the selected transaction strategy exactly as advertised.
3. Repair succeeds for a fixable statement, stops at budget for an unfixable statement,
   and cannot broaden scope without new approval.
4. Every mutation/deletion has observed verification evidence.
5. Cancellation tests distinguish rolled back, committed, and outcome-unknown states.
6. Failed or unknown dependencies do not allow dependent steps to run.
7. Grouped plan data is usable by future TUI without a second planning call.
"""

from __future__ import annotations

import pathlib
import threading
import time

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    StatementProposal,
)
from unsql.domain.errors import PolicyError
from unsql.domain.ids import PlanID, StepID
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.runtime.cancellation import CancellationCoordinator, CancellationToken
from unsql.runtime.dag import PlanDAG
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.repair import RepairBudgetExceededError, RepairCoordinator
from unsql.runtime.transactions import TransactionCoordinator
from unsql.runtime.verifier import verify_postconditions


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
def sqlite_env(tmp_path: pathlib.Path):
    db_file = tmp_path / "phase6_exit.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.execute_unit(
        "CREATE TABLE users (id INT PRIMARY KEY, name TEXT, balance INT);",
        _ticket_verified=True,
    )
    adapter.execute_unit(
        "CREATE TABLE audit_log (id INT PRIMARY KEY, action TEXT);",
        _ticket_verified=True,
    )
    yield adapter
    adapter.disconnect()


def test_exit_criterion_1_real_sqlite_multistep_dependencies(
    sqlite_env: SqliteEngineAdapter,
) -> None:
    """Criterion 1: Real multi-step request with dependencies reaches expected final state."""
    adapter = sqlite_env
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    event_bus = EventBus(redactor=Redactor())
    orchestrator = SessionOrchestrator(
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1", gateway=gateway, event_bus=event_bus
    )

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    step1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Insert user Alice",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(type="row_exists", parameters={"table": "users", "conditions": {"id": 1}})
        ],
        dependencies=[],
        consumes_prior_results=False,
    )
    step2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Log user creation in audit log",
        targets=[PlanTarget(name="audit_log", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "audit_log", "conditions": {"id": 101}},
            )
        ],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2],
    )

    turn = orchestrator.execute_plan(
        plan,
        step_sql_map={
            s1_id: "INSERT INTO users (id, name, balance) VALUES (1, 'alice', 100);",
            s2_id: "INSERT INTO audit_log (id, action) VALUES (101, 'user_1_created');",
        },
    )

    assert turn.outcome == "Success"
    u_res = adapter.execute_unit("SELECT name FROM users WHERE id = 1;", _ticket_verified=True)
    assert u_res.rows[0]["name"] == "alice"
    a_res = adapter.execute_unit(
        "SELECT action FROM audit_log WHERE id = 101;", _ticket_verified=True
    )
    assert a_res.rows[0]["action"] == "user_1_created"


def test_exit_criterion_2_forced_middle_failure_transaction_strategy(
    sqlite_env: SqliteEngineAdapter,
) -> None:
    """Criterion 2: Forced middle failure demonstrates savepoint-per-step transaction strategy."""
    adapter = sqlite_env
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)
    grounding = GroundingManager().capture(adapter)

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    step1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Insert user Bob",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[
            Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 2}},
            )
        ],
        dependencies=[],
        consumes_prior_results=False,
    )
    step2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Failing insert violating primary key",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2],
    )

    step_sql_map = {
        s1_id: "INSERT INTO users (id, name, balance) VALUES (2, 'bob', 200);",
        s2_id: "INSERT INTO users (id, name, balance) VALUES (2, 'duplicate', 0);",
    }

    turn_result = coordinator.execute_per_step_plan(plan, grounding, step_sql_map)
    assert turn_result.outcome in {"Failed", "Partial"}

    # Bob (step 1) exists, but duplicate (step 2) was cleanly rolled back
    res = adapter.execute_unit("SELECT name FROM users WHERE id = 2;", _ticket_verified=True)
    assert len(res.rows) == 1
    assert res.rows[0]["name"] == "bob"


def test_exit_criterion_3_repair_lifecycle_and_scope_invariance(
    sqlite_env: SqliteEngineAdapter,
) -> None:
    """Criterion 3: Repair succeeds for fixable, stops at budget, cannot broaden scope."""
    adapter = sqlite_env
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    grounding = GroundingManager().capture(adapter)
    coordinator = RepairCoordinator(gateway=gateway)

    step_id = StepID.generate().value
    step = PlanStep(
        step_id=step_id,
        category="bounded_write",
        purpose="Insert Charlie",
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

    # 1. Fixable statement succeeds
    invalid_proposal = StatementProposal(
        step_id=step_id,
        sql="INSERT INTO users (id, non_existent_col) VALUES (3, 'charlie');",
        parameters={},
        expected_kind="write",
        intended_resources=[],
        explanation="Initial broken statement",
    )
    repaired_sql = "INSERT INTO users (id, name, balance) VALUES (3, 'charlie', 300);"

    res_fixed = coordinator.apply_repair(
        step=step,
        failed_proposal=invalid_proposal,
        repaired_sql=repaired_sql,
        grounding=grounding,
        error_context="no such column: non_existent_col",
    )
    assert res_fixed.status == "ok"
    assert res_fixed.rows_affected == 1

    # 2. Stops at budget (max 2 repairs per step)
    step_unfix_id = StepID.generate().value
    step_unfix = PlanStep(
        step_id=step_unfix_id,
        category="read",
        purpose="Unfixable read",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    invalid_read = StatementProposal(
        step_id=step_unfix_id,
        sql="SELECT id FROM users WHERE id = -1;",
        parameters={},
        expected_kind="read",
        intended_resources=[],
        explanation="Broken read",
    )
    # First repair attempt (count 1)
    coordinator.apply_repair(
        step=step_unfix,
        failed_proposal=invalid_read,
        repaired_sql="SELECT id FROM users WHERE id = -2;",
        grounding=grounding,
        error_context="no rows",
    )
    # Second repair attempt (count 2)
    coordinator.apply_repair(
        step=step_unfix,
        failed_proposal=invalid_read,
        repaired_sql="SELECT id FROM users WHERE id = -3;",
        grounding=grounding,
        error_context="no rows",
    )
    # Third repair attempt triggers limit
    with pytest.raises(RepairBudgetExceededError):
        coordinator.apply_repair(
            step=step_unfix,
            failed_proposal=invalid_read,
            repaired_sql="SELECT id FROM users WHERE id = -4;",
            grounding=grounding,
            error_context="no rows",
        )

    # 3. Scope broadening (bounded write -> broad/destructive) without human approval is denied
    step_broad_id = StepID.generate().value
    step_broad = PlanStep(
        step_id=step_broad_id,
        category="bounded_write",
        purpose="Bounded write",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    with pytest.raises(PolicyError):
        coordinator.apply_repair(
            step=step_broad,
            failed_proposal=invalid_proposal,
            repaired_sql="DROP TABLE users;",
            grounding=grounding,
            error_context="constraint failed",
        )


def test_exit_criterion_4_mutations_and_deletions_observed_verification(
    sqlite_env: SqliteEngineAdapter,
) -> None:
    """Criterion 4: Every mutation and deletion has observed verification evidence."""
    adapter = sqlite_env

    # Insert row
    adapter.execute_unit(
        "INSERT INTO users (id, name, balance) VALUES (4, 'dave', 400);", _ticket_verified=True
    )
    report_insert = verify_postconditions(
        adapter,
        [
            Postcondition(
                type="row_exists", parameters={"table": "users", "conditions": {"id": 4}}
            ),
            Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "users",
                    "conditions": {"id": 4},
                    "column": "name",
                    "expected": "dave",
                },
            ),
        ],
    )
    assert report_insert.passed is True

    # Delete row
    adapter.execute_unit("DELETE FROM users WHERE id = 4;", _ticket_verified=True)
    report_delete = verify_postconditions(
        adapter,
        [Postcondition(type="row_absent", parameters={"table": "users", "conditions": {"id": 4}})],
    )
    assert report_delete.passed is True


def test_exit_criterion_5_cancellation_state_distinction(
    tmp_path: pathlib.Path,
) -> None:
    """Criterion 5: Cancellation tests distinguish rolled back, committed, and outcome-unknown."""
    db_file = tmp_path / "test_cancel_exit.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    coordinator = CancellationCoordinator()

    with adapter:
        # Register a busy sleep function in SQLite
        def busy_sleep(duration_s: float) -> int:
            time.sleep(duration_s)
            return 1

        raw = adapter.raw_connection
        assert raw is not None
        raw.create_function("busy_sleep", 1, busy_sleep)
        adapter.execute_unit("CREATE TABLE big (x INT);", _ticket_verified=True)
        for i in range(5):
            adapter.execute_unit("INSERT INTO big VALUES (?);", params=(i,), _ticket_verified=True)

        token1 = CancellationToken()

        def cancel_after_delay() -> None:
            time.sleep(0.05)
            token1.cancel()
            coordinator.cancel_adapter(adapter)

        t = threading.Thread(target=cancel_after_delay)
        t.start()

        # 1. Driver confirmed rolled back
        outcome1 = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="SELECT busy_sleep(x) FROM big;",
            token=token1,
            step_id=StepID.generate().value,
        )
        t.join()

        assert outcome1.cancellation_state == "driver_confirmed"
        assert outcome1.transaction_outcome in ("rolled_back", "non_transactional")

        # 2. Fast committed query before cancel cannot claim driver_confirmed
        token2 = CancellationToken()
        outcome2 = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="SELECT 42 AS ans;",
            token=token2,
            step_id=StepID.generate().value,
            is_mutation=False,
        )
        token2.cancel()

        assert outcome2.status == "ok"
        assert outcome2.cancellation_state != "driver_confirmed"
        assert outcome2.transaction_outcome in ("committed", "non_transactional")

        # 3. Severed connection mid-write honestly reports outcome_unknown
        token3 = CancellationToken()
        adapter.disconnect()

        outcome3 = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="INSERT INTO big VALUES (99);",
            token=token3,
            step_id=StepID.generate().value,
            is_mutation=True,
        )

        assert outcome3.status == "outcome_unknown"
        assert outcome3.cancellation_state == "outcome_unknown"
        assert outcome3.transaction_outcome == "outcome_unknown"


def test_exit_criterion_6_failed_or_unknown_dependencies_block_dependents(
    sqlite_env: SqliteEngineAdapter,
) -> None:
    """Criterion 6: Failed or unknown dependencies do not allow dependent steps to run."""
    adapter = sqlite_env
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    event_bus = EventBus(redactor=Redactor())
    orchestrator = SessionOrchestrator(
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA6", gateway=gateway, event_bus=event_bus
    )

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    step1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Failing step",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    step2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Dependent step that must NOT run",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2],
    )

    turn = orchestrator.execute_plan(
        plan,
        step_sql_map={
            s1_id: "INSERT INTO non_existent_table VALUES (1);",
            s2_id: "INSERT INTO users (id, name, balance) VALUES (99, 'never_run', 0);",
        },
    )

    assert turn.outcome == "Failed"
    results = {r["step_id"]: r["status"] for r in turn.step_results}
    assert results[s1_id] in ("failed", "error")
    assert results[s2_id] in ("skipped", "blocked_by_failure")

    # Step 2 was never run in SQLite
    check = adapter.execute_unit("SELECT * FROM users WHERE id = 99;", _ticket_verified=True)
    assert len(check.rows) == 0


def test_exit_criterion_7_grouped_plan_data_usable_without_replan() -> None:
    """Criterion 7: Grouped plan data is usable by future TUI without a second planning call."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value

    step1 = PlanStep(
        step_id=s1_id,
        category="read",
        purpose="Read users",
        targets=[],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
        group_id="grp_reads",
        group_label="Read Phase",
    )
    step2 = PlanStep(
        step_id=s2_id,
        category="read",
        purpose="Read orders",
        targets=[],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
        group_id="grp_reads",
        group_label="Read Phase",
    )
    step3 = PlanStep(
        step_id=s3_id,
        category="bounded_write",
        purpose="Aggregate results",
        targets=[],
        preconditions=[],
        postconditions=[],
        dependencies=[s1_id, s2_id],
        consumes_prior_results=True,
        group_id="grp_writes",
        group_label="Write Phase",
    )
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2, step3],
    )

    dag = PlanDAG(plan)
    groups = dag.get_grouped_steps()

    assert "grp_reads" in groups
    assert "grp_writes" in groups
    assert len(groups["grp_reads"]["steps"]) == 2
    assert len(groups["grp_writes"]["steps"]) == 1
    assert groups["grp_reads"]["label"] == "Read Phase"
