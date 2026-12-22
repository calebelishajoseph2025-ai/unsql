"""Integration tests for Oracle PL/SQL path, AUTHID CURRENT_USER, USER_ERRORS, and dependents.

Packet 18.7, D-123, D-125, D-133.
"""

from __future__ import annotations

import contextlib

import pytest

from tests.unit.test_oracle_connection import (
    get_test_oracle_dsn,
    is_oracle_reachable,
    make_oracle_context,
)
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.oracle import OracleEngineAdapter
from unsql.policy.broker import ApprovalResponse
from unsql.runtime.programmable_definition import (
    ProgrammableDefinitionCoordinator,
    ProgrammableDefinitionRequest,
)
from unsql.sql.analyzer import analyze_statement
from unsql.sql.outline_analyzer import OutlineAnalyzer
from unsql.sql.parser import parse_statement


@pytest.fixture
def oracle_adapter() -> OracleEngineAdapter:
    if not is_oracle_reachable():
        pytest.skip("Oracle 26ai instance unreachable")
    dsn = get_test_oracle_dsn()
    assert dsn is not None
    ctx = make_oracle_context(dsn=dsn)
    adapter = OracleEngineAdapter(ctx, enforce_tickets=True)
    adapter.connect()

    # Clean up test objects if present
    cleanup = [
        "DROP PROCEDURE proc_plsql_dep",
        "DROP PROCEDURE proc_plsql_target",
        "DROP PROCEDURE proc_plsql_err",
        "DROP PROCEDURE proc_plsql_valid",
        "DROP PACKAGE pkg_plsql_calc",
        "DROP TABLE tbl_plsql_data CASCADE CONSTRAINTS",
    ]
    for stmt in cleanup:
        with contextlib.suppress(Exception):
            adapter.execute_unit(
                f"BEGIN EXECUTE IMMEDIATE '{stmt}'; EXCEPTION WHEN OTHERS THEN NULL; END;",
                _ticket_verified=True,
            )

    try:
        yield adapter
    finally:
        for stmt in cleanup:
            with contextlib.suppress(Exception):
                adapter.execute_unit(
                    f"BEGIN EXECUTE IMMEDIATE '{stmt}'; EXCEPTION WHEN OTHERS THEN NULL; END;",
                    _ticket_verified=True,
                )
        adapter.disconnect()


def test_oracle_authid_current_user_classification() -> None:
    """Procedures lacking AUTHID CURRENT_USER are classified as privileged (D-133)."""
    # Lacks AUTHID CURRENT_USER -> privileged
    sql_definer = "CREATE OR REPLACE PROCEDURE proc_test_owner AS BEGIN NULL; END;"
    p_def = parse_statement(sql_definer, dialect="oracle")
    a_def = analyze_statement(p_def, dialect="oracle")
    assert a_def.risk_class == "privileged"
    assert any("AUTHID CURRENT_USER" in f for f in a_def.validation_findings)

    # Includes AUTHID CURRENT_USER -> standard programmable definition
    sql_invoker = (
        "CREATE OR REPLACE PROCEDURE proc_test_invoker AUTHID CURRENT_USER AS BEGIN NULL; END;"
    )
    p_inv = parse_statement(sql_invoker, dialect="oracle")
    a_inv = analyze_statement(p_inv, dialect="oracle")
    assert a_inv.risk_class == "programmable_definition"


def test_oracle_anonymous_block_dbms_output(oracle_adapter: OracleEngineAdapter) -> None:
    """Anonymous block executes and captures DBMS_OUTPUT lines (D-123, D-133)."""
    block = (
        "BEGIN "
        "  DBMS_OUTPUT.PUT_LINE('Oracle test output 1'); "
        "  DBMS_OUTPUT.PUT_LINE('Oracle test output 2'); "
        "END;"
    )
    res = oracle_adapter.execute_unit(block, _ticket_verified=True)
    assert res.status == "ok"
    assert res.verification_result.details is not None
    assert "Oracle test output 1" in res.verification_result.details
    assert "Oracle test output 2" in res.verification_result.details


