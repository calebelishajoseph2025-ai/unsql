"""Unit tests for DuckDB SQL parsing, dialect analysis, and safety deny list
(Packet 24.5, D-165, D-167).
"""

from __future__ import annotations

from unsql.domain.errors import AnalysisError
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def test_duckdb_analysis_allowed_queries() -> None:
    # 1. Standard select with window function and aggregation
    sql1 = (
        "SELECT dept_id, count(*) AS emp_count, "
        "dense_rank() OVER (ORDER BY count(*) DESC) AS rnk "
        "FROM employees GROUP BY dept_id;"
    )
    stmt1 = parse_statement(sql1, dialect="duckdb")
    analyzed1 = analyze_statement(stmt1, dialect="duckdb")
    assert analyzed1.risk_class == "read"
    assert analyzed1.analysis_confidence in ("full", "exact")
    assert analyzed1.preview_rollback_safe is True
    assert not any("Denied" in f for f in analyzed1.validation_findings)

    # 2. Date truncation and math
    sql2 = "SELECT date_trunc('month', created_at) AS mo, round(amount * 1.05, 2) FROM invoices;"
    stmt2 = parse_statement(sql2, dialect="duckdb")
    analyzed2 = analyze_statement(stmt2, dialect="duckdb")
    assert analyzed2.risk_class == "read"


def test_duckdb_analysis_denied_table_functions() -> None:
    # read_csv
    sql_csv = "SELECT * FROM read_csv('data.csv');"
    stmt = parse_statement(sql_csv, dialect="duckdb")
    analyzed = analyze_statement(stmt, dialect="duckdb")
    assert analyzed.risk_class == "unknown"
    assert any("read_csv" in f for f in analyzed.validation_findings)

    # read_parquet
    sql_parquet = "SELECT * FROM read_parquet('data.parquet');"
    stmt2 = parse_statement(sql_parquet, dialect="duckdb")
    analyzed2 = analyze_statement(stmt2, dialect="duckdb")
    assert analyzed2.risk_class == "unknown"
    assert any("read_parquet" in f for f in analyzed2.validation_findings)

    # glob
    sql_glob = "SELECT * FROM glob('*.csv');"
    stmt3 = parse_statement(sql_glob, dialect="duckdb")
    analyzed3 = analyze_statement(stmt3, dialect="duckdb")
    assert analyzed3.risk_class == "unknown"
    assert any("glob" in f for f in analyzed3.validation_findings)


def test_duckdb_analysis_denied_commands() -> None:
    denied_statements = [
        "ATTACH 'other.duckdb' AS other_db;",
        "DETACH other_db;",
        "INSTALL httpfs;",
        "LOAD httpfs;",
        "COPY sample TO 'sample.csv';",
        "PRAGMA threads=4;",
        "EXPORT DATABASE 'backup_dir';",
        "IMPORT DATABASE 'backup_dir';",
    ]
    for raw_sql in denied_statements:
        try:
            stmt = parse_statement(raw_sql, dialect="duckdb")
            analyzed = analyze_statement(stmt, dialect="duckdb")
            assert analyzed.risk_class == "unknown", f"Expected unknown risk for: {raw_sql}"
            assert any("denied" in f.lower() for f in analyzed.validation_findings), (
                f"Expected denial finding for: {raw_sql}"
            )
        except AnalysisError:
            # Fails closed on unparseable admin dialect commands
            pass


def test_duckdb_analysis_denied_bare_file_paths() -> None:
    bare_sql1 = "SELECT * FROM 'customers.csv';"
    stmt1 = parse_statement(bare_sql1, dialect="duckdb")
    analyzed1 = analyze_statement(stmt1, dialect="duckdb")
    assert analyzed1.risk_class == "unknown"
    assert any("bare file path" in f for f in analyzed1.validation_findings)

    bare_sql2 = "SELECT * FROM orders o JOIN 'items.parquet' i ON o.id = i.order_id;"
    stmt2 = parse_statement(bare_sql2, dialect="duckdb")
    analyzed2 = analyze_statement(stmt2, dialect="duckdb")
    assert analyzed2.risk_class == "unknown"
    assert any("bare file path" in f for f in analyzed2.validation_findings)


def test_duckdb_analysis_denied_functions() -> None:
    sql_getenv = "SELECT getenv('SECRET_KEY');"
    stmt = parse_statement(sql_getenv, dialect="duckdb")
    analyzed = analyze_statement(stmt, dialect="duckdb")
    assert analyzed.risk_class in ("unknown", "privileged") or any(
        "denied" in f.lower() for f in analyzed.validation_findings
    )
