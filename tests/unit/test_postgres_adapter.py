"""Unit and integration tests for PostgresEngineAdapter.

Covers Packet 7.1, INV-02, INV-08, INV-09, D-77, D-95, D-130:
- Connecting to PostgreSQL with session tagging application_name='unsql' (D-130)
- Bootstrap statements: search_path, timeouts, read-only mode (D-77, D-95)
- Explicit capability declarations (INV-09)
- Ticket-mediated execution (D-70, INV-02)
- Parameterized query execution and result extraction
- Error mapping from psycopg exceptions to ErrorCode
- Transaction and savepoint management (D-91)
- Driver cancellation (INV-13, D-23)
- Trigger introspection
"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from unittest.mock import Mock

import psycopg
import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.postgres import (
    POSTGRES_BOOTSTRAP_READONLY_STATEMENTS,
    POSTGRES_BOOTSTRAP_STATEMENTS,
    POSTGRES_CAPABILITIES,
    PostgresEngineAdapter,
)


def get_test_pg_dsn() -> str | None:
    """Resolve PostgreSQL DSN from environment or tests/docker/.env."""
    if "UNSQL_TEST_PG_DSN" in os.environ:
        return os.environ["UNSQL_TEST_PG_DSN"]

    env_path = Path(__file__).resolve().parent.parent.parent / "tests" / "docker" / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text().splitlines():
            cleaned = raw_line.strip()
            if cleaned.startswith("POSTGRES_TEST_PASSWORD="):
                pw = cleaned.split("=", 1)[1].strip()
                return f"postgresql://unsql_admin:{pw}@127.0.0.1:5432/unsql_test_db"
    return None


def is_postgres_reachable() -> bool:
    dsn = get_test_pg_dsn()
    if not dsn:
        return False
    try:
        with psycopg.connect(dsn, connect_timeout=2) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1;")
            return cur.fetchone() == (1,)
    except Exception:
        return False


PG_AVAILABLE = is_postgres_reachable()
skip_without_postgres = pytest.mark.skipif(
    not PG_AVAILABLE,
    reason="PostgreSQL test container or UNSQL_TEST_PG_DSN not reachable",
)


def create_postgres_context(
    *,
    read_only: bool = False,
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
    schema_name: str = "public",
) -> ConnectionContext:
    dsn = get_test_pg_dsn() or (
        "postgresql://unsql_admin:dummy@127.0.0.1:5432/unsql_test_db?connect_timeout=2"
    )
    return ConnectionContext(
        connection_id=connection_id,
        engine="postgres",
        server_version="16.8",
        database_name=dsn,
        schema_name=schema_name,
        role_name="unsql_admin",
        read_only=read_only,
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


@pytest.mark.parametrize("dsn_timeout", ["", "?connect_timeout=7"])
def test_postgres_uses_bounded_default_connection_timeout(
    dsn_timeout: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PGCONNECT_TIMEOUT", raising=False)
    connect = Mock(side_effect=psycopg.OperationalError("connection timed out"))
    monkeypatch.setattr(psycopg, "connect", connect)
    dsn = f"postgresql://operator@127.0.0.1/sample{dsn_timeout}"
    ctx = create_postgres_context().model_copy(update={"database_name": dsn})

    with pytest.raises(EngineError) as exc_info:
        PostgresEngineAdapter(ctx).connect()
    assert exc_info.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED
    assert connect.call_args.kwargs["conninfo"] == dsn
    if dsn_timeout:
        assert "connect_timeout" not in connect.call_args.kwargs
    else:
        assert connect.call_args.kwargs["connect_timeout"] == 10


@pytest.fixture
def pg_adapter() -> Generator[PostgresEngineAdapter, None, None]:
    if not PG_AVAILABLE:
        pytest.skip("PostgreSQL container not reachable")
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    with adapter.raw_connection.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS test_pg_users CASCADE;")
        cur.execute("CREATE TABLE test_pg_users (id INT PRIMARY KEY, name TEXT, balance INT);")
        adapter.raw_connection.commit()
    yield adapter
    adapter.disconnect()


def test_capabilities_declaration() -> None:
    """PostgresEngineAdapter explicitly declares engine capabilities (INV-09)."""
    caps = POSTGRES_CAPABILITIES
    assert caps.ddl_transactions is True
    assert caps.savepoints is True
    assert caps.cancellation is True
    assert caps.preview_rollback_safe is True
    assert caps.write_observation is True
    assert caps.read_only_transactions is True
    assert caps.server_side_cursors is True
    assert "plpgsql" in caps.supported_languages


def test_bootstrap_statements_constant() -> None:
    """Bootstrap statements are constant and defined per D-77, D-95."""
    assert any("statement_timeout" in s for s in POSTGRES_BOOTSTRAP_STATEMENTS)
    assert any("lock_timeout" in s for s in POSTGRES_BOOTSTRAP_STATEMENTS)
    assert any("idle_in_transaction_session_timeout" in s for s in POSTGRES_BOOTSTRAP_STATEMENTS)
    assert any("search_path" in s for s in POSTGRES_BOOTSTRAP_STATEMENTS)
    assert any("read_only" in s for s in POSTGRES_BOOTSTRAP_READONLY_STATEMENTS)


@skip_without_postgres
def test_connect_and_session_tagging(pg_adapter: PostgresEngineAdapter) -> None:
    """Connection establishes successfully and marks application_name='unsql' (D-130)."""
    assert pg_adapter.is_connected() is True
    health = pg_adapter.health_check()
    assert health.ok is True
    assert health.server_version is not None
    assert "16." in health.server_version or "17." in health.server_version

    # Check application_name in current_setting
    res = pg_adapter.execute_unit("SHOW application_name;", _ticket_verified=True)
    assert res.rows[0]["application_name"] == "unsql"


@skip_without_postgres
def test_ticket_verification_enforced(pg_adapter: PostgresEngineAdapter) -> None:
    """execute() strictly validates ExecutionTicket (D-70, INV-02)."""
    sql = "SELECT 1 AS val;"
    stmt_fp = "stmt_fp_dummy"
    param_dg = "param_dg_dummy"

    # 1. Missing ticket fails
    with pytest.raises(EngineError) as exc_missing:
        pg_adapter.execute(
            sql,
            ticket=None,  # type: ignore[arg-type]
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_missing.value.error_code == ErrorCode.POLICY_DENIED

    # 2. Forged ticket fails
    bad_ticket = mint_execution_ticket(
        statement_fingerprint="forged_stmt",
        parameter_digest="forged_param",
        connection_id="con_wrong",
    )
    with pytest.raises(EngineError) as exc_forged:
        pg_adapter.execute(
            sql,
            ticket=bad_ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_forged.value.error_code == ErrorCode.POLICY_DENIED

    # 3. Valid ticket succeeds
    good_ticket = mint_execution_ticket(
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
        connection_id=pg_adapter.context.connection_id,
    )
    res = pg_adapter.execute(
        sql,
        ticket=good_ticket,
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
    )
    assert res.status == "ok"
    assert res.rows[0]["val"] == 1


@skip_without_postgres
def test_parameterized_crud_and_transaction(pg_adapter: PostgresEngineAdapter) -> None:
    """CRUD operations execute with parameter binding and commit (D-91)."""
    # Insert with parameters
    res_ins = pg_adapter.execute_unit(
        "INSERT INTO test_pg_users (id, name, balance) VALUES (%s, %s, %s);",
        params=(1, "Alice", 100),
        _ticket_verified=True,
    )
    assert res_ins.rows_affected == 1

    # Select
    res_sel = pg_adapter.execute_unit(
        "SELECT id, name, balance FROM test_pg_users WHERE id = %s;",
        params=(1,),
        _ticket_verified=True,
    )
    assert len(res_sel.rows) == 1
    assert res_sel.rows[0]["name"] == "Alice"
    assert res_sel.rows[0]["balance"] == 100


@skip_without_postgres
def test_savepoint_rollback(pg_adapter: PostgresEngineAdapter) -> None:
    """Savepoint creation and rollback operates natively (D-91)."""
    pg_adapter.begin()
    pg_adapter.execute_unit(
        "INSERT INTO test_pg_users (id, name, balance) VALUES (%s, %s, %s);",
        params=(2, "Bob", 200),
        _ticket_verified=True,
    )

    pg_adapter.create_savepoint("sp_test")
    pg_adapter.execute_unit(
        "INSERT INTO test_pg_users (id, name, balance) VALUES (%s, %s, %s);",
        params=(3, "Charlie", 300),
        _ticket_verified=True,
    )

    # Rollback savepoint: Charlie undone, Bob preserved
    pg_adapter.rollback_savepoint("sp_test")
    pg_adapter.commit()

    res = pg_adapter.execute_unit(
        "SELECT id, name FROM test_pg_users ORDER BY id;",
        _ticket_verified=True,
    )
    names = [r["name"] for r in res.rows]
    assert "Bob" in names
    assert "Charlie" not in names


@skip_without_postgres
def test_read_only_mode_blocks_writes() -> None:
    """read_only connection context enforces read_only transaction state (D-95)."""
    ctx_ro = create_postgres_context(read_only=True)
    adapter_ro = PostgresEngineAdapter(ctx_ro)
    adapter_ro.connect()
    try:
        with pytest.raises(EngineError) as exc_info:
            adapter_ro.execute_unit(
                "INSERT INTO test_pg_users (id, name, balance) VALUES (99, 'evil', 0);",
                _ticket_verified=True,
                raise_on_error=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter_ro.disconnect()


@skip_without_postgres
def test_error_code_mapping(pg_adapter: PostgresEngineAdapter) -> None:
    """PostgreSQL errors map deterministically to ErrorCode."""
    # Syntax error -> ANALYSIS_UNPARSEABLE
    err_syntax = pg_adapter.execute_unit("SELCT 1;", _ticket_verified=True)
    assert err_syntax.status == "error"
    assert err_syntax.error_code == ErrorCode.ANALYSIS_UNPARSEABLE.value

    # Table not found -> ANALYSIS_AMBIGUOUS_TARGET
    err_tbl = pg_adapter.execute_unit(
        "SELECT * FROM non_existent_table_xyz;",
        _ticket_verified=True,
    )
    assert err_tbl.status == "error"
    assert err_tbl.error_code == ErrorCode.ANALYSIS_AMBIGUOUS_TARGET.value


@skip_without_postgres
def test_trigger_introspection(pg_adapter: PostgresEngineAdapter) -> None:
    """Adapter introspects triggers on tables to identify implicit side effects (D-95)."""
    # Create an audit log table and a trigger
    pg_adapter.execute_unit(
        "CREATE TABLE IF NOT EXISTS test_pg_audit (id SERIAL PRIMARY KEY, note TEXT);",
        _ticket_verified=True,
    )
    pg_adapter.execute_unit(
        """
        CREATE OR REPLACE FUNCTION audit_user_trigger_fn()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO test_pg_audit (note) VALUES ('user modified');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        _ticket_verified=True,
    )
    pg_adapter.execute_unit(
        """
        DROP TRIGGER IF EXISTS trg_audit_users ON test_pg_users;
        CREATE TRIGGER trg_audit_users
        AFTER INSERT ON test_pg_users
        FOR EACH ROW
        EXECUTE FUNCTION audit_user_trigger_fn();
        """,
        _ticket_verified=True,
    )

    triggers = pg_adapter.introspect_triggers("test_pg_users")
    assert len(triggers) >= 1
    trg = next(t for t in triggers if t["name"] == "trg_audit_users")
    assert trg["table"] == "test_pg_users"
    assert trg["timing"] in ("AFTER", "after")
    assert "INSERT" in trg["event"]


def test_postgres_operator_intervention_disconnect_normalization() -> None:
    """SQLSTATE 57P operator intervention codes normalize to ENGINE_CONNECT_FAILED."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)

    class DummyInterventionError(Exception):
        def __init__(self, code: str) -> None:
            self.sqlstate = code

    for code in ("57P01", "57P02", "57P03", "57P04", "57P05"):
        err = DummyInterventionError(code)
        norm = adapter.normalize_error(err)
        assert norm.error_code == ErrorCode.ENGINE_CONNECT_FAILED, f"Failed for {code}"
        assert norm.native_code == code

