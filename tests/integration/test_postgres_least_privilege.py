"""Integration tests for PostgreSQL least-privilege roles and native boundary (Packet 7.5, INV-08).

Proves that:
1. Database privileges are the final boundary (INV-08).
2. Read-only database credentials block mutation at the engine level even if client-side
   policy is deliberately misconfigured, bypassed, or disabled in a negative control fixture.
3. Controlled-write database credentials permit authorized INSERT/UPDATE but natively deny
   destructive DELETE or structural DDL (DROP TABLE).
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import psycopg
import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.ids import ConnectionID
from unsql.engines.postgres import PostgresEngineAdapter

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")


def _clean_roles(cur: psycopg.Cursor[Any]) -> None:
    cur.execute("DROP TABLE IF EXISTS test_priv_table CASCADE;")
    cur.execute(
        "SELECT rolname FROM pg_catalog.pg_roles "
        "WHERE rolname IN ('unsql_test_readonly', 'unsql_test_writer');"
    )
    existing_roles = [r["rolname"] for r in cur.fetchall()]
    for role in existing_roles:
        cur.execute(f"DROP OWNED BY {role} CASCADE;")
        cur.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role};")
        cur.execute(f"REVOKE ALL ON SCHEMA public FROM {role};")
        cur.execute(f"REVOKE CONNECT ON DATABASE unsql_test_db FROM {role};")
        cur.execute(f"DROP ROLE IF EXISTS {role};")


@pytest.fixture(scope="module")
def setup_least_privilege_roles() -> Generator[None, None, None]:
    """Create test roles with distinct privileges and clean them up after tests."""
    admin_ctx = create_postgres_context()
    admin_adapter = PostgresEngineAdapter(admin_ctx)
    admin_adapter.connect()
    assert admin_adapter.raw_connection is not None

    try:
        with admin_adapter.raw_connection.cursor() as cur:
            _clean_roles(cur)

            # Create table owned by admin
            cur.execute("CREATE TABLE test_priv_table (id INT PRIMARY KEY, name TEXT);")
            cur.execute("INSERT INTO test_priv_table VALUES (1, 'initial_record');")

            # 1. Read-only role: strictly SELECT on test_priv_table
            cur.execute("CREATE ROLE unsql_test_readonly WITH LOGIN PASSWORD 'ro_secret_pw_2026';")
            cur.execute("GRANT USAGE ON SCHEMA public TO unsql_test_readonly;")
            cur.execute("GRANT SELECT ON TABLE test_priv_table TO unsql_test_readonly;")

            # 2. Controlled-write role: SELECT, INSERT, UPDATE (no DELETE, no DDL)
            cur.execute(
                "CREATE ROLE unsql_test_writer WITH LOGIN PASSWORD 'writer_secret_pw_2026';"
            )
            cur.execute("GRANT USAGE ON SCHEMA public TO unsql_test_writer;")
            cur.execute(
                "GRANT SELECT, INSERT, UPDATE ON TABLE test_priv_table TO unsql_test_writer;"
            )

            admin_adapter.raw_connection.commit()

        yield

    finally:
        admin_adapter.connect()
        assert admin_adapter.raw_connection is not None
        with admin_adapter.raw_connection.cursor() as cur:
            _clean_roles(cur)
            admin_adapter.raw_connection.commit()
        admin_adapter.disconnect()


@pytest.mark.invariant("INV-08", "positive")
def test_readonly_user_positive_select(setup_least_privilege_roles: None) -> None:
    """Read-only user can query authorized table."""
    dsn = "postgresql://unsql_test_readonly:ro_secret_pw_2026@127.0.0.1:5432/unsql_test_db"
    ctx = ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="16.8",
        database_name=dsn,
        schema_name="public",
        role_name="unsql_test_readonly",
        read_only=True,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    try:
        res = adapter.execute_unit("SELECT id, name FROM test_priv_table;", _ticket_verified=True)
        assert res.status == "ok"
        assert len(res.rows) == 1
        assert res.rows[0]["name"] == "initial_record"
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-08", "negative")
def test_inv08_readonly_user_negative_control_mutation_blocked(
    setup_least_privilege_roles: None,
) -> None:
    """Negative control (INV-08): client gateway bypass cannot bypass native engine permissions.

    Even if read_only=False at the client configuration level and ticket verification
    is bypassed, the PostgreSQL server natively rejects the mutation with SQLSTATE 42501.
    """
    dsn = "postgresql://unsql_test_readonly:ro_secret_pw_2026@127.0.0.1:5432/unsql_test_db"
    # Deliberately configure client as read_only=False to test native database enforcement
    ctx_bypassed = ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="16.8",
        database_name=dsn,
        schema_name="public",
        role_name="unsql_test_readonly",
        read_only=False,  # Client-side gateway is set to permit writes
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = PostgresEngineAdapter(ctx_bypassed)
    adapter.connect()
    try:
        # 1. Attempt INSERT -> rejected by PostgreSQL engine
        with pytest.raises(EngineError) as exc_ins:
            adapter.execute_unit(
                "INSERT INTO test_priv_table VALUES (99, 'unauthorized');",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_ins.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_ins.value.native_code == "42501"

        # 2. Attempt UPDATE -> rejected by PostgreSQL engine
        with pytest.raises(EngineError) as exc_upd:
            adapter.execute_unit(
                "UPDATE test_priv_table SET name = 'tampered' WHERE id = 1;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_upd.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_upd.value.native_code == "42501"

        # 3. Attempt DELETE -> rejected by PostgreSQL engine
        with pytest.raises(EngineError) as exc_del:
            adapter.execute_unit(
                "DELETE FROM test_priv_table WHERE id = 1;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_del.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_del.value.native_code == "42501"

        # 4. Attempt DDL DROP -> rejected by PostgreSQL engine
        with pytest.raises(EngineError) as exc_drop:
            adapter.execute_unit(
                "DROP TABLE test_priv_table;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_drop.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_drop.value.native_code == "42501"
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-08", "negative")
@pytest.mark.invariant("INV-08", "positive")
def test_controlled_writer_permissions_and_boundaries(
    setup_least_privilege_roles: None,
) -> None:
    """Writer role has bounded DML privileges but is blocked from DELETE and DDL (INV-08)."""
    dsn = "postgresql://unsql_test_writer:writer_secret_pw_2026@127.0.0.1:5432/unsql_test_db"
    ctx = ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="16.8",
        database_name=dsn,
        schema_name="public",
        role_name="unsql_test_writer",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    try:
        # 1. INSERT is permitted
        res_ins = adapter.execute_unit(
            "INSERT INTO test_priv_table VALUES (2, 'writer_added');",
            _ticket_verified=True,
        )
        assert res_ins.status == "ok"
        assert res_ins.rows_affected == 1

        # 2. UPDATE is permitted
        res_upd = adapter.execute_unit(
            "UPDATE test_priv_table SET name = 'writer_updated' WHERE id = 2;",
            _ticket_verified=True,
        )
        assert res_upd.status == "ok"
        assert res_upd.rows_affected == 1

        # 3. DELETE is denied at engine level (SQLSTATE 42501)
        with pytest.raises(EngineError) as exc_del:
            adapter.execute_unit(
                "DELETE FROM test_priv_table WHERE id = 2;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_del.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_del.value.native_code == "42501"

        # 4. DROP TABLE is denied at engine level (SQLSTATE 42501)
        with pytest.raises(EngineError) as exc_drop:
            adapter.execute_unit(
                "DROP TABLE test_priv_table;",
                raise_on_error=True,
                _ticket_verified=True,
            )
        assert exc_drop.value.error_code == ErrorCode.POLICY_DENIED
        assert exc_drop.value.native_code == "42501"
    finally:
        adapter.disconnect()
