"""Parameterized cross-engine contract test suite for SQLite and PostgreSQL (Packet 7.4).

Proves that:
1. Core contracts execute identically across engines without compromise.
2. Dual-key execution tickets are strictly validated on every engine (INV-02).
3. Transaction commit and rollback operate natively.
4. Savepoint isolation functions identically.
5. Schema introspection is sensitive to structural modifications (INV-05).
6. Engine capabilities declare observable reality honestly (INV-09).
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context as make_sqlite_context
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.base import EngineAdapter
from unsql.engines.capabilities import POSTGRES_CAPABILITIES, SQLITE_CAPABILITIES
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter


@pytest.fixture(params=["sqlite", "postgres"])
def cross_engine_adapter(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Generator[EngineAdapter, None, None]:
    """Yield a connected, clean database adapter for SQLite and PostgreSQL."""
    engine = request.param

    if engine == "sqlite":
        db_path = str(tmp_path / "ce_test.db")
        ctx = make_sqlite_context(db_path=db_path)
        adapter: EngineAdapter = SqliteEngineAdapter(ctx, enforce_tickets=True)
        adapter.connect()
        try:
            yield adapter
        finally:
            adapter.disconnect()

    elif engine == "postgres":
        if not PG_AVAILABLE:
            pytest.skip("PostgreSQL container not reachable")
        ctx_pg = create_postgres_context()
        pg_adapter = PostgresEngineAdapter(ctx_pg, enforce_tickets=True)
        pg_adapter.connect()
        assert pg_adapter.raw_connection is not None
        with pg_adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS ce_users CASCADE;")
            cur.execute("DROP TABLE IF EXISTS ce_audit CASCADE;")
            pg_adapter.raw_connection.commit()
        try:
            yield pg_adapter
        finally:
            pg_adapter.disconnect()


def test_cross_engine_adapter_lifecycle(cross_engine_adapter: EngineAdapter) -> None:
    """Every adapter fulfills connection, health check, and disconnection contracts."""
    assert cross_engine_adapter.is_connected() is True
    health = cross_engine_adapter.health_check()
    assert health.ok is True
    assert health.latency_ms >= 0.0

    cross_engine_adapter.disconnect()
    assert cross_engine_adapter.is_connected() is False


def test_cross_engine_ticket_verification_gateway(cross_engine_adapter: EngineAdapter) -> None:
    """ExecutionTicket validation is strictly enforced on all engine adapters (INV-02)."""
    cross_engine_adapter.connect()
    sql = "SELECT 1 AS val;"
    stmt_fp = "stmt_fp_ce_dummy"
    param_dg = "param_dg_ce_dummy"

    # 1. Missing ticket fails
    with pytest.raises(EngineError) as exc_missing:
        cross_engine_adapter.execute(
            sql,
            ticket=None,  # type: ignore[arg-type]
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_missing.value.error_code == ErrorCode.POLICY_DENIED

    # 2. Forged ticket with mismatched connection fails
    forged_ticket = mint_execution_ticket(
        statement_fingerprint="forged_stmt",
        parameter_digest="forged_param",
        connection_id="con_wrong_ce",
    )
    with pytest.raises(EngineError) as exc_forged:
        cross_engine_adapter.execute(
            sql,
            ticket=forged_ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_forged.value.error_code == ErrorCode.POLICY_DENIED

    # 3. Minted ticket matching connection succeeds
    valid_ticket = mint_execution_ticket(
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
        connection_id=cross_engine_adapter.context.connection_id,
    )
    res = cross_engine_adapter.execute(
        sql,
        ticket=valid_ticket,
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
    )
    assert res.status == "ok"
    assert res.rows[0]["val"] == 1


def test_cross_engine_crud_and_transaction_commit(cross_engine_adapter: EngineAdapter) -> None:
    """Transactions commit persistent mutations across all engines (D-91)."""
    cross_engine_adapter.connect()
    cross_engine_adapter.execute_unit(
        "CREATE TABLE ce_users (id INT PRIMARY KEY, name TEXT);",
        _ticket_verified=True,
    )

    # Insert inside transaction
    cross_engine_adapter.begin()
    cross_engine_adapter.execute_unit(
        "INSERT INTO ce_users VALUES (1, 'Alice');",
        _ticket_verified=True,
    )
    cross_engine_adapter.execute_unit(
        "INSERT INTO ce_users VALUES (2, 'Bob');",
        _ticket_verified=True,
    )
    cross_engine_adapter.commit()

    # Query back committed rows
    res = cross_engine_adapter.execute_unit(
        "SELECT id, name FROM ce_users ORDER BY id;",
        _ticket_verified=True,
    )
    assert len(res.rows) == 2
    assert [r["name"] for r in res.rows] == ["Alice", "Bob"]


def test_cross_engine_transaction_rollback(cross_engine_adapter: EngineAdapter) -> None:
    """Transactions roll back cleanly without partial persistence across all engines."""
    cross_engine_adapter.connect()
    cross_engine_adapter.execute_unit(
        "CREATE TABLE ce_users (id INT PRIMARY KEY, name TEXT);",
        _ticket_verified=True,
    )

    # Begin and insert
    cross_engine_adapter.begin()
    cross_engine_adapter.execute_unit(
        "INSERT INTO ce_users VALUES (3, 'Charlie');",
        _ticket_verified=True,
    )
    cross_engine_adapter.rollback()

    # Verify row was rolled back
    res = cross_engine_adapter.execute_unit(
        "SELECT id, name FROM ce_users WHERE id = 3;",
        _ticket_verified=True,
    )
    assert len(res.rows) == 0


def test_cross_engine_savepoint_isolation(cross_engine_adapter: EngineAdapter) -> None:
    """Savepoint rollback restores previous transaction state across all engines."""
    cross_engine_adapter.connect()
    cross_engine_adapter.execute_unit(
        "CREATE TABLE ce_users (id INT PRIMARY KEY, name TEXT);",
        _ticket_verified=True,
    )

    cross_engine_adapter.begin()
    cross_engine_adapter.execute_unit(
        "INSERT INTO ce_users VALUES (10, 'Saved');",
        _ticket_verified=True,
    )

    cross_engine_adapter.create_savepoint("sp_ce")
    cross_engine_adapter.execute_unit(
        "INSERT INTO ce_users VALUES (20, 'Unsaved');",
        _ticket_verified=True,
    )
    cross_engine_adapter.rollback_savepoint("sp_ce")
    cross_engine_adapter.commit()

    res = cross_engine_adapter.execute_unit(
        "SELECT id, name FROM ce_users ORDER BY id;",
        _ticket_verified=True,
    )
    names = [r["name"] for r in res.rows]
    assert "Saved" in names
    assert "Unsaved" not in names


def test_cross_engine_schema_introspection_and_fingerprint_sensitivity(
    cross_engine_adapter: EngineAdapter,
) -> None:
    """Schema introspection produces cryptographic fingerprints sensitive to changes (INV-05)."""
    cross_engine_adapter.connect()
    snap_baseline = cross_engine_adapter.introspect()
    fp_base = snap_baseline.schema_fingerprint

    # Create table
    cross_engine_adapter.execute_unit(
        "CREATE TABLE ce_audit (id INT PRIMARY KEY, log_time TEXT);",
        _ticket_verified=True,
    )
    snap_table = cross_engine_adapter.introspect()
    fp_table = snap_table.schema_fingerprint

    assert fp_table != fp_base, "Schema fingerprint must change when table is created"
    assert any(t.name == "ce_audit" for t in snap_table.tables)

    # Add column
    cross_engine_adapter.execute_unit(
        "ALTER TABLE ce_audit ADD COLUMN details TEXT;",
        _ticket_verified=True,
    )
    snap_altered = cross_engine_adapter.introspect()
    fp_altered = snap_altered.schema_fingerprint

    assert fp_altered != fp_table, "Schema fingerprint must change when column is added"
    audit_table = next(t for t in snap_altered.tables if t.name == "ce_audit")
    col_names = [c.name for c in audit_table.columns]
    assert "details" in col_names


def test_cross_engine_capabilities_no_lowest_common_denominator() -> None:
    """Adapters maintain accurate engine capabilities without false compromises (INV-09)."""
    ctx_sqlite = make_sqlite_context()
    sqlite_adapter = SqliteEngineAdapter(ctx_sqlite)

    ctx_pg = create_postgres_context()
    pg_adapter = PostgresEngineAdapter(ctx_pg)

    # 1. Matches canonical constants
    assert sqlite_adapter.capabilities == SQLITE_CAPABILITIES
    assert pg_adapter.capabilities == POSTGRES_CAPABILITIES

    # 2. Server-side cursors: PostgreSQL supports, SQLite does not
    assert pg_adapter.capabilities.server_side_cursors is True
    assert sqlite_adapter.capabilities.server_side_cursors is False

    # 3. Supported languages: PostgreSQL includes plpgsql, SQLite is sql only
    assert "plpgsql" in pg_adapter.capabilities.supported_languages
    assert sqlite_adapter.capabilities.supported_languages == ["sql", "sqlite_trigger"]

    # 4. Default schemas differ
    assert sqlite_adapter.capabilities.default_schema == "main"
    assert pg_adapter.capabilities.default_schema == "public"
