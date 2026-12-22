"""Unit tests for IBM Db2 static analysis, allowlist enforcement, and capabilities.

Verifies:
- Whitelist admission of standard SQL statements (SELECT, INSERT, UPDATE, DELETE, DDL).
- Rejection of procedural objects (CREATE PROCEDURE, TRIGGER, FUNCTION, CALL, BEGIN ATOMIC).
- Rejection of administrative commands (ADMIN_CMD, LOAD, RUNSTATS, REORG).
- Fail-closed refusal of unparseable or unrecognized syntax.
- Function validation against functions_db2.toml and denied_db2.toml.
- Ground truth verification of DB2_CAPABILITIES (Packet 21.5, 21.6, D-165).
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import AnalysisError, ErrorCode, PolicyError
from unsql.engines.capabilities import DB2_CAPABILITIES
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def test_allowed_select_statement() -> None:
    """SELECT query parses and analyzes as risk 'read' with full confidence."""
    sql = "SELECT id, name, price FROM items WHERE id = :id"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed, parameters={"id": 1})

    assert analyzed.risk_class == "read"
    assert analyzed.analysis_confidence == "full"
    assert analyzed.preview_rollback_safe is True
    assert "items" in analyzed.read_resources


def test_allowed_insert_bounded_write() -> None:
    """INSERT query parses and analyzes as bounded write."""
    sql = "INSERT INTO items (id, name, price) VALUES (:id, :name, :price)"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed, parameters={"id": 1, "name": "Tool", "price": 9.99})

    assert analyzed.risk_class == "bounded_write"
    assert analyzed.analysis_confidence == "full"
    assert "items" in analyzed.write_resources


def test_allowed_update_broad_write_without_where() -> None:
    """UPDATE query without WHERE clause classifies as broad_write."""
    sql = "UPDATE items SET price = :price"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed, parameters={"price": 10.00})

    assert analyzed.risk_class == "broad_write"
    assert "items" in analyzed.write_resources


def test_allowed_ddl_structural() -> None:
    """CREATE TABLE classifies as structural DDL."""
    sql = "CREATE TABLE new_items (id INT NOT NULL PRIMARY KEY, val VARCHAR(50))"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed)

    assert analyzed.risk_class == "structural"
    assert "new_items" in analyzed.write_resources


def test_allowed_ddl_destructive() -> None:
    """DROP TABLE classifies as destructive_structural DDL."""
    sql = "DROP TABLE old_items"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed)

    assert analyzed.risk_class == "destructive_structural"
    assert "old_items" in analyzed.write_resources


def test_refuse_procedural_create_procedure() -> None:
    """CREATE PROCEDURE is rejected fail-closed with PolicyError (D-165)."""
    sql = "CREATE PROCEDURE test_p() BEGIN END"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises(PolicyError) as exc_info:
        analyze_statement(parsed)
    assert "procedural" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()


def test_refuse_procedural_create_trigger() -> None:
    """CREATE TRIGGER is rejected fail-closed with PolicyError (D-165)."""
    sql = "CREATE TRIGGER tr_test AFTER INSERT ON items BEGIN ATOMIC END"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises(PolicyError) as exc_info:
        analyze_statement(parsed)
    assert "procedural" in str(exc_info.value).lower()


def test_refuse_call_procedure() -> None:
    """CALL statement is rejected fail-closed with PolicyError (D-165)."""
    sql = "CALL my_proc(1, 2)"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises(PolicyError) as exc_info:
        analyze_statement(parsed)
    assert "procedural" in str(exc_info.value).lower()


def test_refuse_admin_command() -> None:
    """CALL SYSPROC.ADMIN_CMD is rejected fail-closed with PolicyError (D-165)."""
    sql = "CALL SYSPROC.ADMIN_CMD('RUNSTATS ON TABLE items')"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises(PolicyError) as exc_info:
        analyze_statement(parsed)
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED


def test_refuse_load_command() -> None:
    """LOAD utility command is rejected fail-closed with PolicyError (D-165)."""
    sql = "LOAD FROM data.del OF DEL INSERT INTO items"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises(PolicyError) as exc_info:
        analyze_statement(parsed)
    assert "prohibited" in str(exc_info.value).lower() or "d-165" in str(exc_info.value).lower()


def test_refuse_unknown_statement() -> None:
    """Unrecognized syntax fails closed with AnalysisError (D-165)."""
    sql = "SHUTDOWN IMMEDIATE"
    parsed = parse_statement(sql, dialect="db2")
    with pytest.raises((AnalysisError, PolicyError)):
        analyze_statement(parsed)


def test_allowed_whitelisted_functions() -> None:
    """Standard Db2 functions from functions_db2.toml are permitted."""
    sql = "SELECT ABS(price), UPPER(name), CURRENT_TIMESTAMP FROM items"
    parsed = parse_statement(sql, dialect="db2")
    analyzed = analyze_statement(parsed)

    assert analyzed.risk_class == "read"
    assert not any("denied" in f.lower() for f in analyzed.validation_findings)


def test_db2_capabilities_ground_truth() -> None:
    """DB2_CAPABILITIES matches verified engine capabilities under D-165."""
    assert DB2_CAPABILITIES.ddl_transactions is True
    assert DB2_CAPABILITIES.savepoints is True
    assert DB2_CAPABILITIES.cancellation is True
    assert DB2_CAPABILITIES.preview_rollback_safe is True
    assert DB2_CAPABILITIES.write_observation is True
    assert DB2_CAPABILITIES.supported_languages == ["sql"]
    assert DB2_CAPABILITIES.parameter_styles == ["qmark"]
    assert DB2_CAPABILITIES.transactions is True
