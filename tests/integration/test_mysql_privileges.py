"""Integration tests for MySQL & MariaDB least-privilege enforcement (Packet 13.7).

Verifies:
- Session-level read-only mode (`SET SESSION TRANSACTION READ ONLY`) blocks mutations.
- Dedicated read-only fixture user can execute SELECT queries.
- Read-only user cannot execute INSERT, UPDATE, DELETE, or DDL (fails closed with POLICY_DENIED).
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter


def _load_env_passwords() -> dict[str, str]:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    creds = {}
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            raw_line = line.strip()
            if "=" in raw_line and not raw_line.startswith("#"):
                k, v = raw_line.split("=", 1)
                creds[k.strip()] = v.strip()
    return creds


CREDS = _load_env_passwords()
MARIADB_PASS = CREDS.get("MARIADB_TEST_PASSWORD", os.environ.get("MARIADB_TEST_PASSWORD", ""))
MYSQL_PASS = CREDS.get("MYSQL_TEST_PASSWORD", os.environ.get("MYSQL_TEST_PASSWORD", ""))


def _create_admin_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="unsql_admin",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


def _create_ro_context_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="unsql_admin",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAR",
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=True,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


def _create_root_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="root",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="root",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
def test_root_refusal_without_flag(engine_type: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as root without UNSQL_TEST_ALLOW_ROOT fails closed (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_ROOT", raising=False)
    adapter = _create_root_adapter(engine_type)
    with pytest.raises(PolicyError) as exc_info:
        adapter.connect()
    assert "root" in str(exc_info.value).lower()


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
@pytest.mark.real_engine
def test_session_read_only_enforcement(engine_type: str) -> None:
    """Connection initialized with read_only=True blocks mutations at engine level."""
    # 1. Setup table as admin
    admin = _create_admin_adapter(engine_type)
    try:
        admin.connect()
    except Exception as exc:
        pytest.skip(f"{engine_type} unreachable: {exc}")

    admin.execute_unit("DROP TABLE IF EXISTS ro_session_test;", raise_on_error=True)
    admin.execute_unit(
        "CREATE TABLE ro_session_test (id INT PRIMARY KEY, name VARCHAR(50));",
        raise_on_error=True,
    )
    admin.execute_unit("INSERT INTO ro_session_test VALUES (1, 'initial');", raise_on_error=True)
    admin.commit()
    admin.disconnect()

    # 2. Connect in read-only mode
    ro_adapter = _create_ro_context_adapter(engine_type)
    ro_adapter.connect()
    try:
        # SELECT is permitted
        res = ro_adapter.execute_query("SELECT id, name FROM ro_session_test WHERE id = 1;")
        assert res.rows[0]["name"] == "initial"

        # Mutation is rejected
        with pytest.raises(EngineError) as exc_info:
            ro_adapter.execute_unit(
                "INSERT INTO ro_session_test VALUES (2, 'blocked');",
                raise_on_error=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        ro_adapter.disconnect()


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
@pytest.mark.real_engine
def test_native_read_only_user_permissions(
    engine_type: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dedicated read-only user fixture can SELECT but cannot mutate tables."""
    admin = _create_admin_adapter(engine_type)
    try:
        admin.connect()
    except Exception as exc:
        pytest.skip(f"{engine_type} unreachable: {exc}")

    ro_user = "unsql_ro_user"
    ro_pass = "UnsqlROPass123!"  # noqa: S105

    # 1. Create table as admin
    admin.execute_unit("DROP TABLE IF EXISTS ro_native_test;", raise_on_error=True)
    admin.execute_unit(
        "CREATE TABLE ro_native_test (id INT PRIMARY KEY, note VARCHAR(50));",
        raise_on_error=True,
    )
    admin.execute_unit("INSERT INTO ro_native_test VALUES (1, 'seed');", raise_on_error=True)
    admin.commit()
    admin.disconnect()

    # 2. Provision read-only user using root fixture connection
    monkeypatch.setenv("UNSQL_TEST_ALLOW_ROOT", "1")
    root_ad = _create_root_adapter(engine_type)
    try:
        root_ad.connect()
        root_ad.execute_unit(f"DROP USER IF EXISTS '{ro_user}'@'%';", raise_on_error=True)
        root_ad.execute_unit(
            f"CREATE USER '{ro_user}'@'%' IDENTIFIED BY '{ro_pass}';",
            raise_on_error=True,
        )
        root_ad.execute_unit(
            f"GRANT SELECT ON unsql_test_db.* TO '{ro_user}'@'%';",
            raise_on_error=True,
        )
        root_ad.execute_unit("FLUSH PRIVILEGES;", raise_on_error=True)
    except Exception as exc:
        pytest.skip(f"Root lacks permission to create user on {engine_type}: {exc}")
    finally:
        root_ad.disconnect()

    # 3. Connect as read-only user
    port = 3307 if engine_type == "mariadb" else 3306
    ro_cfg = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user=ro_user,
        password=ro_pass,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name=ro_user,
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    ro_adapter = MySQLEngineAdapter(context=context, config=ro_cfg)
    ro_adapter.connect()

    try:
        # SELECT succeeds
        res = ro_adapter.execute_query("SELECT id, note FROM ro_native_test WHERE id = 1;")
        assert res.rows[0]["note"] == "seed"

        # INSERT is denied by database engine
        with pytest.raises(EngineError) as exc_info:
            ro_adapter.execute_unit(
                "INSERT INTO ro_native_test VALUES (2, 'write_fail');",
                raise_on_error=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED

        # DDL DROP is denied by database engine
        with pytest.raises(EngineError) as exc_info_drop:
            ro_adapter.execute_unit("DROP TABLE ro_native_test;", raise_on_error=True)
        assert exc_info_drop.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        ro_adapter.disconnect()

        # Teardown user
        monkeypatch.setenv("UNSQL_TEST_ALLOW_ROOT", "1")
        root_ad = _create_root_adapter(engine_type)
        with contextlib.suppress(Exception):
            root_ad.connect()
            root_ad.execute_unit(f"DROP USER IF EXISTS '{ro_user}'@'%';", raise_on_error=True)
            root_ad.disconnect()
