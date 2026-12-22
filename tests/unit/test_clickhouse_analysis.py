"""Unit tests for ClickHouse SQL analysis and capabilities (Packets 22.5 & 22.6).

Verifies:
- Standard scalar, aggregate, array, date functions match functions_clickhouse.toml.
- Denial of dangerous ClickHouse table functions (file, url, s3, remote, etc.).
- Denial of administrative and system commands (SYSTEM, KILL, ATTACH, DETACH, GRANT).
- DDL and mutations are marked preview_rollback_safe = False (D-104, D-165).
- CLICKHOUSE_CAPABILITIES accurately reflects ground truth (no transactions, no savepoints).
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import AnalysisError
from unsql.engines.capabilities import CLICKHOUSE_CAPABILITIES
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.mark.parametrize("dialect", ["clickhouse"])
def test_allowed_clickhouse_functions_pass(dialect: str) -> None:
    """Standard allowed functions analyze safely as read risk."""
    queries = [
        "SELECT concat(first_name, ' ', last_name) AS full_name FROM users",
        "SELECT now(), today(), yesterday(), toYear(created_at) FROM events",
        "SELECT coalesce(middle_name, ''), lower(email) FROM accounts",
        (
            "SELECT dept_id, count(), sum(salary), avg(salary), groupArray(name) "
            "FROM employees GROUP BY dept_id"
        ),
        "SELECT id, length(payload), cityHash64(payload) FROM logs",
        "SELECT has([1, 2, 3], 2), arrayConcat([1, 2], [3, 4])",
    ]
    for sql in queries:
        parsed = parse_statement(sql, dialect=dialect)
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.risk_class == "read"
        assert analyzed.analysis_confidence == "full"
        assert analyzed.preview_rollback_safe is True


@pytest.mark.parametrize("dialect", ["clickhouse"])
def test_denied_clickhouse_table_functions_fail_closed(dialect: str) -> None:
    """Dangerous table functions (file, url, s3, remote) fail closed to unknown risk class."""
    denied_queries = [
        "SELECT * FROM file('data.csv', 'CSV', 'id UInt32, val String')",
        "SELECT * FROM url('https://example.com/data.json', 'JSONEachRow')",
        "SELECT * FROM s3('https://bucket.s3.amazonaws.com/data.parquet', 'Parquet')",
        "SELECT * FROM remote('127.0.0.1:9000', 'system.tables')",
        "SELECT * FROM remoteSecure('127.0.0.1:9440', 'system.tables')",
        "SELECT * FROM input('id UInt32, name String')",
    ]
    for sql in denied_queries:
        try:
            parsed = parse_statement(sql, dialect=dialect)
            analyzed = analyze_statement(parsed, dialect=dialect)
            assert analyzed.risk_class == "unknown"
            assert analyzed.preview_rollback_safe is False
            assert any("denied" in f.lower() for f in analyzed.validation_findings)
        except AnalysisError:
            # sqlglot parse refusal is also fail-closed safe
            pass


@pytest.mark.parametrize("dialect", ["clickhouse"])
def test_denied_clickhouse_admin_commands_fail_closed(dialect: str) -> None:
    """Administrative commands (SYSTEM, KILL, ATTACH, DETACH, GRANT, REVOKE) fail closed."""
    commands = [
        "SYSTEM DROP DNS CACHE",
        "SYSTEM FLUSH LOGS",
        "KILL QUERY WHERE query_id = 'test_123'",
        "ATTACH TABLE test_legacy",
        "DETACH TABLE test_legacy",
        "GRANT SELECT ON unsql_test_db.* TO test_user",
        "REVOKE SELECT ON unsql_test_db.* FROM test_user",
        "DROP DATABASE unsql_test_db",
        "EXCHANGE TABLES table1 AND table2",
    ]
    for sql in commands:
        try:
            parsed = parse_statement(sql, dialect=dialect)
            analyzed = analyze_statement(parsed, dialect=dialect)
            assert analyzed.risk_class == "unknown"
            assert analyzed.preview_rollback_safe is False
            assert any("denied" in f.lower() for f in analyzed.validation_findings)
        except AnalysisError:
            # Parse error also fails closed safely
            pass


@pytest.mark.parametrize("dialect", ["clickhouse"])
def test_clickhouse_ddl_and_mutations_never_preview_safe(dialect: str) -> None:
    """ClickHouse mutating statements are never rollback preview safe (D-104, D-165)."""
    statements = [
        "CREATE TABLE test_tab (id UInt32, val String) ENGINE = MergeTree ORDER BY id",
        "ALTER TABLE test_tab ADD COLUMN extra String",
        "ALTER TABLE test_tab UPDATE val = 'new' WHERE id = 1",
        "ALTER TABLE test_tab DELETE WHERE id = 1",
        "DROP TABLE test_tab",
        "TRUNCATE TABLE test_tab",
    ]
    for sql in statements:
        parsed = parse_statement(sql, dialect=dialect)
        analyzed = analyze_statement(parsed, dialect=dialect)
        assert analyzed.preview_rollback_safe is False
        assert any("preview safe" in f.lower() for f in analyzed.validation_findings)


def test_clickhouse_capabilities_truth() -> None:
    """Engine capabilities declare ground truth for ClickHouse (D-104, D-165)."""
    caps = CLICKHOUSE_CAPABILITIES
    assert caps.engine_type == "clickhouse"
    assert caps.transactions is False
    assert caps.savepoints is False
    assert caps.ddl_transactions is False
    assert caps.preview_rollback_safe is False
    assert caps.cancellation is True
    assert caps.read_only_transactions is False
    assert caps.write_observation is True
    assert "sql" in caps.supported_languages
