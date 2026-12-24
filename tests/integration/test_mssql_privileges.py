"""Integration tests for Microsoft SQL Server session tagging and least privilege (D-130, D-165)."""

import os
import shutil
import subprocess

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines.mssql import MSSQLConnectionConfig, MSSQLEngineAdapter

MSSQL_HOST = "127.0.0.1"
MSSQL_PORT = 1433
MSSQL_PASS = os.environ.get("MSSQL_TEST_PASSWORD", "")
USER_PASS = "Unsql_Test_123!"  # noqa: S105


def _create_adapter(
    user: str,
    password: str,
    conn_id: str | None = None,
    *,
    read_only: bool = False,
) -> MSSQLEngineAdapter:
    effective_id = conn_id or ConnectionID.generate().value
    config = MSSQLConnectionConfig(
        host=MSSQL_HOST,
        port=MSSQL_PORT,
        user=user,
        password=password,
        database="master",
        schema_name="dbo",
        trust_server_certificate=True,
    )
    caps = ConnectionCapabilities(
        transactional_ddl=True,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=True,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=effective_id,
        engine="mssql",
        server_version="2022",
        database_name="master",
        schema_name="dbo",
        role_name=user,
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:MSSQL_TEST_PASSWORD"},
    )
    return MSSQLEngineAdapter(context=context, config=config)


