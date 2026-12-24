"""Integration tests for PostgreSQL capability truth (Packet 7.3, INV-09, INV-13, D-91, D-95).

Covers:
- Transactional DDL rollback (PostgreSQL rolls back DDL inside transactions)
- Nested savepoint rollback with DDL and DML isolation
- Statement timeout enforcement and cancellation error mapping
- Lock timeout enforcement under concurrent lock contention (55P03 -> ENGINE_LOCK_TIMEOUT)
- Search path isolation between distinct PostgreSQL schemas
- Row-Level Security (RLS) catalog detection and introspection truth
"""

from __future__ import annotations

from collections.abc import Generator

import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.postgres import PostgresEngineAdapter

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")


@pytest.fixture
def pg_session() -> Generator[PostgresEngineAdapter, None, None]:
    """Provide clean connected PostgreSQL session."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    with adapter.raw_connection.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS test_tx_ddl CASCADE;")
        cur.execute("DROP TABLE IF EXISTS test_tx_parent CASCADE;")
        cur.execute("DROP TABLE IF EXISTS test_tx_child CASCADE;")
        cur.execute("DROP TABLE IF EXISTS test_rls_tbl CASCADE;")
        cur.execute("DROP SCHEMA IF EXISTS test_schema_a CASCADE;")
        cur.execute("DROP SCHEMA IF EXISTS test_schema_b CASCADE;")
        adapter.raw_connection.commit()
    yield adapter
    adapter.disconnect()


def test_transactional_ddl_rollback(pg_session: PostgresEngineAdapter) -> None:
    """PostgreSQL natively supports transactional DDL; rolled back CREATE TABLE leaves no trace."""
    pg_session.begin()
    pg_session.execute_unit(
        "CREATE TABLE test_tx_ddl (id INT PRIMARY KEY, note TEXT);",
        _ticket_verified=True,
    )

    # Table is visible inside the uncommitted transaction
    res_in = pg_session.execute_unit(
        "SELECT table_name FROM information_schema.tables WHERE table_name = 'test_tx_ddl';",
        _ticket_verified=True,
    )
    assert len(res_in.rows) == 1

    # Roll back transaction
    pg_session.rollback()

    # Table does not exist after rollback
    res_out = pg_session.execute_unit(
        "SELECT table_name FROM information_schema.tables WHERE table_name = 'test_tx_ddl';",
        _ticket_verified=True,
    )
    assert len(res_out.rows) == 0


def test_nested_savepoint_ddl_rollback(pg_session: PostgresEngineAdapter) -> None:
    """Savepoints roll back DDL and DML cleanly while preserving parent transaction work."""
    pg_session.begin()
    pg_session.execute_unit(
        "CREATE TABLE test_tx_parent (id INT PRIMARY KEY, name TEXT);",
        _ticket_verified=True,
    )
    pg_session.execute_unit(
        "INSERT INTO test_tx_parent VALUES (1, 'parent');",
        _ticket_verified=True,
    )

    # Establish savepoint
    pg_session.create_savepoint("sp_nested")
    pg_session.execute_unit(
        "CREATE TABLE test_tx_child (id INT PRIMARY KEY);",
        _ticket_verified=True,
    )
    pg_session.execute_unit(
        "INSERT INTO test_tx_parent VALUES (2, 'child_attempt');",
        _ticket_verified=True,
    )

    # Rollback to savepoint
    pg_session.rollback_savepoint("sp_nested")
    pg_session.commit()

    # Parent table and initial insert survived
    res_parent = pg_session.execute_unit(
        "SELECT id, name FROM test_tx_parent ORDER BY id;",
        _ticket_verified=True,
    )
    assert len(res_parent.rows) == 1
    assert res_parent.rows[0]["name"] == "parent"

    # Child table and second insert were undone
    res_child = pg_session.execute_unit(
        "SELECT table_name FROM information_schema.tables WHERE table_name = 'test_tx_child';",
        _ticket_verified=True,
    )
    assert len(res_child.rows) == 0


def test_statement_timeout_interruption(pg_session: PostgresEngineAdapter) -> None:
    """Statement timeout triggers native cancellation and maps to ENGINE_CANCELLED (57014)."""
    with pytest.raises(EngineError) as exc_info:
        # Request 100ms timeout on a query that tries to evaluate a heavy loop or sleep
        pg_session.execute_unit(
            "SELECT pg_sleep(1);",
            timeout_ms=100,
            raise_on_error=True,
            _ticket_verified=True,
        )
    assert exc_info.value.error_code in (
        ErrorCode.ENGINE_TIMEOUT,
        ErrorCode.ENGINE_CANCELLED,
    )


def test_lock_timeout_contention() -> None:
    """Row lock contention triggers lock_timeout and maps to ENGINE_LOCK_TIMEOUT (55P03)."""
    ctx1 = create_postgres_context()
    ctx2 = create_postgres_context()

    adapter1 = PostgresEngineAdapter(ctx1)
    adapter2 = PostgresEngineAdapter(ctx2)

    adapter1.connect()
    adapter2.connect()

    try:
        # Prepare table with a row
        assert adapter1.raw_connection is not None
        with adapter1.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS test_lock_tbl;")
            cur.execute("CREATE TABLE test_lock_tbl (id INT PRIMARY KEY, val TEXT);")
            cur.execute("INSERT INTO test_lock_tbl VALUES (1, 'initial');")
            adapter1.raw_connection.commit()

        # Connection 1 locks the row in an open transaction
        adapter1.begin()
        adapter1.execute_unit(
            "SELECT * FROM test_lock_tbl WHERE id = 1 FOR UPDATE;",
            _ticket_verified=True,
        )

        # Connection 2 attempts to acquire the lock with short lock_timeout
        assert adapter2.raw_connection is not None
        with adapter2.raw_connection.cursor() as cur2:
            cur2.execute("SET lock_timeout = 200;")

        with pytest.raises(EngineError) as exc_info:
            adapter2.execute_unit(
                "UPDATE test_lock_tbl SET val = 'contested' WHERE id = 1;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_info.value.error_code == ErrorCode.ENGINE_LOCK_TIMEOUT

        adapter1.commit()
    finally:
        adapter1.disconnect()
        adapter2.disconnect()


def test_search_path_isolation() -> None:
    """Search path isolates objects across schemas during connection and introspection."""
    ctx_admin = create_postgres_context()
    adapter_admin = PostgresEngineAdapter(ctx_admin)
    adapter_admin.connect()

    assert adapter_admin.raw_connection is not None
    with adapter_admin.raw_connection.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS test_schema_a;")
        cur.execute("CREATE SCHEMA IF NOT EXISTS test_schema_b;")
        cur.execute("CREATE TABLE test_schema_a.catalog_item (sku TEXT PRIMARY KEY, label TEXT);")
        cur.execute("CREATE TABLE test_schema_b.catalog_item (code INT PRIMARY KEY, title TEXT);")
        adapter_admin.raw_connection.commit()
    adapter_admin.disconnect()

    # Connect with schema_name = "test_schema_a"
    ctx_a = create_postgres_context(schema_name="test_schema_a")
    adapter_a = PostgresEngineAdapter(ctx_a)
    adapter_a.connect()
    try:
        snap_a = adapter_a.introspect()
        table_names = [t.name for t in snap_a.tables]
        assert "catalog_item" in table_names
        cols = {
            c.name: c.data_type
            for t in snap_a.tables
            if t.name == "catalog_item"
            for c in t.columns
        }
        assert "sku" in cols
        assert "code" not in cols
    finally:
        adapter_a.disconnect()

    # Connect with schema_name = "test_schema_b"
    ctx_b = create_postgres_context(schema_name="test_schema_b")
    adapter_b = PostgresEngineAdapter(ctx_b)
    adapter_b.connect()
    try:
        snap_b = adapter_b.introspect()
        cols_b = {
            c.name: c.data_type
            for t in snap_b.tables
            if t.name == "catalog_item"
            for c in t.columns
        }
        assert "code" in cols_b
        assert "sku" not in cols_b
    finally:
        adapter_b.disconnect()


def test_search_path_accepts_one_quoted_schema(pg_session: PostgresEngineAdapter) -> None:
    conn = pg_session.raw_connection
    assert conn is not None
    conn.execute('CREATE SCHEMA "Sales ""East""";')
    adapter = PostgresEngineAdapter(create_postgres_context(schema_name='Sales "East"'))
    try:
        adapter.connect()
        result = adapter.execute_unit(
            "SELECT current_schema() AS schema_name;", _ticket_verified=True
        )
        assert result.rows == [{"schema_name": 'Sales "East"'}]
    finally:
        adapter.disconnect()
        conn.execute('DROP SCHEMA "Sales ""East""";')


def test_rls_introspection_truth(pg_session: PostgresEngineAdapter) -> None:
    """Row-level security (RLS) flags on tables are detected and introspected honestly (INV-09)."""
    assert pg_session.raw_connection is not None
    with pg_session.raw_connection.cursor() as cur:
        cur.execute("CREATE TABLE test_rls_tbl (id INT PRIMARY KEY, tenant_id INT, payload TEXT);")
        cur.execute("ALTER TABLE test_rls_tbl ENABLE ROW LEVEL SECURITY;")
        pg_session.raw_connection.commit()

    snapshot = pg_session.introspect()
    rls_tables = [t for t in snapshot.tables if t.name == "test_rls_tbl"]
    assert len(rls_tables) == 1
    assert rls_tables[0].row_level_security is True
