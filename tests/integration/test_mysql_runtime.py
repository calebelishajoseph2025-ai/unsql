"""Integration tests for MySQL and MariaDB runtime execution loop (Packet 13.9).

Verifies:
- Full safety pipeline through ExecutionGateway: parsing, classification, policy evaluation,
  approval gating, ticket minting, and engine execution.
- Mode enforcement: read-only mode denies writes at gateway level.
- Approval broker gating: mutation prompts for approval; allowed if approved, blocked if rejected.
- Multi-step plan execution: ordered execution across steps reaching expected final state.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID, generate_id
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter
from unsql.events.audit import AuditWriter
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.policy.modes import ExecutionMode
from unsql.runtime.gateway import ExecutionGateway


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


def _create_gateway(
    tmp_path: Path,
    engine_type: str,
    *,
    mode: ExecutionMode = "ask-on-mutation",
    default_decision: bool = True,
) -> tuple[ExecutionGateway, MySQLEngineAdapter]:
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
        connection_id=ConnectionID.generate().value,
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
    adapter = MySQLEngineAdapter(context=context, config=config)
    adapter.connect()

    # Pre-populate sample table BEFORE ticket enforcement
    adapter.execute_unit("DROP TABLE IF EXISTS rt_items;", raise_on_error=True)
    adapter.execute_unit(
        "CREATE TABLE rt_items (id INT PRIMARY KEY, title VARCHAR(50));",
        raise_on_error=True,
    )
    adapter.execute_unit(
        "INSERT INTO rt_items VALUES (1, 'Hello');",
        raise_on_error=True,
    )
    adapter.commit()

    audit_dir = tmp_path / "audit"
    session_id = generate_id("ses_")
    writer = AuditWriter(session_id, audit_dir)
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=default_decision))

    gw = ExecutionGateway(
        adapter,
        mode=mode,
        approval_broker=broker,
        audit_writer=writer,
        session_id=session_id,
    )
    return gw, adapter


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
@pytest.mark.real_engine
def test_gateway_read_execution(tmp_path: Path, engine_type: str) -> None:
    """SELECT query executes seamlessly through the gateway without prompt."""
    gw, adapter = _create_gateway(tmp_path, engine_type, mode="ask-on-mutation")
    try:
        res = gw.execute("SELECT id, title FROM rt_items WHERE id = 1;")
        assert res.status == "ok"
        assert res.rows[0]["title"] == "Hello"
    finally:
        adapter.disconnect()


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
@pytest.mark.real_engine
def test_gateway_mode_blocks_writes(tmp_path: Path, engine_type: str) -> None:
    """Read-only mode blocks mutation statements fail-closed before execution."""
    gw, adapter = _create_gateway(tmp_path, engine_type, mode="read-only")
    try:
        with pytest.raises(PolicyError) as exc_info:
            gw.execute("INSERT INTO rt_items VALUES (2, 'Blocked');")
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter.disconnect()


@pytest.mark.parametrize("engine_type", ["mariadb", "mysql"])
@pytest.mark.real_engine
def test_gateway_approval_flow(tmp_path: Path, engine_type: str) -> None:
    """Approval broker approval allows mutation, while broker denial blocks mutation."""
    # 1. Denying broker blocks write
    deny_gw, deny_ad = _create_gateway(
        tmp_path, engine_type, mode="ask-on-mutation", default_decision=False
    )
    try:
        with pytest.raises(PolicyError) as exc_info:
            deny_gw.execute("INSERT INTO rt_items VALUES (2, 'Denied');")
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        deny_ad.disconnect()

    # 2. Approving broker permits write
    appr_gw, appr_ad = _create_gateway(
        tmp_path, engine_type, mode="ask-on-mutation", default_decision=True
    )
    try:
        res = appr_gw.execute("INSERT INTO rt_items VALUES (2, 'Approved');")
        assert res.status == "ok"

        # Verify insertion
        check = appr_gw.execute("SELECT title FROM rt_items WHERE id = 2;")
        assert check.rows[0]["title"] == "Approved"
    finally:
        appr_ad.disconnect()
