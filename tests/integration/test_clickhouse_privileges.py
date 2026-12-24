"""Integration tests for ClickHouse resource & privilege controls (Packet 22.7).

Verifies:
- Native read-only user (unsql_ro with readonly=1) is denied DDL and DML (D-165).
- Read-only user executes SELECT queries successfully.
- Query timeout limit (max_execution_time) terminates long queries with ENGINE_TIMEOUT.
- Max result rows limit (max_result_rows) limits result sets.
- Workload tagging (log_comment JSON comment) appears in system.query_log (D-130).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.ids import ConnectionID
from unsql.engines.clickhouse import (
    ClickHouseConnectionConfig,
    ClickHouseEngineAdapter,
)
from unsql.engines.execution import ExecutionLimits


def _get_ch_password() -> str:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("CLICKHOUSE_TEST_PASSWORD="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("CLICKHOUSE_TEST_PASSWORD", "")


CH_PASSWORD = _get_ch_password()


pytestmark = pytest.mark.real_engine


@pytest.fixture(scope="module")
def ch_admin() -> ClickHouseEngineAdapter:
    """Admin adapter to set up roles and inspect logs."""
    config = ClickHouseConnectionConfig(
        host="127.0.0.1",
        port=8123,
        user="unsql_admin",
        password=CH_PASSWORD,
        database="unsql_test_db",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=False,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="clickhouse",
        server_version="24.3",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:CLICKHOUSE_TEST_PASSWORD"},
    )
    adapter = ClickHouseEngineAdapter(context=context, config=config, enforce_tickets=False)
    adapter.connect()

    # Ensure unsql_ro user exists with readonly=1
    adapter.execute_unit(
        f"CREATE USER IF NOT EXISTS unsql_ro IDENTIFIED WITH plaintext_password BY '{CH_PASSWORD}' "
        f"SETTINGS readonly = 1"
    )
    adapter.execute_unit("GRANT SELECT ON unsql_test_db.* TO unsql_ro")

    # Create a test table for read/write checks
    adapter.execute_unit("DROP TABLE IF EXISTS test_priv_items")
    adapter.execute_unit(
        "CREATE TABLE test_priv_items (id UInt32, name String) ENGINE = MergeTree ORDER BY id"
    )
    adapter.execute_unit("INSERT INTO test_priv_items VALUES (1, 'Initial Item')")

    yield adapter

    adapter.execute_unit("DROP TABLE IF EXISTS test_priv_items")
    adapter.disconnect()


@pytest.fixture
def ch_ro(ch_admin: ClickHouseEngineAdapter) -> ClickHouseEngineAdapter:
    """Read-only adapter (unsql_ro)."""
    config = ClickHouseConnectionConfig(
        host="127.0.0.1",
        port=8123,
        user="unsql_ro",
        password=CH_PASSWORD,
        database="unsql_test_db",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=False,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="clickhouse",
        server_version="24.3",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_ro",
        read_only=True,
        policy_set_id="pol_readonly",
        capabilities=caps,
        secret_references={"password": "env:CLICKHOUSE_TEST_PASSWORD"},
    )
    adapter = ClickHouseEngineAdapter(context=context, config=config, enforce_tickets=False)
    adapter.connect()
    yield adapter
    adapter.disconnect()


def test_readonly_user_select_succeeds(ch_ro: ClickHouseEngineAdapter) -> None:
    """Read-only user executes SELECT queries successfully."""
    res = ch_ro.execute_unit("SELECT id, name FROM test_priv_items ORDER BY id ASC")
    assert res.status == "ok"
    assert len(res.rows) == 1
    assert res.rows[0]["name"] == "Initial Item"


def test_readonly_user_ddl_and_dml_denied(ch_ro: ClickHouseEngineAdapter) -> None:
    """Read-only user is denied DDL and DML by database engine (D-165)."""
    # Attempt CREATE TABLE
    with pytest.raises(EngineError) as exc_ddl:
        ch_ro.execute_unit(
            "CREATE TABLE test_should_fail (id UInt32) ENGINE = Memory",
            raise_on_error=True,
        )
    assert exc_ddl.value.error_code == ErrorCode.POLICY_DENIED

    # Attempt INSERT
    with pytest.raises(EngineError) as exc_dml:
        ch_ro.execute_unit(
            "INSERT INTO test_priv_items VALUES (2, 'Forbidden Item')",
            raise_on_error=True,
        )
    assert exc_dml.value.error_code == ErrorCode.POLICY_DENIED


def test_query_timeout_limit(ch_admin: ClickHouseEngineAdapter) -> None:
    """Query timeout terminates execution with ENGINE_TIMEOUT."""
    long_query = "SELECT count() FROM numbers(1000000000) WHERE number % 2 = 0"

    with pytest.raises(EngineError) as exc_info:
        ch_admin.execute_unit(long_query, timeout_ms=50, raise_on_error=True)

    assert exc_info.value.error_code == ErrorCode.ENGINE_TIMEOUT
    assert "timeout" in str(exc_info.value).lower()


def test_max_rows_limit(ch_admin: ClickHouseEngineAdapter) -> None:
    """Max rows limit truncates row results to requested count."""
    limits = ExecutionLimits(max_rows=3)
    res = ch_admin.execute_unit("SELECT number FROM numbers(20)", limits=limits)

    assert res.status == "ok"
    assert len(res.rows) == 3
    assert res.truncated is True


def test_workload_tagging_in_query_log(ch_admin: ClickHouseEngineAdapter) -> None:
    """Every statement attaches log_comment JSON tag verified in system.query_log (D-130)."""
    ch_admin.execute_unit("SELECT 'audit_tag_probe' AS probe")

    # Flush query log to disk
    ch_admin.execute_unit("SYSTEM FLUSH LOGS")

    # Inspect system.query_log for the conn_id
    conn_id = ch_admin.context.connection_id
    res = ch_admin.execute_unit(
        f"SELECT log_comment, query FROM system.query_log "  # noqa: S608
        f"WHERE log_comment LIKE '%{conn_id}%' ORDER BY event_time DESC LIMIT 5"
    )
    assert res.status == "ok"
    assert len(res.rows) > 0

    first_comment = res.rows[0]["log_comment"]
    tag_data = json.loads(first_comment)
    assert tag_data["app"] == "unsql"
    assert tag_data["conn_id"] == conn_id
