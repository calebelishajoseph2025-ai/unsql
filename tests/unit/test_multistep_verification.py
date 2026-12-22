"""Unit tests for Phase 6 Packet 6.5: Multi-Step Postcondition Verifier.

Enforces:
- Postcondition verification across all closed vocabulary types (D-84, INV-11):
  reads, writes, schema changes, and deletes.
- Multi-step dependent-row verification across parent-child tables.
- Stale derived-result invalidation when an intermediate step mutates a table previously read.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    Postcondition,
    VerificationResult,
)
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.verifier import (
    DerivedResultTracker,
    StaleDerivedResultError,
    verify_postconditions,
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
    db_file = tmp_path / "test_verify.db"
    ctx = make_context(db_path=str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, status TEXT);")
    raw.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL);")
    raw.execute("INSERT INTO users (id, username, status) VALUES (1, 'alice', 'active');")
    raw.execute("INSERT INTO orders (id, user_id, amount) VALUES (101, 1, 45.0);")
    raw.commit()
    yield adapter
    adapter.disconnect()


def test_verify_reads_result_shape(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Verifies result_shape postcondition on execution result."""
    exec_res = ExecutionResult(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        status="ok",
        rows_affected=1,
        columns=["id", "username"],
        rows=[{"id": 1, "username": "alice"}],
        truncated=False,
        execution_time_ms=1.5,
        transaction_outcome="committed",
        cancellation_state="not_cancelled",
        verification_result=VerificationResult(passed=True, details="ok"),
    )
    pc = Postcondition(
        type="result_shape",
        parameters={"columns": ["id", "username"], "min_rows": 1, "max_rows": 5},
    )
    report = verify_postconditions(sqlite_adapter, [pc], execution_result=exec_res)
    assert report.passed


def test_verify_writes_and_dependent_rows(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Verifies write and dependent-row checks across related tables."""
    # Insert new order for alice
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    raw.execute("INSERT INTO orders (id, user_id, amount) VALUES (102, 1, 99.0);")
    raw.commit()

    pcs = [
        # Write verification on orders
        Postcondition(type="row_exists", parameters={"table": "orders", "conditions": {"id": 102}}),
        Postcondition(
            type="column_value_equals",
            parameters={
                "table": "orders",
                "column": "amount",
                "where": {"id": 102},
                "expected": 99.0,
            },
        ),
        # Dependent-row verification on parent user
        Postcondition(
            type="row_exists",
            parameters={"table": "users", "conditions": {"id": 1, "status": "active"}},
        ),
    ]
    report = verify_postconditions(sqlite_adapter, pcs)
    assert report.passed


def test_verify_deletes_and_schema_changes(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Verifies deletes and schema alterations."""
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    raw.execute("DELETE FROM orders WHERE id = 101;")
    raw.execute("CREATE TABLE logs (log_id INTEGER PRIMARY KEY, msg TEXT);")
    raw.execute("CREATE INDEX idx_user_status ON users (status);")
    raw.commit()

    pcs = [
        # Delete verification
        Postcondition(type="row_absent", parameters={"table": "orders", "conditions": {"id": 101}}),
        # Schema change verification
        Postcondition(type="table_exists", parameters={"table": "logs"}),
        Postcondition(type="column_exists", parameters={"table": "logs", "column": "msg"}),
        Postcondition(
            type="index_exists", parameters={"table": "users", "index": "idx_user_status"}
        ),
    ]
    report = verify_postconditions(sqlite_adapter, pcs)
    assert report.passed


def test_stale_derived_result_invalidation() -> None:
    """Mutating a table invalidates prior derived results that read from it."""
    tracker = DerivedResultTracker()

    step1_id = "stp_01M6SD00000000000000000001"
    step2_id = "stp_01M6SD00000000000000000002"
    step3_id = "stp_01M6SD00000000000000000003"

    # Step 1 reads table 'users'
    tracker.record_step_read(
        step_id=step1_id, tables=["users"], result=[{"id": 1, "username": "alice"}]
    )
    assert not tracker.is_stale(step1_id)

    # Step 2 mutates unrelated table 'products'
    tracker.record_step_mutation(step_id=step2_id, tables=["products"])
    # Step 1 is NOT stale because 'products' is unrelated
    assert not tracker.is_stale(step1_id)
    assert tracker.get_valid_result(step1_id) is not None

    # Step 3 mutates table 'users'
    tracker.record_step_mutation(step_id=step3_id, tables=["users"])
    # Step 1 is now marked STALE!
    assert tracker.is_stale(step1_id)

    # Accessing stale result raises StaleDerivedResultError
    with pytest.raises(StaleDerivedResultError, match="stale"):
        tracker.get_valid_result(step1_id)


def test_postcondition_failures_detected(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Verifies that unmet postconditions fail verification with diagnostic details."""
    pcs = [
        Postcondition(
            type="row_exists",
            parameters={"table": "users", "conditions": {"username": "non_existent"}},
        ),
        Postcondition(
            type="row_count_equals",
            parameters={"table": "users", "expected": 99},
        ),
        Postcondition(
            type="table_exists",
            parameters={"table": "ghost_table"},
        ),
        Postcondition(
            type="table_absent",
            parameters={"table": "users"},
        ),
    ]
    report = verify_postconditions(sqlite_adapter, pcs)
    assert not report.passed
    assert len(report.failures) == 4
    reasons = [f.reason for f in report.failures]
    assert any("No matching row exists" in r for r in reasons)
    assert any("Expected 99 rows" in r for r in reasons)
    assert any("ghost_table" in r for r in reasons)
    assert any("unexpectedly exists" in r for r in reasons)
