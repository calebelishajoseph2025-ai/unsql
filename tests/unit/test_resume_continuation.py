"""Unit tests for automatic probing, continuation, and idempotent DDL (D-93)."""

import pytest
import sqlite3
from pathlib import Path

from unsql.cli import _create_default_adapter
from unsql.domain.contracts import Actor, Plan, PlanStep, PlanTarget, Postcondition, TurnResult
from unsql.domain.ids import PlanID, StepID
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.resume import ResumeCoordinator, StepResumeStatus


def test_idempotent_table_creation(tmp_path: Path) -> None:
    """CREATE TABLE in SQLite is automatically transformed to CREATE TABLE IF NOT EXISTS."""
    db_file = tmp_path / "test_idempotent.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()

    planner = SingleStepPlanner()
    step = PlanStep(
        step_id=StepID.generate().value,
        category="structural",
        purpose="Create test table",
        targets=[PlanTarget(name="items", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="table_exists", parameters={"table": "items"})],
        consumes_prior_results=False,
    )
    grounding = GroundingManager().capture(adapter)

    # Propose statement with plain CREATE TABLE
    sql = "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT);"
    prop, analyzed = planner.propose_statement_from_sql(sql, None, step=step, grounding=grounding, dialect="sqlite")

    # In SQLite, it must be idempotent
    assert "IF NOT EXISTS" in prop.sql

    # Execute it twice - neither should throw
    adapter._conn.execute(prop.sql)
    adapter._conn.commit()
    adapter._conn.execute(prop.sql)
    adapter._conn.commit()

    # Table exists and has correct columns
    cols = [row[1] for row in adapter._conn.execute("PRAGMA table_info(items)").fetchall()]
    assert "id" in cols
    adapter.disconnect()


def test_resume_coordinator_pruning(tmp_path: Path) -> None:
    """ResumeCoordinator verifies live DB, marks prior steps satisfied, and prunes them."""
    db_file = tmp_path / "test_resume.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()

    # Pre-create table and row
    adapter._conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);")
    adapter._conn.execute("INSERT INTO products (id, title) VALUES (1, 'Widget');")
    adapter._conn.commit()

    sid1 = StepID.generate().value
    sid2 = StepID.generate().value
    sid3 = StepID.generate().value

    step1 = PlanStep(
        step_id=sid1,
        category="structural",
        purpose="Create products table",
        targets=[PlanTarget(name="products", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="table_exists", parameters={"table": "products"})],
        consumes_prior_results=False,
    )
    step2 = PlanStep(
        step_id=sid2,
        category="bounded_write",
        purpose="Insert product",
        targets=[PlanTarget(name="products", kind="table")],
        preconditions=[],
        dependencies=[sid1],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "products", "conditions": {"id": 1}})],
        consumes_prior_results=True,
    )
    step3 = PlanStep(
        step_id=sid3,
        category="read",
        purpose="Read products",
        targets=[PlanTarget(name="products", kind="table")],
        preconditions=[],
        dependencies=[sid2],
        postconditions=[],
        consumes_prior_results=True,
    )
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=[],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[step1, step2, step3],
    )

    prior_turn_result = TurnResult(
        turn_id="trn_01M70000000000000000000001",
        session_id="ses_01M70000000000000000000001",
        summary="Plan partially completed (2/3 steps)",
        plan_id=plan.plan_id,
        outcome="Partial",
        step_results=[
            {"step_id": sid1, "status": "ok"},
            {"step_id": sid2, "status": "ok"},
            {"step_id": sid3, "status": "error", "error": "Timeout reading products"},
        ],
        duration_ms=100.0,
    )

    coord = ResumeCoordinator()
    res = coord.build_resume_plan(plan, prior_turn_result, adapter)

    assert res.statuses[sid1] == StepResumeStatus.ALREADY_COMPLETED
    assert res.statuses[sid2] == StepResumeStatus.ALREADY_COMPLETED
    assert res.statuses[sid3] == StepResumeStatus.READY_TO_RUN

    # Only step 3 remains!
    assert res.resumed_plan is not None
    assert len(res.resumed_plan.steps) == 1
    assert res.resumed_plan.steps[0].step_id == sid3
    # Dependencies on satisfied steps were pruned!
    assert res.resumed_plan.steps[0].dependencies == []

    adapter.disconnect()