def test_oracle_package_definition_and_execution(oracle_adapter: OracleEngineAdapter) -> None:
    """Package specification and body create successfully and procedures can be called (D-133)."""
    # 1. Create table
    oracle_adapter.execute_unit(
        "CREATE TABLE tbl_plsql_data (val NUMBER)",
        _ticket_verified=True,
    )

    # 2. Package specification (step containing spec & body per D-133)
    spec_sql = (
        "CREATE OR REPLACE PACKAGE pkg_plsql_calc AUTHID CURRENT_USER AS "
        "  PROCEDURE record_val(p_num NUMBER); "
        "  FUNCTION get_count RETURN NUMBER; "
        "END pkg_plsql_calc;"
    )
    res_spec = oracle_adapter.execute_unit(spec_sql, _ticket_verified=True)
    assert res_spec.status == "ok"

    # 3. Package body
    body_sql = (
        "CREATE OR REPLACE PACKAGE BODY pkg_plsql_calc AS "
        "  PROCEDURE record_val(p_num NUMBER) IS "
        "  BEGIN "
        "    INSERT INTO tbl_plsql_data VALUES (p_num); "
        "    DBMS_OUTPUT.PUT_LINE('Inserted ' || p_num); "
        "  END record_val; "
        "  FUNCTION get_count RETURN NUMBER IS "
        "    v_cnt NUMBER; "
        "  BEGIN "
        "    SELECT COUNT(*) INTO v_cnt FROM tbl_plsql_data; "
        "    RETURN v_cnt; "
        "  END get_count; "
        "END pkg_plsql_calc;"
    )
    res_body = oracle_adapter.execute_unit(body_sql, _ticket_verified=True)
    assert res_body.status == "ok"

    # 4. Call package procedure
    call_sql = "BEGIN pkg_plsql_calc.record_val(42); END;"
    res_call = oracle_adapter.execute_unit(call_sql, _ticket_verified=True)
    assert res_call.status == "ok"
    assert "Inserted 42" in (res_call.verification_result.details or "")

    # 5. Query table
    res_q = oracle_adapter.execute_unit(
        "SELECT val FROM tbl_plsql_data",
        _ticket_verified=True,
    )
    val_key = "VAL" if "VAL" in res_q.rows[0] else "val"
    assert res_q.rows[0][val_key] == 42


def test_oracle_compile_error_fails_verification(oracle_adapter: OracleEngineAdapter) -> None:
    """Procedural unit with compile errors fails verification with USER_ERRORS (D-133)."""
    coordinator = ProgrammableDefinitionCoordinator(oracle_adapter)

    # Intentional PL/SQL syntax/semantic error: referencing non-existent table/column
    invalid_proc_sql = (
        "CREATE OR REPLACE PROCEDURE proc_plsql_err AUTHID CURRENT_USER AS "
        "BEGIN "
        "  SELECT non_existent_column_xyz FROM non_existent_table_abc; "
        "END proc_plsql_err;"
    )

    req = ProgrammableDefinitionRequest(
        raw_sql=invalid_proc_sql,
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        actor=Actor(kind="operator", id="test_operator"),
        approval_response=ApprovalResponse(
            approval_id="app_01ARZ3NDEKTSV4RRFFQ69G5FA1",
            approved=True,
            reason="Approved invalid proc",
        ),
    )

    with pytest.raises(PolicyError) as exc_info:
        coordinator.execute(req)
    assert exc_info.value.error_code == ErrorCode.VALIDATION_SCHEMA_INVALID
    assert "Oracle compile verification failed" in exc_info.value.message
    assert "PLS-" in exc_info.value.message or "user_errors" in str(exc_info.value.details)


def test_oracle_dependents_preview(oracle_adapter: OracleEngineAdapter) -> None:
    """ALL_DEPENDENCIES preview identifies dependent objects before replacement (D-133)."""
    # 1. Create target procedure
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PROCEDURE proc_plsql_target AUTHID CURRENT_USER AS "
        "BEGIN NULL; END proc_plsql_target;",
        _ticket_verified=True,
    )

    # 2. Create dependent procedure that calls target
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PROCEDURE proc_plsql_dep AUTHID CURRENT_USER AS "
        "BEGIN proc_plsql_target; END proc_plsql_dep;",
        _ticket_verified=True,
    )

    coordinator = ProgrammableDefinitionCoordinator(oracle_adapter)
    dependents = coordinator.get_oracle_dependents("proc_plsql_target")

    dep_names = [d["name"].upper() for d in dependents]
    assert "PROC_PLSQL_DEP" in dep_names


def test_oracle_existing_stored_unit_outline_analysis() -> None:
    """Stored PL/SQL unit source is analyzed via OutlineAnalyzer from ALL_SOURCE (D-133)."""
    proc_source = (
        "PROCEDURE proc_plsql_valid(p_in IN NUMBER) AUTHID CURRENT_USER AS\n"
        "BEGIN\n"
        "  DBMS_OUTPUT.PUT_LINE('val: ' || p_in);\n"
        "END proc_plsql_valid;"
    )
    outline = OutlineAnalyzer().analyze(f"CREATE OR REPLACE {proc_source}", dialect="oracle")
    assert outline.kind == "procedure"
    assert outline.name == "proc_plsql_valid"
    assert outline.security_definer is False
    assert outline.denied_construct_hits == []
