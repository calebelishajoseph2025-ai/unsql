"""Unit tests for Phase 6 Packet 6.3: Ready-Step Execution Loop.

Enforces:
- Ready-step execution advancing strictly through topological dependency order (D-91).
- Dynamic result reference parameter resolution in per_step plans (D-92).
- Cascade invalidation blocking downstream dependents upon step failure (Exit Criterion 6).
- Preservation of exact per-step outcomes in TurnResult.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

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
from unsql.domain.ids import PlanID, StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.router import IntentRouter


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
    db_file = tmp_path / "test_multistep.db"
    ctx = make_context(db_path=str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);")
    raw.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL);")
    raw.execute("INSERT INTO users (id, username) VALUES (1, 'alice');")
    raw.commit()
    yield adapter
    adapter.disconnect()


def test_multistep_dependent_execution_success(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Multi-step plan executes in dependency order and reaches exact expected final state."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Insert new user bob",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[],
        consumes_prior_results=False,
    )
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Insert order for bob",
        targets=[PlanTarget(name="orders", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "orders"})],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )

    grounding = orchestrator.grounding_manager.capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Insert bob and bob's order"],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[s1, s2],
    )

    step_sql_map = {
        s1_id: "INSERT INTO users (id, username) VALUES (2, 'bob');",
        s2_id: "INSERT INTO orders (id, user_id, amount) VALUES (10, 2, 99.5);",
    }

    result = orchestrator.execute_plan(plan, step_sql_map=step_sql_map)

    assert result.outcome == "Success"
    assert len(result.step_results) == 2
    assert result.step_results[0]["status"] in {"ok", "success"}
    assert result.step_results[1]["status"] in {"ok", "success"}

    # Verify directly against database state
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT username FROM users WHERE id = 2;")
    assert cur.fetchone()[0] == "bob"
    cur = raw.execute("SELECT amount FROM orders WHERE id = 10;")
    assert cur.fetchone()[0] == 99.5


def test_multistep_failure_cascade_blocks_dependents(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Step failure blocks downstream dependents; dependent steps never run (Exit Criterion 6)."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value

    # s1: succeeds
    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Insert charlie",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    # s2: will fail (duplicate primary key 1)
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Insert duplicate id 1",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )
    # s3: depends on s2, must NOT execute
    s3 = PlanStep(
        step_id=s3_id,
        category="bounded_write",
        purpose="Insert order dependent on failed step",
        targets=[PlanTarget(name="orders", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[s2_id],
        consumes_prior_results=False,
    )

    grounding = orchestrator.grounding_manager.capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Test failure cascade"],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[s1, s2, s3],
    )

    step_sql_map = {
        s1_id: "INSERT INTO users (id, username) VALUES (3, 'charlie');",
        s2_id: "INSERT INTO users (id, username) VALUES (1, 'conflict');",  # PK conflict!
        s3_id: "INSERT INTO orders (id, user_id, amount) VALUES (999, 1, 10.0);",
    }

    result = orchestrator.execute_plan(plan, step_sql_map=step_sql_map)

    assert result.outcome in {"Failed", "Partial"}
    results_by_id = {r["step_id"]: r for r in result.step_results}

    assert results_by_id[s1_id]["status"] in {"ok", "success"}
    assert results_by_id[s2_id]["status"] in {"failed", "error"}
    assert results_by_id[s3_id]["status"] in {"blocked_by_failure", "skipped"}

    # Verify s3 never ran against the database
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT id FROM orders WHERE id = 999;")
    assert cur.fetchone() is None


def test_multistep_result_reference_parameter_resolution(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Result reference from step 1 is resolved into step 2 parameters (D-92)."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = PlanStep(
        step_id=s1_id,
        category="read",
        purpose="Read user id for alice",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Insert order with referenced user id",
        targets=[PlanTarget(name="orders", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[s1_id],
        consumes_prior_results=True,
    )

    grounding = orchestrator.grounding_manager.capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Read alice id and create order"],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[s1, s2],
    )

    step_proposals = {
        s1_id: StatementProposal(
            step_id=s1_id,
            sql="SELECT id FROM users WHERE username = 'alice';",
            parameters={},
            expected_kind="read",
            intended_resources=[],
            explanation="Fetch alice id",
        ),
        s2_id: StatementProposal(
            step_id=s2_id,
            sql="INSERT INTO orders (id, user_id, amount) VALUES (200, :uid, 50.0);",
            parameters={"uid": {"ref": f"{s1_id}.id[0]"}},
            expected_kind="write",
            intended_resources=[],
            explanation="Insert order referencing alice id",
        ),
    }

    result = orchestrator.execute_plan(plan, step_proposals=step_proposals)

    assert result.outcome == "Success"
    # Verify order was inserted with user_id = 1 (alice's id)
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT user_id, amount FROM orders WHERE id = 200;")
    row = cur.fetchone()
    assert row[0] == 1
    assert row[1] == 50.0