@pytest.fixture(scope="module")
def setup_mssql_privilege_environment() -> None:
    """Ensure test users and test table exist before running privilege tests."""
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("The SQL Server privilege suite requires the disposable Docker fixture.")
    result = subprocess.run(  # noqa: S603
        [
            docker, "ps", "--filter", "name=^/unsql-test-mssql$",
            "--filter", "label=com.unsql.test=true",
            "--filter", "label=com.unsql.engine=mssql", "--format", "{{.Ports}}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode or "127.0.0.1:1433->1433/tcp" not in result.stdout:
        pytest.skip("The labelled SQL Server fixture is not bound to 127.0.0.1:1433.")
    os.environ["UNSQL_TEST_ALLOW_SA"] = "1"
    admin = _create_adapter("sa", MSSQL_PASS)
    admin.connect()

    # Recreate logins and users
    for user, role in [("unsql_ro", "db_datareader"), ("unsql_rw", "db_datareader,db_datawriter")]:
        admin.execute_unit(
            f"IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = '{user}') "  # noqa: S608
            f"DROP LOGIN {user};"
        )
        admin.execute_unit(
            f"CREATE LOGIN {user} WITH PASSWORD = '{USER_PASS}', CHECK_POLICY = OFF;"
        )
        admin.execute_unit(
            f"IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = '{user}') "  # noqa: S608
            f"DROP USER {user};"
        )
        admin.execute_unit(f"CREATE USER {user} FOR LOGIN {user};")
        for r in role.split(","):
            admin.execute_unit(f"ALTER ROLE {r} ADD MEMBER {user};")

    # Seed test table
    admin.execute_unit(
        "IF OBJECT_ID('dbo.test_priv_items', 'U') IS NOT NULL DROP TABLE dbo.test_priv_items;"
    )
    admin.execute_unit(
        """
        CREATE TABLE dbo.test_priv_items (
            id INT PRIMARY KEY,
            val NVARCHAR(100) NOT NULL
        );
        """
    )
    admin.execute_unit("INSERT INTO dbo.test_priv_items (id, val) VALUES (1, 'initial');")
    admin.commit()
    admin.disconnect()


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_mssql_privilege_environment")
def test_session_tagging_and_invariants() -> None:
    """SQL Server connection tags session with APP=unsql and SESSION_CONTEXT (D-130)."""
    conn_id = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    adapter = _create_adapter("unsql_ro", USER_PASS, conn_id, read_only=True)
    adapter.connect()

    try:
        # Check APP_NAME()
        res_app = adapter.execute_query("SELECT APP_NAME() AS app_name;")
        assert res_app.rows[0]["app_name"] == "unsql"

        # Check SESSION_CONTEXT(N'unsql_session')
        res_ctx = adapter.execute_query(
            "SELECT CAST(SESSION_CONTEXT(N'unsql_session') AS NVARCHAR(100)) AS s_id;"
        )
        tag = res_ctx.rows[0]["s_id"]
        assert tag == conn_id

        # Security invariant (D-130): Tag never contains password, raw SQL, or customer data
        assert USER_PASS not in tag
        assert "SELECT" not in tag
        assert "dbo" not in tag
    finally:
        adapter.disconnect()


def test_refuse_sa_without_explicit_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Privileged 'sa' role connection is refused without UNSQL_TEST_ALLOW_SA=1 (D-165)."""
    monkeypatch.setenv("UNSQL_TEST_ALLOW_SA", "0")
    adapter = _create_adapter("sa", MSSQL_PASS)
    with pytest.raises(PolicyError) as exc_info:
        adapter.connect()
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "privileged role 'sa'" in exc_info.value.message


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_mssql_privilege_environment")
def test_read_only_user_native_denial() -> None:
    """User unsql_ro can SELECT but mutations and DDL are denied natively."""
    adapter = _create_adapter("unsql_ro", USER_PASS, read_only=True)
    adapter.connect()

    try:
        # SELECT succeeds
        sel = adapter.execute_query("SELECT id, val FROM dbo.test_priv_items;")
        assert sel.status == "ok"
        assert len(sel.rows) >= 1

        # INSERT fails with POLICY_DENIED
        with pytest.raises(EngineError) as exc_ins:
            adapter.execute_unit(
                "INSERT INTO dbo.test_priv_items (id, val) VALUES (2, 'denied');",
                raise_on_error=True,
            )
        assert exc_ins.value.error_code == ErrorCode.POLICY_DENIED

        # UPDATE fails with POLICY_DENIED
        with pytest.raises(EngineError) as exc_upd:
            adapter.execute_unit(
                "UPDATE dbo.test_priv_items SET val = 'changed' WHERE id = 1;",
                raise_on_error=True,
            )
        assert exc_upd.value.error_code == ErrorCode.POLICY_DENIED

        # DELETE fails with POLICY_DENIED
        with pytest.raises(EngineError) as exc_del:
            adapter.execute_unit(
                "DELETE FROM dbo.test_priv_items WHERE id = 1;",
                raise_on_error=True,
            )
        assert exc_del.value.error_code == ErrorCode.POLICY_DENIED

        # DDL (CREATE TABLE) fails with POLICY_DENIED
        with pytest.raises(EngineError) as exc_ddl:
            adapter.execute_unit(
                "CREATE TABLE dbo.denied_table (id INT);",
                raise_on_error=True,
            )
        assert exc_ddl.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter.disconnect()


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_mssql_privilege_environment")
def test_read_write_user_permissions_and_ddl_denial() -> None:
    """User unsql_rw can mutate data but DDL operations are denied natively."""
    adapter = _create_adapter("unsql_rw", USER_PASS)
    adapter.connect()

    try:
        # INSERT succeeds
        ins = adapter.execute_unit(
            "INSERT INTO dbo.test_priv_items (id, val) VALUES (10, 'allowed_rw');",
            raise_on_error=True,
        )
        assert ins.status == "ok"
        adapter.commit()

        # UPDATE succeeds
        upd = adapter.execute_unit(
            "UPDATE dbo.test_priv_items SET val = 'updated_rw' WHERE id = 10;",
            raise_on_error=True,
        )
        assert upd.status == "ok"
        adapter.commit()

        # DELETE succeeds
        dele = adapter.execute_unit(
            "DELETE FROM dbo.test_priv_items WHERE id = 10;",
            raise_on_error=True,
        )
        assert dele.status == "ok"
        adapter.commit()

        # DDL (CREATE TABLE) fails with POLICY_DENIED
        with pytest.raises(EngineError) as exc_ddl:
            adapter.execute_unit(
                "CREATE TABLE dbo.unauthorized_tbl (id INT);",
                raise_on_error=True,
            )
        assert exc_ddl.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter.disconnect()
