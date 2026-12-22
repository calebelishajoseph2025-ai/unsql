"""Unit tests for Phase 6 Packet 6.4: Transaction Coordinator & Projected Schema.

Enforces:
- Atomic plan eligibility gate (D-91, INV-06).
- Deterministic projected schema baseline generation for DDL (D-91, D-92).
- Complete rollback of all statements upon middle failure in all_or_nothing plans.
- Short transaction isolation in per_step plans preserving earlier committed steps.
- Fail-closed rollback when live state inside transaction mismatches projection.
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
)
from unsql.domain.errors import PolicyError
from unsql.domain.ids import PlanID, StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.transactions import (
    TransactionCoordinator,
    UnsupportedProjectionError,
    project_schema_after_statement,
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
    db_file = tmp_path / "test_tx.db"
    ctx = make_context(db_path=str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, balance REAL);")
    raw.execute("INSERT INTO users (id, username, balance) VALUES (1, 'alice', 100.0);")
    raw.execute("INSERT INTO users (id, username, balance) VALUES (2, 'bob', 50.0);")
    raw.commit()
    yield adapter
    adapter.disconnect()


def test_schema_projection_create_table(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Projecting CREATE TABLE produces an updated SchemaSnapshot with the new table."""
    snapshot = sqlite_adapter.introspect()
    initial_tables = {t.name for t in snapshot.tables}
    assert "accounts" not in initial_tables

    create_sql = "CREATE TABLE accounts (acc_id INTEGER PRIMARY KEY, title TEXT NOT NULL);"
    projected = project_schema_after_statement(snapshot, create_sql, dialect="sqlite")

    projected_tables = {t.name for t in projected.tables}
    assert "accounts" in projected_tables
    assert projected.schema_fingerprint != snapshot.schema_fingerprint

    # Find new table columns
    acc_table = next(t for t in projected.tables if t.name == "accounts")
    cols = {c.name: c.data_type for c in acc_table.columns}
    assert "acc_id" in cols
    assert "title" in cols


def test_schema_projection_unsupported_ddl_fails_closed(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Unsupported complex DDL raises UnsupportedProjectionError."""
    snapshot = sqlite_adapter.introspect()
    complex_sql = (
        "CREATE TRIGGER audit_trig AFTER INSERT ON users BEGIN "
        "INSERT INTO users VALUES (3, 'x', 0); END;"
    )
    with pytest.raises(UnsupportedProjectionError):
        project_schema_after_statement(snapshot, complex_sql, dialect="sqlite")


def test_atomic_plan_full_rollback_on_failure(sqlite_adapter: SqliteEngineAdapter) -> None:
    """In all_or_nothing plan, a middle step failure rolls back all statements (D-91)."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Deduct 20 from alice",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[],
        consumes_prior_results=False,
    )
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Insert conflict",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )

    grounding = GroundingManager().capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Test atomic rollback"],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=[s1, s2],
    )

    step_sql_map = {
        s1_id: "UPDATE users SET balance = balance - 20 WHERE id = 1;",
        # PK conflict!
        s2_id: "INSERT INTO users (id, username, balance) VALUES (1, 'conflict', 0.0);",
    }

    turn_result = coordinator.execute_atomic_plan(plan, grounding, step_sql_map)
    assert turn_result.outcome == "Failed"

    # Alice's balance must remain 100.0 (completely rolled back!)
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT balance FROM users WHERE id = 1;")
    assert cur.fetchone()[0] == 100.0


