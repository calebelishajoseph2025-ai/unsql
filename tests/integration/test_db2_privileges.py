"""Integration tests for IBM Db2 session tagging, least privilege, and role enforcement.

Verifies against live IBM Db2 Community Edition container on 127.0.0.1:50000:
- Session context tagging via WLM_SET_CLIENT_INFO (APPLNAME, WRKSTNNAME, ACCTNG).
- Database-native denial of mutations on read-only user unsql_ro (ErrorCode.POLICY_DENIED).
- Read-write authorized operations for unsql_rw.
- Refusal of privileged role db2inst1 without explicit test authorization (Packet 21.7, D-165).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines.db2 import Db2ConnectionConfig, Db2EngineAdapter

DB2_HOST = "127.0.0.1"
DB2_PORT = 50000
DB2_PASS = os.environ.get("DB2_TEST_PASSWORD", "")
USER_PASS = "Unsql_Test_123!"  # noqa: S105


def _ensure_container_users() -> None:
    """Ensure Linux PAM accounts unsql_ro and unsql_rw exist in the Db2 container."""
    docker_bin = shutil.which("docker") or "docker"
    cmd = (
        "id unsql_ro || (useradd -m -s /bin/bash unsql_ro && "
        "echo 'unsql_ro:Unsql_Test_123!' | chpasswd); "
        "id unsql_rw || (useradd -m -s /bin/bash unsql_rw && "
        "echo 'unsql_rw:Unsql_Test_123!' | chpasswd)"
    )
    subprocess.run(  # noqa: S603
        [docker_bin, "exec", "unsql-test-db2", "bash", "-c", cmd],
        capture_output=True,
        check=False,
    )


def _create_adapter(
    user: str,
    password: str,
    conn_id: str | None = None,
    *,
    read_only: bool = False,
) -> Db2EngineAdapter:
    effective_id = conn_id or ConnectionID.generate().value
    config = Db2ConnectionConfig(
        host=DB2_HOST,
        port=DB2_PORT,
        user=user,
        password=password,
        database="unsqldb",
        schema_name="DB2INST1",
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
        engine="db2",
        server_version="11.5",
        database_name="unsqldb",
        schema_name="DB2INST1",
        role_name=user,
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:USER_PASS"},
    )
    return Db2EngineAdapter(context=context, config=config)


@pytest.fixture
def setup_db2_privilege_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure test users and test table exist before running privilege tests."""
    _ensure_container_users()

    monkeypatch.setenv("UNSQL_TEST_ALLOW_DB2INST1", "1")
    admin = _create_adapter("db2inst1", DB2_PASS)
    try:
        admin.connect()
    except Exception as exc:
        pytest.skip(f"Live Db2 container not reachable: {exc}")

    # Recreate test table and grant privileges
    with contextlib.suppress(Exception):
        admin.execute_unit("DROP TABLE db2inst1.test_priv_items")

    admin.execute_unit("GRANT CONNECT ON DATABASE TO USER unsql_ro")
    admin.execute_unit("GRANT CONNECT ON DATABASE TO USER unsql_rw")

    admin.execute_unit(
        """
        CREATE TABLE db2inst1.test_priv_items (
            id INT NOT NULL PRIMARY KEY,
            val VARCHAR(50) NOT NULL
        )
        """
    )
    admin.execute_unit("INSERT INTO db2inst1.test_priv_items VALUES (1, 'initial')")
    admin.execute_unit("GRANT SELECT ON TABLE db2inst1.test_priv_items TO USER unsql_ro")
    admin.execute_unit(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE db2inst1.test_priv_items TO USER unsql_rw"
    )
    admin.commit()
    admin.disconnect()

    yield

    with contextlib.suppress(Exception):
        admin = _create_adapter("db2inst1", DB2_PASS)
        admin.connect()
        admin.execute_unit("DROP TABLE db2inst1.test_priv_items")
        admin.disconnect()


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_db2_privilege_environment")
def test_session_tagging_via_wlm_client_info() -> None:
    """Db2 connection tags session using SYSPROC.WLM_SET_CLIENT_INFO."""
    conn_id = str(ConnectionID.generate())
    adapter = _create_adapter("db2inst1", DB2_PASS, conn_id=conn_id)
    adapter.connect()
    try:
        cur = adapter.conn.cursor()
        cur.execute(
            "SELECT CURRENT CLIENT_APPLNAME, CURRENT CLIENT_WRKSTNNAME, CURRENT CLIENT_ACCTNG "
            "FROM SYSIBM.SYSDUMMY1"
        )
        row = cur.fetchone()
        assert row is not None
        assert row[0] == "unsql"
        assert row[2] == conn_id
    finally:
        adapter.disconnect()


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_db2_privilege_environment")
def test_ro_user_native_denial_on_mutation() -> None:
    """unsql_ro user can select but mutation fails natively with POLICY_DENIED."""
    ro_adapter = _create_adapter("unsql_ro", USER_PASS, read_only=True)
    ro_adapter.connect()
    try:
        # SELECT is permitted
        res_sel = ro_adapter.execute_unit("SELECT id, val FROM db2inst1.test_priv_items")
        assert res_sel.status == "ok"
        assert len(res_sel.rows) >= 1

        # INSERT is denied by Db2 authorization
        with pytest.raises(EngineError) as exc_info:
            ro_adapter.execute_unit(
                "INSERT INTO db2inst1.test_priv_items VALUES (99, 'unauthorized')",
                raise_on_error=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        ro_adapter.disconnect()


@pytest.mark.real_engine
@pytest.mark.usefixtures("setup_db2_privilege_environment")
def test_rw_user_permitted_crud_operations() -> None:
    """unsql_rw user has granted privileges to perform insert, update, and delete."""
    rw_adapter = _create_adapter("unsql_rw", USER_PASS, read_only=False)
    rw_adapter.connect()
    try:
        # INSERT
        res_ins = rw_adapter.execute_unit(
            "INSERT INTO db2inst1.test_priv_items VALUES (10, 'rw_test')"
        )
        assert res_ins.status == "ok"
        assert res_ins.rows_affected == 1

        # UPDATE
        res_upd = rw_adapter.execute_unit(
            "UPDATE db2inst1.test_priv_items SET val = 'rw_updated' WHERE id = 10"
        )
        assert res_upd.status == "ok"
        assert res_upd.rows_affected == 1

        # DELETE
        res_del = rw_adapter.execute_unit("DELETE FROM db2inst1.test_priv_items WHERE id = 10")
        assert res_del.status == "ok"
        assert res_del.rows_affected == 1
    finally:
        rw_adapter.disconnect()


def test_refuse_privileged_db2inst1_role_without_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as db2inst1 without UNSQL_TEST_ALLOW_DB2INST1=1 is refused (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_DB2INST1", raising=False)
    adapter = _create_adapter("db2inst1", DB2_PASS)
    with pytest.raises(PolicyError) as exc_info:
        adapter.connect()
    assert "db2inst1" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()
