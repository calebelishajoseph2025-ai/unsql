"""Integration tests for OracleEngineAdapter contract conformance (Packet 18.3, D-131, D-132)."""

from __future__ import annotations

import contextlib

import pytest

from tests.unit.test_oracle_connection import (
    get_test_oracle_dsn,
    is_oracle_reachable,
    make_oracle_context,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.capabilities import ORACLE_CAPABILITIES
from unsql.engines.oracle import OracleEngineAdapter


@pytest.fixture
def oracle_adapter() -> OracleEngineAdapter:
    if not is_oracle_reachable():
        pytest.skip("Oracle 26ai instance unreachable")
    dsn = get_test_oracle_dsn()
    assert dsn is not None
    ctx = make_oracle_context(dsn=dsn)
    adapter = OracleEngineAdapter(ctx, enforce_tickets=True)
    adapter.connect()

    # Clean up test table if present
    adapter.execute_unit(
        "BEGIN "
        "  EXECUTE IMMEDIATE 'DROP TABLE ce_oracle_users CASCADE CONSTRAINTS'; "
        "EXCEPTION "
        "  WHEN OTHERS THEN "
        "    IF SQLCODE != -942 THEN RAISE; END IF; "
        "END;",
        _ticket_verified=True,
    )

    try:
        yield adapter
    finally:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(adapter, "enforce_tickets", False)
            with contextlib.suppress(Exception):
                adapter.execute_unit(
                    "BEGIN "
                    "  EXECUTE IMMEDIATE 'DROP TABLE ce_oracle_users CASCADE CONSTRAINTS'; "
                    "EXCEPTION "
                    "  WHEN OTHERS THEN NULL; "
                    "END;",
                    _ticket_verified=True,
                )
        adapter.disconnect()


def test_oracle_adapter_lifecycle(oracle_adapter: OracleEngineAdapter) -> None:
    """Oracle adapter satisfies connection, ping health check, and disconnection contracts."""
    assert oracle_adapter.is_connected() is True
    health = oracle_adapter.health_check()
    assert health.ok is True
    assert health.latency_ms >= 0.0
    assert health.server_version is not None


def test_oracle_ticket_verification_gateway(oracle_adapter: OracleEngineAdapter) -> None:
    """ExecutionTicket validation is strictly enforced on Oracle adapter (INV-02)."""
    sql = "SELECT 1 AS val FROM dual"
    stmt_fp = "stmt_fp_oracle_dummy"
    param_dg = "param_dg_oracle_dummy"

    # 1. Missing ticket fails
    with pytest.raises(EngineError) as exc_missing:
        oracle_adapter.execute(
            sql,
            ticket=None,  # type: ignore[arg-type]
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_missing.value.error_code == ErrorCode.POLICY_DENIED

    # 2. Forged ticket with mismatched connection fails
    forged_ticket = mint_execution_ticket(
        statement_fingerprint="forged_stmt",
        parameter_digest="forged_param",
        connection_id="con_wrong_oracle",
    )
    with pytest.raises(EngineError) as exc_forged:
        oracle_adapter.execute(
            sql,
            ticket=forged_ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )
    assert exc_forged.value.error_code == ErrorCode.POLICY_DENIED

    # 3. Minted ticket matching connection succeeds
    valid_ticket = mint_execution_ticket(
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
        connection_id=oracle_adapter.context.connection_id,
    )
    res = oracle_adapter.execute(
        sql,
        ticket=valid_ticket,
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
    )
    assert res.status == "ok"
    assert len(res.rows) == 1
    # Oracle column aliases may fold to uppercase: VAL
    val_key = "VAL" if "VAL" in res.rows[0] else "val"
    assert res.rows[0][val_key] == 1


def test_oracle_crud_and_transaction_commit(oracle_adapter: OracleEngineAdapter) -> None:
    """Transactions commit persistent mutations to Oracle (D-91, D-132)."""
    # Create table (DDL commits implicitly)
    oracle_adapter.execute_unit(
        "CREATE TABLE ce_oracle_users (id INT PRIMARY KEY, name VARCHAR2(100))",
        _ticket_verified=True,
    )

    # Insert inside transaction
    oracle_adapter.begin()
    oracle_adapter.execute_unit(
        "INSERT INTO ce_oracle_users VALUES (1, 'Alice')",
        _ticket_verified=True,
    )
    oracle_adapter.execute_unit(
        "INSERT INTO ce_oracle_users VALUES (2, 'Bob')",
        _ticket_verified=True,
    )
    oracle_adapter.commit()

    # Query back committed rows
    res = oracle_adapter.execute_unit(
        "SELECT id, name FROM ce_oracle_users ORDER BY id",
        _ticket_verified=True,
    )
    assert len(res.rows) == 2
    name_key = "NAME" if "NAME" in res.rows[0] else "name"
    assert [r[name_key] for r in res.rows] == ["Alice", "Bob"]


def test_oracle_transaction_rollback(oracle_adapter: OracleEngineAdapter) -> None:
    """Transactions roll back cleanly without partial persistence on Oracle."""
    oracle_adapter.execute_unit(
        "CREATE TABLE ce_oracle_users (id INT PRIMARY KEY, name VARCHAR2(100))",
        _ticket_verified=True,
    )

    # Begin and insert
    oracle_adapter.begin()
    oracle_adapter.execute_unit(
        "INSERT INTO ce_oracle_users VALUES (3, 'Charlie')",
        _ticket_verified=True,
    )
    oracle_adapter.rollback()

    # Verify row was rolled back
    res = oracle_adapter.execute_unit(
        "SELECT id, name FROM ce_oracle_users WHERE id = 3",
        _ticket_verified=True,
    )
    assert len(res.rows) == 0


def test_oracle_savepoint_isolation(oracle_adapter: OracleEngineAdapter) -> None:
    """Savepoint rollback restores previous transaction state on Oracle."""
    oracle_adapter.execute_unit(
        "CREATE TABLE ce_oracle_users (id INT PRIMARY KEY, name VARCHAR2(100))",
        _ticket_verified=True,
    )

    oracle_adapter.begin()
    oracle_adapter.execute_unit(
        "INSERT INTO ce_oracle_users VALUES (10, 'Saved')",
        _ticket_verified=True,
    )

    oracle_adapter.create_savepoint("sp_ce")
    oracle_adapter.execute_unit(
        "INSERT INTO ce_oracle_users VALUES (20, 'Unsaved')",
        _ticket_verified=True,
    )
    oracle_adapter.rollback_savepoint("sp_ce")
    oracle_adapter.commit()

    res = oracle_adapter.execute_unit(
        "SELECT id, name FROM ce_oracle_users ORDER BY id",
        _ticket_verified=True,
    )
    name_key = "NAME" if "NAME" in res.rows[0] else "name"
    names = [r[name_key] for r in res.rows]
    assert "Saved" in names
    assert "Unsaved" not in names


def test_oracle_explain_plan(oracle_adapter: OracleEngineAdapter) -> None:
    """EXPLAIN PLAN FOR execution returns plan table lines (D-132)."""
    oracle_adapter.execute_unit(
        "CREATE TABLE ce_oracle_users (id INT PRIMARY KEY, name VARCHAR2(100))",
        _ticket_verified=True,
    )
    plan_text = oracle_adapter.explain("SELECT * FROM ce_oracle_users WHERE id = 1")
    assert isinstance(plan_text, str)
    assert len(plan_text) > 0
    assert "Plan hash value" in plan_text or "CE_ORACLE_USERS" in plan_text.upper()


def test_oracle_read_only_transaction_enforcement(oracle_adapter: OracleEngineAdapter) -> None:
    """SET TRANSACTION READ ONLY blocks DML with ORA-01456 / POLICY_DENIED (D-132)."""
    oracle_adapter.execute_unit(
        "CREATE TABLE ce_oracle_users (id INT PRIMARY KEY, name VARCHAR2(100))",
        _ticket_verified=True,
    )

    oracle_adapter.begin(read_only=True)
    try:
        res = oracle_adapter.execute_unit(
            "INSERT INTO ce_oracle_users VALUES (99, 'Blocked')",
            _ticket_verified=True,
        )
        assert res.status == "error"
        assert res.error_code == ErrorCode.POLICY_DENIED.value
        assert "ORA-01456" in (res.error_message or "")
    finally:
        oracle_adapter.rollback()


def test_oracle_capabilities_truth(oracle_adapter: OracleEngineAdapter) -> None:
    """Oracle capabilities declare honest operational realities (D-132, INV-08, INV-09)."""
    caps = oracle_adapter.capabilities
    assert caps == ORACLE_CAPABILITIES
    assert caps.ddl_transactions is False  # Oracle DDL commits implicitly
    assert caps.preview_rollback_safe is False  # Never preview on Oracle
    assert caps.write_observation is False  # Executions labelled unobserved
    assert caps.server_side_cursors is True
    assert caps.supported_languages == ["sql", "plsql"]
    assert caps.parameter_styles == ["named"]
