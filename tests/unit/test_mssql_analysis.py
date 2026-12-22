"""Unit tests for Microsoft SQL Server T-SQL analysis and DDL safety (Packet 20.5, 20.6).

Verifies:
- Function allowlist matching against functions_tsql.toml (D-79).
- Explicit denial of dangerous functions (xp_cmdshell, OPENROWSET, etc.) (D-120).
- Explicit denial of dangerous commands (BULK INSERT, sp_configure, RECONFIGURE, USE, EXEC).
- Rejection of client batch separator GO.
- Rejection of linked-server four-part object names.
- Bracket identifier handling ([schema].[table].[col]).
- Capability truth: transactional_ddl = True, preview_rollback_safe = True (D-165).
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import AnalysisError, ValidationError
from unsql.engines.capabilities import MSSQL_CAPABILITIES
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_allowed_tsql_functions_pass(dialect: str) -> None:
    """Standard allowed scalar, aggregate, and window functions analyze safely as read risk."""
    queries = [
        "SELECT CONCAT(first_name, ' ', last_name) AS full_name FROM users;",
        "SELECT GETDATE(), GETUTCDATE(), DATEADD(day, 7, GETDATE());",
        "SELECT ISNULL(middle_name, ''), COALESCE(email, phone) FROM accounts;",
        "SELECT dept_id, STRING_AGG(name, ', ') FROM employees GROUP BY dept_id;",
        "SELECT id, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC) FROM employees;",
        "SELECT [id], [name], QUOTENAME([name]) FROM [dbo].[users];",
    ]
    for sql in queries:
        parsed = parse_statement(sql, dialect="tsql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == "read"
        assert analyzed.analysis_confidence == "full"
        assert analyzed.preview_rollback_safe is True


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_denied_tsql_functions_fail_closed(dialect: str) -> None:
    """Denied functions (xp_cmdshell, OPENROWSET, OPENQUERY) fail closed to unknown risk class."""
    denied_queries = [
        "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=remotesrv;', 'SELECT 1');",
        "SELECT * FROM OPENQUERY(RemoteServer, 'SELECT * FROM tbl');",
    ]
    for sql in denied_queries:
        parsed = parse_statement(sql, dialect="tsql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == "unknown"
        assert analyzed.preview_rollback_safe is False
        assert any("denied" in f.lower() for f in analyzed.validation_findings)


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_denied_tsql_commands_fail_closed(dialect: str) -> None:
    """Dangerous administrative and system commands fail closed to unknown risk class."""
    dangerous = [
        "EXEC xp_cmdshell 'dir';",
        "BULK INSERT sales_data FROM 'C:\\data\\sales.csv';",
        "EXEC sp_configure 'show advanced options', 1;",
        "RECONFIGURE;",
        "EXEC('SELECT * FROM users');",
        "EXECUTE sp_executesql N'SELECT * FROM users';",
        "USE master;",
        "SHUTDOWN;",
        "CHECKPOINT;",
    ]
    for sql in dangerous:
        try:
            parsed = parse_statement(sql, dialect="tsql")
            analyzed = analyze_statement(parsed, dialect=dialect)
            assert analyzed.risk_class == "unknown"
            assert analyzed.preview_rollback_safe is False
        except AnalysisError:
            # Parse refusal also fails closed safely
            pass


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_client_batch_separator_go_rejected(dialect: str) -> None:
    """Batch separator GO is rejected by parser or analyzer and fails closed."""
    # 1. Multi-statement batch separated by GO is rejected by parser
    with pytest.raises((ValidationError, AnalysisError)):
        parse_statement("SELECT 1;\nGO\nSELECT 2;", dialect="tsql")

    # 2. Single statement trailing GO is caught and classified unknown by analyzer
    parsed = parse_statement("SELECT 1\nGO", dialect="tsql")
    analyzed = analyze_statement(parsed, dialect=dialect)
    assert analyzed.risk_class == "unknown"
    assert any("go" in f.lower() for f in analyzed.validation_findings)


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_linked_server_four_part_names_rejected(dialect: str) -> None:
    """Four-part linked server names fail closed to unknown risk."""
    queries = [
        "SELECT * FROM [LinkedServer].[SalesDB].[dbo].[Customers];",
        "SELECT * FROM RemoteSrv.HR.dbo.Employees;",
    ]
    for sql in queries:
        try:
            parsed = parse_statement(sql, dialect="tsql")
            analyzed = analyze_statement(parsed, dialect=dialect)
            assert analyzed.risk_class == "unknown"
            assert analyzed.preview_rollback_safe is False
            assert any("linked-server" in f.lower() for f in analyzed.validation_findings)
        except (AnalysisError, ValidationError):
            pass


@pytest.mark.parametrize("dialect", ["mssql", "tsql"])
def test_ddl_classified_correctly(dialect: str) -> None:
    """T-SQL DDL statements are correctly classified as structural or destructive."""
    ddl_statements = [
        ("CREATE TABLE [dbo].[audit_log] (id INT PRIMARY KEY);", "structural"),
        ("ALTER TABLE [dbo].[users] ADD phone NVARCHAR(20);", "structural"),
        ("DROP TABLE [dbo].[temp_data];", "destructive_structural"),
        ("CREATE INDEX idx_user_email ON [dbo].[users] (email);", "structural"),
        ("DROP INDEX idx_user_email ON [dbo].[users];", "destructive_structural"),
        ("TRUNCATE TABLE [dbo].[session_cache];", "destructive_structural"),
        ("CREATE VIEW active_users AS SELECT * FROM [dbo].[users] WHERE active = 1;", "structural"),
    ]
    for sql, exp_risk in ddl_statements:
        parsed = parse_statement(sql, dialect="tsql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == exp_risk, f"Expected {exp_risk} for: {sql}"


def test_mssql_capability_truth() -> None:
    """MSSQL_CAPABILITIES reflects ground truth (D-165)."""
    assert MSSQL_CAPABILITIES.ddl_transactions is True
    assert MSSQL_CAPABILITIES.preview_rollback_safe is True
    assert MSSQL_CAPABILITIES.savepoints is True
    assert MSSQL_CAPABILITIES.cancellation is True
    assert MSSQL_CAPABILITIES.parameter_styles == ["qmark"]
