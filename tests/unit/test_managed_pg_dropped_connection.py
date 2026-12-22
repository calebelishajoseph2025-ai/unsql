"""Unit tests for Managed PostgreSQL session state and dropped connections (Packet 23.3, D-165)."""

from __future__ import annotations

from unittest.mock import MagicMock, call

import pytest
from psycopg import errors

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.ids import ConnectionID
from unsql.engines.capabilities import MANAGED_POSTGRES_CAPABILITIES
from unsql.engines.postgres import ManagedPostgresEngineAdapter


def create_test_context(*, read_only: bool = False) -> ConnectionContext:
    dsn = "postgresql://unsql_test:Secret123!@127.0.0.1:5432/unsql_test_db?sslmode=require"
    return ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="PostgreSQL (Managed Test)",
        database_name=dsn,
        schema_name="public",
        role_name="unsql_test",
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


def test_managed_adapter_initializes_with_managed_capabilities() -> None:
    """ManagedPostgresEngineAdapter defaults to MANAGED_POSTGRES_CAPABILITIES."""
    ctx = create_test_context()
    adapter = ManagedPostgresEngineAdapter(ctx)
    assert adapter.capabilities == MANAGED_POSTGRES_CAPABILITIES
    assert adapter.capabilities.is_managed_service is True
    assert adapter.capabilities.session_state_persistent is False


def test_begin_applies_per_transaction_settings_on_managed_flavour() -> None:
    """When session state is non-persistent, begin() executes SET LOCAL settings (D-130, D-165)."""
    ctx = create_test_context()
    adapter = ManagedPostgresEngineAdapter(ctx)

    mock_conn = MagicMock()
    adapter._conn = mock_conn

    adapter.begin()
    assert adapter.in_transaction is True

    # Check execute calls on connection and cursor
    mock_conn.execute.assert_called_with("BEGIN;")
    cur_mock = mock_conn.cursor.return_value.__enter__.return_value
    cur_mock.execute.assert_has_calls(
        [
            call("SET LOCAL application_name = 'unsql';"),
            call("SET LOCAL search_path = public;"),
            call("SET LOCAL statement_timeout = 30000;"),
            call("SET LOCAL lock_timeout = 5000;"),
        ],
        any_order=False,
    )


def test_dropped_connection_during_write_marks_outcome_unknown_no_retry() -> None:
    """A connection dropped during write reports outcome_unknown without retry (D-165)."""
    ctx = create_test_context()
    adapter = ManagedPostgresEngineAdapter(ctx)

    mock_conn = MagicMock()
    mock_conn.closed = False
    mock_cur = MagicMock()
    mock_cur.execute.side_effect = errors.OperationalError(
        "server closed the connection unexpectedly"
    )
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    adapter._conn = mock_conn

    res = adapter.execute_unit("INSERT INTO customers (id, name) VALUES (1, 'Alice');")

    assert res.status == "error"
    assert res.transaction_outcome == "outcome_unknown"
    assert res.cancellation_state == "outcome_unknown"
    assert res.error_code == ErrorCode.ENGINE_CONNECT_FAILED.value
    assert "outcome unknown" in res.verification_result.details
    assert "never retried" in res.verification_result.details

    # Proves connection was disconnected
    assert adapter.is_connected() is False
    # Proves single attempt was executed (no retry)
    assert mock_cur.execute.call_count == 1


def test_dropped_connection_during_write_raise_on_error() -> None:
    """When raise_on_error is True, dropped connection during write raises EngineError."""
    ctx = create_test_context()
    adapter = ManagedPostgresEngineAdapter(ctx)

    mock_conn = MagicMock()
    mock_conn.closed = False
    mock_cur = MagicMock()
    mock_cur.execute.side_effect = errors.AdminShutdown(
        "terminating connection due to administrator command"
    )
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    adapter._conn = mock_conn

    with pytest.raises(EngineError) as exc_info:
        adapter.execute_unit(
            "UPDATE accounts SET balance = balance - 100 WHERE id = 42;",
            raise_on_error=True,
        )
    assert exc_info.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED
    assert exc_info.value.details.get("outcome") == "unknown"
    assert exc_info.value.details.get("retryable") is False


def test_dropped_connection_during_read_does_not_claim_outcome_unknown() -> None:
    """A connection dropped during a pure SELECT does not report outcome_unknown."""
    ctx = create_test_context()
    adapter = ManagedPostgresEngineAdapter(ctx)

    mock_conn = MagicMock()
    mock_conn.closed = False
    mock_cur = MagicMock()
    mock_cur.execute.side_effect = errors.OperationalError("connection lost")
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    adapter._conn = mock_conn

    res = adapter.execute_unit("SELECT count(*) FROM customers;", read_only=True)
    assert res.status == "error"
    assert res.transaction_outcome != "outcome_unknown"
