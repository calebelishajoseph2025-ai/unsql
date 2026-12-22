"""Unit tests for MySQL and MariaDB SQL analysis and DDL safety (Packet 13.4, 13.5).

Verifies:
- Function allowlist matching against functions_mysql.toml (D-79).
- Explicit denial of dangerous functions (sleep, benchmark, load_file, sys_eval) (D-120).
- Explicit denial of dangerous constructs (INTO OUTFILE, LOAD DATA LOCAL INFILE).
- Implicit DDL commit awareness: DDL statements are NOT preview-safe (D-104).
- MySQL and MariaDB capability truth: transactional_ddl = False.
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import AnalysisError
from unsql.engines.capabilities import MARIADB_CAPABILITIES, MYSQL_CAPABILITIES
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_allowed_mysql_functions_pass(dialect: str) -> None:
    """Standard allowed scalar, aggregate, and window functions analyze safely as read risk."""
    queries = [
        "SELECT CONCAT(first_name, ' ', last_name) AS full_name FROM users;",
        "SELECT NOW(), CURDATE(), DATE_ADD(NOW(), INTERVAL 7 DAY);",
        "SELECT JSON_EXTRACT(metadata, '$.role') FROM accounts;",
        "SELECT dept_id, GROUP_CONCAT(name ORDER BY name ASC) FROM employees GROUP BY dept_id;",
        "SELECT id, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC) FROM employees;",
    ]
    for sql in queries:
        parsed = parse_statement(sql, dialect="mysql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == "read"
        assert analyzed.analysis_confidence == "full"
        assert analyzed.preview_rollback_safe is True


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_denied_functions_fail_closed(dialect: str) -> None:
    """Denied functions (SLEEP, BENCHMARK, etc.) fail closed to unknown risk class."""
    denied_queries = [
        "SELECT SLEEP(5);",
        "SELECT BENCHMARK(10000000, MD5('test'));",
        "SELECT LOAD_FILE('/etc/passwd');",
        "SELECT SYS_EVAL('id');",
    ]
    for sql in denied_queries:
        parsed = parse_statement(sql, dialect="mysql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == "unknown"
        assert analyzed.analysis_confidence == "opaque"
        assert analyzed.preview_rollback_safe is False
        assert any("denied" in f.lower() for f in analyzed.validation_findings)


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_denied_mysql_commands_fail_closed(dialect: str) -> None:
    """Dangerous file export and local infile commands fail closed to unknown risk class."""
    dangerous = [
        "SELECT * FROM users INTO OUTFILE '/tmp/dump.txt';",
        "SELECT * FROM users INTO DUMPFILE '/tmp/dump.bin';",
        "LOAD DATA LOCAL INFILE '/etc/passwd' INTO TABLE stolen_data;",
        "SHUTDOWN;",
        "RESET MASTER;",
    ]
    for sql in dangerous:
        try:
            parsed = parse_statement(sql, dialect="mysql")
            analyzed = analyze_statement(parsed, dialect=dialect)
            assert analyzed.risk_class == "unknown"
            assert analyzed.preview_rollback_safe is False
            assert analyzed.analysis_confidence == "opaque"
        except AnalysisError:
            # If the parser itself refuses or fails, that also fails closed
            pass


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_ddl_is_not_preview_safe_due_to_implicit_commit(dialect: str) -> None:
    """Any DDL statement triggers implicit commit and is not preview safe (D-104)."""
    ddl_statements = [
        "CREATE TABLE audit_log (id INT PRIMARY KEY);",
        "ALTER TABLE users ADD COLUMN phone VARCHAR(20);",
        "DROP TABLE temp_data;",
        "CREATE INDEX idx_user_email ON users (email);",
        "DROP INDEX idx_user_email ON users;",
        "TRUNCATE TABLE session_cache;",
        "CREATE VIEW active_users AS SELECT * FROM users WHERE active = 1;",
    ]
    for sql in ddl_statements:
        parsed = parse_statement(sql, dialect="mysql")
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class in ("structural", "destructive_structural")
        assert analyzed.preview_rollback_safe is False
        assert any(
            "implicit commit" in f.lower() or "d-104" in f.lower()
            for f in analyzed.validation_findings
        )


def test_capability_truth_for_mysql_and_mariadb() -> None:
    """Capability matrices reflect ground truth regarding implicit DDL commit (D-104)."""
    assert MYSQL_CAPABILITIES.ddl_transactions is False
    assert MYSQL_CAPABILITIES.preview_rollback_safe is False
    assert MYSQL_CAPABILITIES.savepoints is True
    assert MYSQL_CAPABILITIES.cancellation is True

    assert MARIADB_CAPABILITIES.ddl_transactions is False
    assert MARIADB_CAPABILITIES.preview_rollback_safe is False
    assert MARIADB_CAPABILITIES.savepoints is True
    assert MARIADB_CAPABILITIES.cancellation is True
