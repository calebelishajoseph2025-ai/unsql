"""Integration tests for Oracle least-privilege users and session tagging (Packet 18.8).

Proves that:
1. Session tagging sets MODULE='UNSQL', ACTION='core', and CLIENT_INFO to session ID (D-130).
2. The session tags never leak user name, SQL, or user data (D-130).
3. Bootstrap statements are a constant, immutable tuple (D-77).
4. Fixture users unsql_ro and unsql_rw prove database-native denial (D-134, INV-08).
   - unsql_ro: can SELECT, but INSERT/UPDATE/DELETE/DDL fail closed with ORA-01031 at engine level.
   - unsql_rw: can SELECT, INSERT, UPDATE, but DELETE and DDL fail closed with ORA-01031.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Generator

import pytest

try:
    import oracledb
except ImportError:
    oracledb = None  # type: ignore[assignment]

from tests.unit.test_oracle_connection import (
    get_test_oracle_dsn,
    is_oracle_reachable,
)
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.oracle import (
    ORACLE_BOOTSTRAP_STATEMENTS,
    OracleEngineAdapter,
    parse_oracle_dsn,
)

ORACLE_DSN = get_test_oracle_dsn()
ORACLE_AVAILABLE = bool(ORACLE_DSN and is_oracle_reachable())

pytestmark = pytest.mark.skipif(
    not ORACLE_AVAILABLE,
    reason="Oracle instance not reachable or oracledb extra not installed",
)


def _create_oracle_context(
    dsn: str,
    read_only: bool = False,
    conn_id: str | None = None,
) -> ConnectionContext:
    cfg = parse_oracle_dsn(dsn)
    return ConnectionContext(
        connection_id=conn_id or str(ConnectionID.generate()),
        engine="oracle",
        server_version="23.26",
        database_name=dsn,
        schema_name=cfg["user"].upper(),
        role_name=cfg["user"].lower(),
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=False,
            preview_rollback_safe=False,
            write_observation=False,
        ),
        secret_references={},
    )


def test_oracle_bootstrap_statements_constant() -> None:
    """Bootstrap statements are constant and immutable (D-77)."""
    assert isinstance(ORACLE_BOOTSTRAP_STATEMENTS, tuple)
    assert len(ORACLE_BOOTSTRAP_STATEMENTS) > 0
    for stmt in ORACLE_BOOTSTRAP_STATEMENTS:
        assert isinstance(stmt, str)
        assert "UNSQL" in stmt


def test_oracle_session_tagging() -> None:
    """Oracle connection tags session with DBMS_APPLICATION_INFO (D-130)."""
    session_id = str(ConnectionID.generate())
    assert ORACLE_DSN is not None
    ctx = _create_oracle_context(ORACLE_DSN, conn_id=session_id)
    adapter = OracleEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        cur = adapter.raw_connection.cursor()
        cur.execute(
            "SELECT SYS_CONTEXT('USERENV', 'CLIENT_INFO'), "
            "       SYS_CONTEXT('USERENV', 'MODULE'), "
            "       SYS_CONTEXT('USERENV', 'ACTION') FROM DUAL"
        )
        row = cur.fetchone()
        assert row is not None
        client_info, module, action = row
        assert client_info == session_id
        assert module == "UNSQL"
        assert action == "core"

        # Security invariant (D-130): Tag never contains username, SQL, or data
        cfg = parse_oracle_dsn(ORACLE_DSN)
        assert cfg["user"].lower() not in client_info.lower()
        assert "select" not in client_info.lower()
    finally:
        adapter.disconnect()


@pytest.fixture(scope="module")
def setup_oracle_least_privilege_tables() -> Generator[dict[str, str], None, None]:
    """Create test table in UNSQL_TEST schema and grant permissions to unsql_ro and unsql_rw."""
    assert ORACLE_DSN is not None
    admin_ctx = _create_oracle_context(ORACLE_DSN)
    admin_adapter = OracleEngineAdapter(admin_ctx)
    admin_adapter.connect()
    assert admin_adapter.raw_connection is not None

    cfg = parse_oracle_dsn(ORACLE_DSN)
    test_table = "CE_ORACLE_PRIV_TABLE"
    schema = cfg["user"].upper()

    cur = admin_adapter.raw_connection.cursor()
    with contextlib.suppress(Exception):
        cur.execute(f"DROP TABLE {test_table} PURGE")

    # Create table owned by UNSQL_TEST
    cur.execute(f"CREATE TABLE {test_table} (id NUMBER PRIMARY KEY, val VARCHAR2(100))")
    cur.execute(f"INSERT INTO {test_table} VALUES (1, 'initial_entry')")  # noqa: S608
    admin_adapter.raw_connection.commit()

    # Grant privileges
    cur.execute(f"GRANT SELECT ON {test_table} TO unsql_ro")
    cur.execute(f"GRANT SELECT, INSERT, UPDATE ON {test_table} TO unsql_rw")
    admin_adapter.raw_connection.commit()
    cur.close()

    # Sleep briefly to ensure Oracle SCN/timestamp advances past DDL (prevents ORA-01466)
    time.sleep(3.0)

    ro_dsn_ro = f"unsql_ro:{cfg['password']}@{cfg['host']}:{cfg['port']}/{cfg['service_name']}"
    rw_dsn = f"unsql_rw:{cfg['password']}@{cfg['host']}:{cfg['port']}/{cfg['service_name']}"

    yield {
        "admin_schema": schema,
        "table_name": test_table,
        "ro_dsn": ro_dsn_ro,
        "rw_dsn": rw_dsn,
    }

    # Teardown
    admin_adapter.connect()
    assert admin_adapter.raw_connection is not None
    cur = admin_adapter.raw_connection.cursor()
    with contextlib.suppress(Exception):
        cur.execute(f"DROP TABLE {test_table} PURGE")
    cur.close()
    admin_adapter.disconnect()


def test_oracle_readonly_user_native_denial(
    setup_oracle_least_privilege_tables: dict[str, str],
) -> None:
    """unsql_ro can SELECT but INSERT/UPDATE/DELETE/DDL fail closed (INV-08, D-134)."""
    fixture = setup_oracle_least_privilege_tables
    schema = fixture["admin_schema"]
    table = fixture["table_name"]

    ro_ctx = _create_oracle_context(fixture["ro_dsn"], read_only=True)
    ro_adapter = OracleEngineAdapter(ro_ctx)
    ro_adapter.connect()
    assert ro_adapter.raw_connection is not None

    try:
        cur = ro_adapter.raw_connection.cursor()

        # 1. SELECT is permitted
        cur.execute(f"SELECT id, val FROM {schema}.{table} WHERE id = 1")  # noqa: S608
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 1
        assert row[1] == "initial_entry"

        # 2. INSERT denied by Oracle kernel
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"INSERT INTO {schema}.{table} (id, val) VALUES (2, 'tamper')")  # noqa: S608
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900", "ORA-01456")) or (
            "privilege" in err_msg.lower() or "read-only" in err_msg.lower()
        )

        # 3. UPDATE denied by Oracle kernel
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"UPDATE {schema}.{table} SET val = 'tamper' WHERE id = 1")  # noqa: S608
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900", "ORA-01456")) or (
            "privilege" in err_msg.lower() or "read-only" in err_msg.lower()
        )

        # 4. DELETE denied by Oracle kernel
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"DELETE FROM {schema}.{table} WHERE id = 1")  # noqa: S608
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900", "ORA-01456")) or (
            "privilege" in err_msg.lower() or "read-only" in err_msg.lower()
        )

        # 5. DDL (DROP TABLE) denied by Oracle kernel
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"DROP TABLE {schema}.{table}")
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900", "ORA-01456")) or (
            "privilege" in err_msg.lower()
        )
    finally:
        ro_adapter.disconnect()


def test_oracle_controlled_write_user_native_denial(
    setup_oracle_least_privilege_tables: dict[str, str],
) -> None:
    """unsql_rw can SELECT, INSERT, UPDATE, but DELETE and DDL fail closed (INV-08, D-134)."""
    fixture = setup_oracle_least_privilege_tables
    schema = fixture["admin_schema"]
    table = fixture["table_name"]

    rw_ctx = _create_oracle_context(fixture["rw_dsn"], read_only=False)
    rw_adapter = OracleEngineAdapter(rw_ctx)
    rw_adapter.connect()
    assert rw_adapter.raw_connection is not None

    try:
        cur = rw_adapter.raw_connection.cursor()

        # 1. SELECT permitted
        cur.execute(f"SELECT COUNT(*) FROM {schema}.{table}")  # noqa: S608
        assert cur.fetchone() is not None

        # 2. INSERT permitted
        cur.execute(f"INSERT INTO {schema}.{table} (id, val) VALUES (10, 'writer_row')")  # noqa: S608
        rw_adapter.raw_connection.commit()

        cur.execute(f"SELECT val FROM {schema}.{table} WHERE id = 10")  # noqa: S608
        assert cur.fetchone()[0] == "writer_row"

        # 3. UPDATE permitted
        cur.execute(f"UPDATE {schema}.{table} SET val = 'writer_updated' WHERE id = 10")  # noqa: S608
        rw_adapter.raw_connection.commit()

        cur.execute(f"SELECT val FROM {schema}.{table} WHERE id = 10")  # noqa: S608
        assert cur.fetchone()[0] == "writer_updated"

        # 4. DELETE denied natively by engine (ORA-01031 or ORA-41900)
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"DELETE FROM {schema}.{table} WHERE id = 10")  # noqa: S608
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900")) or (
            "privilege" in err_msg.lower()
        )

        # 5. DDL (DROP TABLE) denied natively by engine (ORA-01031 or ORA-41900)
        with pytest.raises(Exception) as exc_info:  # noqa: PT011
            cur.execute(f"DROP TABLE {schema}.{table}")
        err_msg = str(exc_info.value)
        assert any(code in err_msg for code in ("ORA-01031", "ORA-41900")) or (
            "privilege" in err_msg.lower()
        )
    finally:
        rw_adapter.disconnect()
