"""Unit tests for Phase 19 Packet 19.2: Plan files (D-137).

Covers:
- Deterministic .md and .json plan file rendering.
- File storage at <user data dir>/plans/<plan_id>.md and .json.
- Full round-trip parsing of plan files.
- Schema fingerprint verification on approval in build mode.
- Invalidation / rejection on schema drift (PROMPT.md §6.2).
- Contract verification: approving a plan does not bypass statement policy (INV-02).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import (
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
)
from unsql.domain.ids import PlanID, StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.workflow.app_service import AppService
from unsql.workflow.plan_files import (
    identify_drifted_steps,
    load_plan_from_file,
    render_plan_json,
    render_plan_markdown,
    verify_plan_fingerprint,
    write_plan_files,
)

PLAN_ID = PlanID.generate().value
STEP_1_ID = StepID.generate().value
STEP_2_ID = StepID.generate().value
FP_1 = "a" * 64
FP_2 = "b" * 64


@pytest.fixture
def sample_plan() -> Plan:
    return Plan(
        schema_version="1.0",
        plan_id=PLAN_ID,
        schema_fingerprint=FP_1,
        assumptions=[
            "Table users exists with primary key id",
            "Column status defaults to 'active'",
        ],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=[
            PlanStep(
                step_id=STEP_1_ID,
                category="read",
                purpose="Inspect active user count",
                targets=[PlanTarget(name="users", kind="table")],
                preconditions=["Table users exists"],
                postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
                dependencies=[],
                consumes_prior_results=False,
                declared_write_set=[],
                language="sql",
            ),
            PlanStep(
                step_id=STEP_2_ID,
                category="structural",
                purpose="Add column last_login to users",
                targets=[PlanTarget(name="users", kind="table")],
                preconditions=["Table users exists"],
                postconditions=[
                    Postcondition(
                        type="column_exists",
                        parameters={"table": "users", "column": "last_login"},
                    )
                ],
                dependencies=[STEP_1_ID],
                consumes_prior_results=False,
                declared_write_set=["users"],
                language="sql",
            ),
        ],
    )


def test_render_plan_markdown_is_deterministic(sample_plan: Plan) -> None:
    """Markdown rendering must be 100% deterministic."""
    md1 = render_plan_markdown(sample_plan)
    md2 = render_plan_markdown(sample_plan)
    assert md1 == md2
    assert f"# Plan: {PLAN_ID}" in md1
    assert FP_1 in md1
    assert "Inspect active user count" in md1
    assert "Add column last_login to users" in md1
    assert "all_or_nothing" in md1
    assert "users (table)" in md1


def test_render_plan_json_is_deterministic(sample_plan: Plan) -> None:
    """JSON rendering must sort keys and produce deterministic canonical bytes."""
    j1 = render_plan_json(sample_plan)
    j2 = render_plan_json(sample_plan)
    assert j1 == j2
    parsed = json.loads(j1)
    assert parsed["plan_id"] == PLAN_ID
    assert parsed["schema_fingerprint"] == FP_1
    assert len(parsed["steps"]) == 2


def test_write_and_load_plan_files(tmp_path: Path, sample_plan: Plan) -> None:
    """Writing plan files stores both .md and .json in <data_dir>/plans/."""
    md_path, json_path = write_plan_files(sample_plan, data_dir=tmp_path)
    assert md_path.exists()
    assert json_path.exists()
    assert md_path == tmp_path / "plans" / f"{PLAN_ID}.md"
    assert json_path == tmp_path / "plans" / f"{PLAN_ID}.json"

    # Load by ID
    loaded_by_id = load_plan_from_file(PLAN_ID, data_dir=tmp_path)
    assert loaded_by_id.plan_id == sample_plan.plan_id
    assert loaded_by_id.schema_fingerprint == sample_plan.schema_fingerprint
    assert len(loaded_by_id.steps) == len(sample_plan.steps)
    assert loaded_by_id.steps[0].step_id == STEP_1_ID

    # Load by exact path
    loaded_by_path = load_plan_from_file(json_path)
    assert loaded_by_path.plan_id == sample_plan.plan_id


def test_load_missing_plan_file_raises_not_found(tmp_path: Path) -> None:
    """Loading a non-existent plan file must raise FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_plan_from_file("non_existent_plan_id", data_dir=tmp_path)


def test_verify_plan_fingerprint_matching(sample_plan: Plan) -> None:
    """When current fingerprint matches, verification succeeds."""
    ok, err = verify_plan_fingerprint(sample_plan, FP_1)
    assert ok is True
    assert err is None


def test_verify_plan_fingerprint_drift_detected(sample_plan: Plan) -> None:
    """When current fingerprint differs, verification fails and indicates drift."""
    ok, err = verify_plan_fingerprint(sample_plan, FP_2)
    assert ok is False
    assert err is not None
    assert "drift" in err.lower()
    assert FP_1 in err
    assert FP_2 in err


def test_identify_drifted_steps(sample_plan: Plan) -> None:
    """Steps that target or write to modified objects are identified as drifted."""
    drifted = identify_drifted_steps(sample_plan, {"users"})
    assert len(drifted) == 2
    assert drifted[0].step_id == STEP_1_ID
    assert drifted[1].step_id == STEP_2_ID

    # Drift on an unrelated table doesn't affect these steps
    drifted_unrelated = identify_drifted_steps(sample_plan, {"orders"})
    assert len(drifted_unrelated) == 0


def test_app_service_plan_file_workflow(tmp_path: Path, sample_plan: Plan) -> None:
    """AppService saves, loads, and inspects plans via /plan slash commands."""
    db_path = tmp_path / "plan_integ.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY);")

    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    gateway = ExecutionGateway(adapter, approval_broker=broker)
    app = AppService(gateway=gateway)

    try:
        # Save plan via AppService
        md_p, json_p = app.save_plan(sample_plan, data_dir=tmp_path)
        assert md_p.exists()
        assert json_p.exists()

        # Load plan via AppService
        loaded = app.load_plan(PLAN_ID, data_dir=tmp_path)
        assert loaded.plan_id == PLAN_ID

        # Verify plan fingerprint via AppService
        ok, err = app.verify_plan_fingerprint(sample_plan, FP_1)
        assert ok is True
        assert err is None

        ok2, err2 = app.verify_plan_fingerprint(sample_plan, FP_2)
        assert ok2 is False
        assert err2 is not None
        assert "drift" in err2.lower()

        # Verify /plan show with AppService data dir (pass full path)
        res = app.execute_command(f'/plan show "{json_p.as_posix()}"')
        assert res.success is True
        assert f"# Plan: {PLAN_ID}" in res.output

        # Verify nonexistent plan show
        res_missing = app.execute_command("/plan show nonexistent_id")
        assert res_missing.success is False
        assert "not found" in res_missing.output
    finally:
        adapter.disconnect()
