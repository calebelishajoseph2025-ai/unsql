"""Unit tests for Oracle connection parsing, secrets, and adapter lifecycle (Packet 18.2, D-131)."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

try:
    import oracledb
except ImportError:
    oracledb = None  # type: ignore[assignment]

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.oracle import OracleEngineAdapter, parse_oracle_dsn


def get_test_oracle_dsn() -> str | None:
    """Resolve Oracle DSN from environment or tests/docker/.env without logging credentials."""
    if "UNSQL_TEST_ORACLE_DSN" in os.environ:
        return os.environ["UNSQL_TEST_ORACLE_DSN"]

    env_path = Path(__file__).resolve().parent.parent.parent / "tests" / "docker" / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text().splitlines():
            cleaned = raw_line.strip()
            if cleaned.startswith("UNSQL_TEST_ORACLE_DSN="):
                return cleaned.split("=", 1)[1].strip()
    return None


def is_oracle_reachable() -> bool:
    if oracledb is None:
        return False
    dsn = get_test_oracle_dsn()
    if not dsn:
        return False
    try:
        cfg = parse_oracle_dsn(dsn)
        conn = oracledb.connect(
            user=cfg["user"],
            password=cfg["password"],
            host=cfg["host"],
            port=cfg["port"],
            service_name=cfg["service_name"],
        )
        conn.close()
        return True
    except Exception:
        return False


def make_oracle_context(
    dsn: str = "unsql_test:pass@localhost:1521/FREEPDB1",
    *,
    read_only: bool = False,
    secret_references: dict[str, str] | None = None,
) -> ConnectionContext:
    username = str(parse_oracle_dsn(dsn, secret_references=secret_references)["user"])
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="oracle",
        server_version="23.26",
        database_name=dsn,
        schema_name=username,
        role_name=username,
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=False,
            preview_rollback_safe=False,
            write_observation=False,
        ),
        secret_references=secret_references or {},
    )


def test_parse_oracle_dsn_easy_connect() -> None:
    parsed = parse_oracle_dsn("unsql_user:secret_pass@127.0.0.1:1521/FREEPDB1")
    assert parsed["user"] == "unsql_user"
    assert parsed["password"] == "secret_pass"  # noqa: S105
    assert parsed["host"] == "127.0.0.1"
    assert parsed["port"] == 1521
    assert parsed["service_name"] == "FREEPDB1"


def test_parse_oracle_dsn_url_format() -> None:
    parsed = parse_oracle_dsn("oracle://my_user:p%40ss@remote-host:1522/XEPDB1")
    assert parsed["user"] == "my_user"
    assert parsed["password"] == "p@ss"  # noqa: S105
    assert parsed["host"] == "remote-host"
    assert parsed["port"] == 1522
    assert parsed["service_name"] == "XEPDB1"


def test_parse_oracle_dsn_slash_syntax() -> None:
    parsed = parse_oracle_dsn("test_user/test_pass@localhost:1521/FREEPDB1")
    assert parsed["user"] == "test_user"
    assert parsed["password"] == "test_pass"  # noqa: S105
    assert parsed["host"] == "localhost"
    assert parsed["port"] == 1521
    assert parsed["service_name"] == "FREEPDB1"


def test_parse_oracle_dsn_secret_reference_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORACLE_SECRET_PW", "resolved_secret_value")
    parsed = parse_oracle_dsn("app_user:env:ORACLE_SECRET_PW@localhost:1521/FREEPDB1")
    assert parsed["user"] == "app_user"
    assert parsed["password"] == "resolved_secret_value"  # noqa: S105


def test_parse_oracle_dsn_secret_reference_dict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORACLE_DICT_PW", "dict_secret_pass")
    parsed = parse_oracle_dsn(
        "app_user@localhost:1521/FREEPDB1",
        secret_references={"password": "env:ORACLE_DICT_PW"},
    )
    assert parsed["user"] == "app_user"
    assert parsed["password"] == "dict_secret_pass"  # noqa: S105


def test_parse_oracle_dsn_rejects_privileged_users() -> None:
    privileged_users = ["SYS", "sys", "SYSTEM", "system", "SYSDBA", "SYSOPER"]
    for priv_user in privileged_users:
        with pytest.raises(EngineError) as exc_info:
            parse_oracle_dsn(f"{priv_user}:password@localhost:1521/FREEPDB1")
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "Connecting as privileged user" in exc_info.value.message


def test_oracle_adapter_capabilities() -> None:
    ctx = make_oracle_context()
    adapter = OracleEngineAdapter(ctx)
    caps = adapter.capabilities
    assert caps.engine_type == "oracle"
    assert caps.transactions is True
    assert caps.savepoints is True
    assert caps.ddl_transactions is False  # DDL commits implicitly (D-132)
    assert caps.preview_rollback_safe is False  # Never preview on Oracle (D-132)
    assert caps.write_observation is False  # Executions labelled unobserved (D-132)
    assert caps.read_only_transactions is True
    assert "plsql" in caps.supported_languages


def test_oracle_missing_dependency_handled() -> None:
    ctx = make_oracle_context()
    adapter = OracleEngineAdapter(ctx)
    with patch("unsql.engines.oracle.oracledb", None):
        with pytest.raises(EngineError) as exc_info:
            adapter.connect()
        assert exc_info.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED
        assert "Optional extra 'oracle' is required" in exc_info.value.message


@pytest.mark.skipif(not is_oracle_reachable(), reason="Oracle 26ai instance unreachable")
def test_oracle_live_connection_lifecycle() -> None:
    dsn = get_test_oracle_dsn()
    assert dsn is not None
    ctx = make_oracle_context(dsn=dsn)
    adapter = OracleEngineAdapter(ctx)
    try:
        adapter.connect()
        assert adapter.is_connected()
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        assert raw_conn.thin is True  # Pure Python thin mode (D-131)

        health = adapter.health_check()
        assert health.ok is True
        assert health.latency_ms > 0
        assert health.server_version is not None
        assert "23." in health.server_version or "26." in health.server_version

    finally:
        adapter.disconnect()
        assert not adapter.is_connected()
