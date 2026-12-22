"""Unit tests for dialect-aware parser integration and parameter extraction.

Enforces D-20, D-76, and INV-04.
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import AnalysisError, ErrorCode, ValidationError
from unsql.sql.parser import (
    parse_statement,
    split_statements,
    validate_statement_parameters,
)


@pytest.mark.invariant("INV-04", "positive")
def test_parse_valid_single_statement_with_named_parameters() -> None:
    """Parse single statement, extract named parameters, and produce canonical fingerprint."""
    sql = "SELECT id, name FROM users WHERE id = :user_id AND email = :email"
    parsed = parse_statement(sql, dialect="sqlite")

    assert parsed.dialect == "sqlite"
    assert parsed.named_parameters == ["email", "user_id"]
    assert len(parsed.statement_fingerprint) == 64
    assert "users" in parsed.canonical_sql


def test_reject_positional_qmark_parameters() -> None:
    """Positional '?' placeholders are strictly forbidden in proposals per D-76."""
    sql = "SELECT * FROM users WHERE id = ?"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Positional placeholders ('?') are forbidden" in exc_info.value.message


def test_reject_positional_dollar_parameters() -> None:
    """Positional '$1' numeric placeholders are strictly forbidden per D-76."""
    sql = "SELECT * FROM users WHERE id = $1"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="postgres")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Positional parameter" in exc_info.value.message


@pytest.mark.invariant("INV-04", "negative")
def test_reject_multi_statement_in_single_statement_parser() -> None:
    """Providing multiple statements when expecting a single statement fails closed (INV-04)."""
    sql = "CREATE TABLE a (id INT); DROP TABLE b;"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT
    assert "Expected single statement" in exc_info.value.message


def test_reject_empty_and_comments_only_statements() -> None:
    """Empty or comments-only strings fail closed with VALIDATION_EMPTY_STATEMENT."""
    with pytest.raises(ValidationError) as exc1:
        parse_statement("   ", dialect="sqlite")
    assert exc1.value.error_code == ErrorCode.VALIDATION_EMPTY_STATEMENT

    with pytest.raises(ValidationError) as exc2:
        parse_statement("-- only a comment\n/* block comment */", dialect="sqlite")
    assert exc2.value.error_code == ErrorCode.VALIDATION_EMPTY_STATEMENT


@pytest.mark.invariant("INV-04", "negative")
def test_reject_unparseable_syntax_fails_closed() -> None:
    """Unparseable SQL fails closed with ANALYSIS_UNPARSEABLE (INV-04)."""
    sql = "SELECT FROM WHERE GROUP HAVING ; ;"
    with pytest.raises(AnalysisError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.ANALYSIS_UNPARSEABLE


def test_reject_unsupported_dialect() -> None:
    """Unsupported SQL dialect names are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        parse_statement("SELECT 1;", dialect="unsupported_engine")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_DIALECT_UNSUPPORTED


def test_split_statements_multi_statement_script() -> None:
    """Multi-statement scripts are split into individual ParsedStatement objects."""
    script = (
        "CREATE TABLE items (id INT, title TEXT);\n"
        "INSERT INTO items VALUES (1, :title);\n"
        "SELECT * FROM items;"
    )
    statements = split_statements(script, dialect="sqlite")
    assert len(statements) == 3
    assert statements[0].named_parameters == []
    assert statements[1].named_parameters == ["title"]
    assert statements[2].named_parameters == []


def test_validate_statement_parameters_matching_and_mismatches() -> None:
    """Parameter validation enforces exact matching without missing or extra keys."""
    sql = "UPDATE accounts SET balance = :amount WHERE id = :acc_id"
    stmt = parse_statement(sql, dialect="sqlite")

    # Happy path: exact match
    validate_statement_parameters(stmt, {"amount": 100.5, "acc_id": 42})

    # Missing parameter
    with pytest.raises(ValidationError) as exc_missing:
        validate_statement_parameters(stmt, {"amount": 100.5})
    assert exc_missing.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Missing required parameter" in exc_missing.value.message

    # Extra unused parameter
    with pytest.raises(ValidationError) as exc_extra:
        validate_statement_parameters(stmt, {"amount": 100.5, "acc_id": 42, "extra": "spam"})
    assert exc_extra.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Unused parameter" in exc_extra.value.message


def test_parse_mariadb_next_value_for() -> None:
    """MariaDB sequences support NEXT VALUE FOR <seq> in expressions."""
    sql = "INSERT INTO orders (order_id, cust_id) VALUES (NEXT VALUE FOR invoice_seq, 1)"
    parsed = parse_statement(sql, dialect="mariadb")
    assert parsed.dialect == "mysql"
    assert "invoice_seq" in parsed.raw_sql


def test_parse_mariadb_system_versioning() -> None:
    """MariaDB supports ALTER TABLE ... ADD SYSTEM VERSIONING as a native command."""
    sql = "ALTER TABLE employees ADD SYSTEM VERSIONING;"
    parsed = parse_statement(sql, dialect="mariadb")
    assert parsed.dialect == "mysql"
    assert "ADD SYSTEM VERSIONING" in parsed.raw_sql


def test_mysql_session_variables_not_treated_as_named_parameters() -> None:
    """MySQL @var session variables are not named bind parameters (D-76)."""
    sql = "SELECT @rank := @rank + 1 AS rank_val, :limit_val AS lim FROM t"
    parsed = parse_statement(sql, dialect="mysql")
    assert parsed.named_parameters == ["limit_val"]
