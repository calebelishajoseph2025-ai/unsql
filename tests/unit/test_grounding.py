"""Unit tests for Phase 5 Packet 5.2: Live Grounding (INV-05, D-70, D-142).

Tests:
- Live schema and capability snapshot capture from active engine adapter.
- Schema fingerprint computation for execution binding and drift detection.
- Model-invisible objects filtered out before reaching grounding context (D-142).
- Drift detection when database schema mutates between capture and verification (INV-05).
- Compact prompt representation formatting for LLM context injection.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot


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
def sqlite_engine() -> Generator[SqliteEngineAdapter, None, None]:
    ctx = make_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    # Initialize basic schema
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL, email TEXT);")
    raw.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, "
        "FOREIGN KEY(user_id) REFERENCES users(id));"
    )
    try:
        yield adapter
    finally:
        adapter.disconnect()


def test_capture_grounding_from_engine(sqlite_engine: SqliteEngineAdapter) -> None:
    """GroundingManager captures complete schema, capabilities, and fingerprint."""
    manager = GroundingManager()
    snapshot = manager.capture(sqlite_engine)

    assert isinstance(snapshot, GroundingSnapshot)
    assert snapshot.connection_id == ConnectionID(sqlite_engine.context.connection_id)
    assert len(snapshot.schema_snapshot.tables) == 2
    table_names = {t.name for t in snapshot.schema_snapshot.tables}
    assert table_names == {"users", "orders"}

    assert len(snapshot.schema_fingerprint) == 64  # SHA-256
    assert snapshot.capabilities.transactions is True

    # Prompt context string contains schema details
    assert "users" in snapshot.context_text
    assert "username" in snapshot.context_text
    assert "orders" in snapshot.context_text


def test_grounding_filters_model_invisible_objects(sqlite_engine: SqliteEngineAdapter) -> None:
    """Model-invisible objects are completely excluded from grounding snapshot (D-142)."""
    raw = sqlite_engine.raw_connection
    assert raw is not None
    # Create sensitive table
    raw.execute("CREATE TABLE secret_credentials (id INTEGER PRIMARY KEY, hash TEXT NOT NULL);")

    manager = GroundingManager(exclude_objects=["secret_credentials"])
    snapshot = manager.capture(sqlite_engine)

    table_names = {t.name for t in snapshot.schema_snapshot.tables}
    assert "secret_credentials" not in table_names
    assert "users" in table_names
    assert "secret_credentials" not in snapshot.context_text


def test_grounding_detects_drift_when_schema_mutates(sqlite_engine: SqliteEngineAdapter) -> None:
    """Mutating the schema changes the fingerprint and triggers drift detection (INV-05)."""
    manager = GroundingManager()
    base_snapshot = manager.capture(sqlite_engine)

    raw = sqlite_engine.raw_connection
    assert raw is not None
    # Mutate schema
    raw.execute("ALTER TABLE users ADD COLUMN age INTEGER;")

    current_snapshot = manager.capture(sqlite_engine)
    assert current_snapshot.schema_fingerprint != base_snapshot.schema_fingerprint

    # Verify drift check identifies alteration
    is_drifted, details = manager.check_drift(current_snapshot, base_snapshot.schema_fingerprint)
    assert is_drifted is True
    assert len(details) > 0


def test_grounding_no_drift_when_schema_unchanged(sqlite_engine: SqliteEngineAdapter) -> None:
    """Unchanged schema produces identical fingerprint with no drift."""
    manager = GroundingManager()
    snap1 = manager.capture(sqlite_engine)
    snap2 = manager.capture(sqlite_engine)

    assert snap1.schema_fingerprint == snap2.schema_fingerprint
    is_drifted, details = manager.check_drift(snap2, snap1.schema_fingerprint)
    assert is_drifted is False
    assert details == []