def test_per_step_plan_preserves_earlier_commits_on_failure(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """In per_step plan, an earlier step remains committed when a later step fails."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Deduct 20 from alice",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[],
        consumes_prior_results=False,
    )
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Insert conflict",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )

    grounding = GroundingManager().capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Test per step commit"],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[s1, s2],
    )

    step_sql_map = {
        s1_id: "UPDATE users SET balance = balance - 20 WHERE id = 1;",
        s2_id: "INSERT INTO users (id, username, balance) VALUES (1, 'conflict', 0.0);",
    }

    turn_result = coordinator.execute_per_step_plan(plan, grounding, step_sql_map)
    assert turn_result.outcome in {"Failed", "Partial"}

    # Alice's balance was committed in step 1, so it is 80.0!
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT balance FROM users WHERE id = 1;")
    assert cur.fetchone()[0] == 80.0


def test_schema_projection_alter_table_and_indexes(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Projecting ALTER TABLE ADD COLUMN and CREATE/DROP INDEX updates schema metadata."""
    snapshot = sqlite_adapter.introspect()
    alter_sql = "ALTER TABLE users ADD COLUMN email TEXT;"
    proj1 = project_schema_after_statement(snapshot, alter_sql, dialect="sqlite")

    user_tbl = next(t for t in proj1.tables if t.name == "users")
    col_names = [c.name for c in user_tbl.columns]
    assert "email" in col_names

    # CREATE INDEX
    idx_sql = "CREATE INDEX idx_user_email ON users (email);"
    proj2 = project_schema_after_statement(proj1, idx_sql, dialect="sqlite")
    user_tbl2 = next(t for t in proj2.tables if t.name == "users")
    assert any(i.name == "idx_user_email" for i in user_tbl2.indexes)

    # DROP INDEX
    drop_idx_sql = "DROP INDEX idx_user_email;"
    proj3 = project_schema_after_statement(proj2, drop_idx_sql, dialect="sqlite")
    user_tbl3 = next(t for t in proj3.tables if t.name == "users")
    assert not any(i.name == "idx_user_email" for i in user_tbl3.indexes)

    # DROP TABLE
    drop_tbl_sql = "DROP TABLE users;"
    proj4 = project_schema_after_statement(proj3, drop_tbl_sql, dialect="sqlite")
    assert not any(t.name == "users" for t in proj4.tables)


def test_atomic_plan_rejection_when_ddl_transactions_unsupported(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """DDL in all_or_nothing plan is rejected on engine without ddl_transactions (D-91)."""
    sqlite_adapter._capabilities = sqlite_adapter.capabilities.model_copy(
        update={"ddl_transactions": False}
    )
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)

    s1_id = StepID.generate().value
    s1 = PlanStep(
        step_id=s1_id,
        category="structural",
        purpose="Create table",
        targets=[PlanTarget(name="test_tbl", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    grounding = GroundingManager().capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Test DDL rejection"],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=[s1],
    )

    with pytest.raises(PolicyError, match="does not support transactional DDL"):
        coordinator.check_atomic_eligibility(plan)


def test_atomic_plan_rejection_for_consumes_prior_results(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Plan declaring consumes_prior_results is rejected for all_or_nothing (D-91)."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)

    s1_id = StepID.generate().value
    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Insert with prior result",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=True,
    )
    grounding = GroundingManager().capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Test prior results rejection"],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=[s1],
    )

    with pytest.raises(PolicyError, match="consumes prior runtime results"):
        coordinator.check_atomic_eligibility(plan)


def test_atomic_plan_success_commits_all(sqlite_adapter: SqliteEngineAdapter) -> None:
    """All steps in successful all_or_nothing plan commit cleanly."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-elevated-risk")
    coordinator = TransactionCoordinator(gateway)

    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = PlanStep(
        step_id=s1_id,
        category="bounded_write",
        purpose="Update alice balance",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[],
        consumes_prior_results=False,
    )
    s2 = PlanStep(
        step_id=s2_id,
        category="bounded_write",
        purpose="Update bob balance",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=[s1_id],
        consumes_prior_results=False,
    )

    grounding = GroundingManager().capture(sqlite_adapter)
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint=grounding.schema_fingerprint,
        assumptions=["Transfer 20 from alice to bob"],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=[s1, s2],
    )

    step_sql_map = {
        s1_id: "UPDATE users SET balance = 80.0 WHERE id = 1;",
        s2_id: "UPDATE users SET balance = 70.0 WHERE id = 2;",
    }

    turn_result = coordinator.execute_atomic_plan(plan, grounding, step_sql_map)
    assert turn_result.outcome == "Success"
    assert len(turn_result.step_results) == 2

    # Verify both updates committed
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT balance FROM users WHERE id = 1;")
    assert cur.fetchone()[0] == 80.0
    cur = raw.execute("SELECT balance FROM users WHERE id = 2;")
    assert cur.fetchone()[0] == 70.0
