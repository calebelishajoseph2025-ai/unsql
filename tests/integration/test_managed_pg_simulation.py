"""Integration tests simulating Managed PostgreSQL flavour on core container (Packet 23.5, D-165).

Tests flavour code paths, non-superuser role enforcement, and dropped connection
termination (pg_terminate_backend) without depending on an external cloud service.
"""

from __future__ import annotations

import threading
import time

import psycopg
import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, get_test_pg_dsn
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines.capabilities import MANAGED_POSTGRES_CAPABILITIES
from unsql.engines.postgres import ManagedPostgresEngineAdapter

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")

SIM_USER = "unsql_managed_sim"
SIM_PASS = "SimPassSecret123!"  # noqa: S105


@pytest.fixture(scope="module")
def setup_sim_role() -> None:
    """Provision disposable non-superuser fixture role for managed flavour simulation."""
    admin_dsn = get_test_pg_dsn()
    assert admin_dsn is not None
    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP USER IF EXISTS {SIM_USER};")
        cur.execute(
            f"CREATE USER {SIM_USER} WITH PASSWORD '{SIM_PASS}' "
            "NOSUPERUSER NOCREATEDB NOCREATEROLE;"
        )
        cur.execute(f"GRANT ALL PRIVILEGES ON SCHEMA public TO {SIM_USER};")
        cur.execute(f"GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO {SIM_USER};")
        cur.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO {SIM_USER};")

    yield

    with psycopg.connect(admin_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP OWNED BY {SIM_USER} CASCADE;")
        cur.execute(f"DROP USER IF EXISTS {SIM_USER};")


def get_sim_user_dsn() -> str:
    admin_dsn = get_test_pg_dsn()
    assert admin_dsn is not None
    rest = admin_dsn.split("@")[1]
    return f"postgresql://{SIM_USER}:{SIM_PASS}@{rest}"


def create_sim_context(*, read_only: bool = False) -> ConnectionContext:
    dsn = get_sim_user_dsn()
    return ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="PostgreSQL 16 (Container Simulation)",
        database_name=dsn,
        schema_name="public",
        role_name=SIM_USER,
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


def test_managed_adapter_connect_simulated(setup_sim_role: None) -> None:
    """Managed adapter connects as non-superuser, activating managed capabilities."""
    ctx = create_sim_context()
    adapter = ManagedPostgresEngineAdapter(ctx)
    adapter.connect()

    try:
        assert adapter.is_connected() is True
        assert adapter.capabilities == MANAGED_POSTGRES_CAPABILITIES
        assert adapter.capabilities.is_managed_service is True
        assert adapter.capabilities.superuser_permitted is False
        assert adapter.flavour_info is not None
        assert adapter.flavour_info.is_superuser is False
        assert adapter.flavour_info.user == SIM_USER
    finally:
        adapter.disconnect()


def test_superuser_refused_on_managed_flavour(
    setup_sim_role: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connecting as admin/superuser with managed flavour fails closed per D-165."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_SUPERUSER", raising=False)
    admin_dsn = get_test_pg_dsn()
    assert admin_dsn is not None

    ctx = ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="PostgreSQL 16",
        database_name=admin_dsn,
        schema_name="public",
        role_name="unsql_admin",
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

    adapter = ManagedPostgresEngineAdapter(ctx)
    with pytest.raises(PolicyError) as exc_info:
        adapter.connect()
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "Refused superuser role" in exc_info.value.message


def test_transactional_ddl_and_crud_on_simulated_managed(setup_sim_role: None) -> None:
    """Managed PostgreSQL flavour retains transactional DDL rollback and CRUD functionality."""
    ctx = create_sim_context()
    adapter = ManagedPostgresEngineAdapter(ctx)
    adapter.connect()

    try:
        # 1. Rollback DDL test
        adapter.begin()
        res_create = adapter.execute_unit(
            "CREATE TABLE _sim_tx_test (id INT PRIMARY KEY, name TEXT);",
            _ticket_verified=True,
        )
        assert res_create.status == "ok"
        adapter.rollback()

        # Verify table does not exist
        res_verify = adapter.execute_unit(
            "SELECT to_regclass('public._sim_tx_test') as tbl;",
            _ticket_verified=True,
        )
        assert res_verify.rows[0]["tbl"] is None

        # 2. Permanent table CRUD test
        adapter.execute_unit(
            "CREATE TABLE _sim_crud_test (id INT PRIMARY KEY, title TEXT);",
            _ticket_verified=True,
        )
        adapter.execute_unit(
            "INSERT INTO _sim_crud_test (id, title) VALUES (1, 'Order 1001');",
            _ticket_verified=True,
        )
        select_res = adapter.execute_unit(
            "SELECT title FROM _sim_crud_test WHERE id = 1;",
            _ticket_verified=True,
        )
        assert select_res.rows[0]["title"] == "Order 1001"
        adapter.execute_unit("DROP TABLE _sim_crud_test;", _ticket_verified=True)
    finally:
        adapter.disconnect()


def test_dropped_connection_termination_simulation(setup_sim_role: None) -> None:
    """pg_terminate_backend mid-write is reported as outcome_unknown and not retried (D-165)."""
    admin_dsn = get_test_pg_dsn()
    assert admin_dsn is not None

    ctx = create_sim_context()
    adapter = ManagedPostgresEngineAdapter(ctx)
    adapter.connect()

    # Pre-create table for write test
    adapter.execute_unit(
        "CREATE TABLE IF NOT EXISTS _sim_term_test (id INT, val TEXT);",
        _ticket_verified=True,
    )

    raw_conn = adapter.raw_connection
    assert raw_conn is not None
    target_pid = raw_conn.info.backend_pid

    # Spawn thread to terminate backend after short delay while write runs
    def kill_backend() -> None:
        time.sleep(0.05)
        with psycopg.connect(admin_dsn, autocommit=True) as admin_conn, admin_conn.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(%s);", (target_pid,))

    killer_thread = threading.Thread(target=kill_backend)
    killer_thread.start()

    # Execute a statement that will be interrupted by backend termination
    # Using pg_sleep inside the write to ensure termination occurs while executing
    res = adapter.execute_unit(
        "INSERT INTO _sim_term_test SELECT 1, pg_sleep(2)::text;",
        _ticket_verified=True,
    )
    killer_thread.join()

    # Verify D-165 outcome unknown contract
    assert res.status == "error"
    assert res.transaction_outcome == "outcome_unknown"
    assert res.cancellation_state == "outcome_unknown"
    assert res.error_code == ErrorCode.ENGINE_CONNECT_FAILED.value
    assert "outcome unknown" in res.verification_result.details
    assert "never retried per D-165" in res.verification_result.details
    assert adapter.is_connected() is False

    # Cleanup table via admin
    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn, admin_conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS _sim_term_test;")
