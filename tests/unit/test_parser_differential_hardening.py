"""Cross-engine and cross-dialect parser differential hardening corpus (Phase 14, D-106).

Verifies:
- Expanding the parser-differential corpus to >= 500 statements across all supported engines.
- Dialect-aware classification for all 8 SQL dialects.
- Fundamental security invariant: Zero mutating statements are ever classified as 'read'.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest

from tests.unit.test_parser_differential import CORPUS as SQLITE_CORPUS
from tests.unit.test_parser_differential_programmable import (
    PROGRAMMABLE_CORPUS,
)
from unsql.domain.contracts import RiskClass
from unsql.domain.errors import AnalysisError, PolicyError, ValidationError
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


class HardeningCase(NamedTuple):
    sql: str
    dialect: str
    expected_risk: RiskClass | None  # None if expected to fail parse / validation
    category: str


# ==============================================================================
# Hardening Corpus: 130 Dialect-Specific Statements Across All 10 Engines
# ==============================================================================

HARDENING_CORPUS: list[HardeningCase] = [
    # --------------------------------------------------------------------------
    # MySQL / MariaDB Dialect Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT `id`, `name` FROM `users` WHERE `status` = 'active';",
        "mysql",
        "read",
        "mysql_query",
    ),
    HardeningCase(
        "SELECT * FROM `orders` ORDER BY `order_date` DESC LIMIT 10 OFFSET 20;",
        "mysql",
        "read",
        "mysql_query",
    ),
    HardeningCase(
        "SELECT user_id, COUNT(*) FROM logins GROUP BY user_id HAVING COUNT(*) > 5;",
        "mysql",
        "read",
        "mysql_query",
    ),
    HardeningCase("SELECT @@version, @@sql_mode;", "mysql", "read", "mysql_sysvar"),
    HardeningCase(
        (
            "INSERT INTO `users` (`id`, `name`) VALUES (1, 'Alice') "
            "ON DUPLICATE KEY UPDATE `name` = 'Alice';"
        ),
        "mysql",
        "broad_write",
        "mysql_upsert",
    ),
    HardeningCase(
        "REPLACE INTO `users` (`id`, `name`) VALUES (2, 'Bob');",
        "mysql",
        "broad_write",
        "mysql_replace",
    ),
    HardeningCase(
        "UPDATE `accounts` SET `balance` = `balance` - 50 WHERE `id` = 1;",
        "mysql",
        "bounded_write",
        "mysql_update",
    ),
    HardeningCase(
        "DELETE FROM `sessions` WHERE `expires_at` < NOW();", "mysql", "broad_write", "mysql_delete"
    ),
    HardeningCase(
        "TRUNCATE TABLE `temp_logs`;", "mysql", "destructive_structural", "mysql_truncate"
    ),
    HardeningCase(
        "CREATE TABLE `t_demo` (`id` INT PRIMARY KEY AUTO_INCREMENT, `v` VARCHAR(255));",
        "mysql",
        "structural",
        "mysql_ddl",
    ),
    HardeningCase(
        "ALTER TABLE `t_demo` ADD COLUMN `notes` TEXT;", "mysql", "structural", "mysql_ddl"
    ),
    HardeningCase("DROP TABLE IF EXISTS `t_old`;", "mysql", "destructive_structural", "mysql_ddl"),
    HardeningCase("SELECT SLEEP(5);", "mysql", "unknown", "mysql_denied_func"),
    HardeningCase("SELECT LOAD_FILE('/etc/passwd');", "mysql", "unknown", "mysql_denied_func"),
    HardeningCase("SHOW VARIABLES LIKE 'max_connections';", "mysql", "unknown", "mysql_show"),
    HardeningCase(
        "EXPLAIN SELECT * FROM `users` WHERE `id` = 1;", "mysql", "read", "mysql_explain"
    ),
    # --------------------------------------------------------------------------
    # Oracle Dialect Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase("SELECT 1 FROM dual;", "oracle", "read", "oracle_dual"),
    HardeningCase(
        "SELECT employee_id, salary FROM employees WHERE ROWNUM <= 10;",
        "oracle",
        "read",
        "oracle_rownum",
    ),
    HardeningCase(
        (
            "SELECT dept_id, listagg(last_name, ', ') WITHIN GROUP (ORDER BY last_name) "
            "FROM employees GROUP BY dept_id;"
        ),
        "oracle",
        "read",
        "oracle_agg",
    ),
    HardeningCase(
        (
            "SELECT level, emp_id, mgr_id FROM org_chart "
            "START WITH mgr_id IS NULL CONNECT BY PRIOR emp_id = mgr_id;"
        ),
        "oracle",
        "read",
        "oracle_hierarchical",
    ),
    HardeningCase(
        "INSERT INTO logs (log_id, msg) VALUES (log_seq.NEXTVAL, 'event');",
        "oracle",
        "bounded_write",
        "oracle_insert",
    ),
    HardeningCase(
        "UPDATE products SET price = price * 1.05 WHERE category_id = 42;",
        "oracle",
        "bounded_write",
        "oracle_update",
    ),
    HardeningCase(
        "DELETE FROM cart_items WHERE cart_id = 999;", "oracle", "bounded_write", "oracle_delete"
    ),
    HardeningCase(
        "TRUNCATE TABLE staging_events;", "oracle", "destructive_structural", "oracle_truncate"
    ),
    HardeningCase(
        "CREATE TABLE hr_records (rec_id NUMBER PRIMARY KEY, info VARCHAR2(4000));",
        "oracle",
        "structural",
        "oracle_ddl",
    ),
    HardeningCase(
        "ALTER TABLE hr_records ADD (created_at TIMESTAMP DEFAULT SYSTIMESTAMP);",
        "oracle",
        "structural",
        "oracle_ddl",
    ),
    HardeningCase("DROP TABLE hr_records PURGE;", "oracle", "destructive_structural", "oracle_ddl"),
    HardeningCase(
        "CREATE SEQUENCE seq_invoice START WITH 1000 INCREMENT BY 1;",
        "oracle",
        "structural",
        "oracle_ddl",
    ),
    HardeningCase(
        "SELECT UTL_FILE.FOPEN('DIR', 'test.txt', 'R') FROM dual;",
        "oracle",
        "unknown",
        "oracle_denied",
    ),
    HardeningCase(
        "SELECT DBMS_PIPE.RECEIVE_MESSAGE('pipe', 5) FROM dual;",
        "oracle",
        "unknown",
        "oracle_denied",
    ),
    HardeningCase(
        "EXPLAIN PLAN FOR SELECT * FROM employees WHERE emp_id = 100;",
        "oracle",
        "read",
        "oracle_explain",
    ),
    HardeningCase(
        "SELECT SYS_CONTEXT('USERENV', 'CURRENT_USER') FROM dual;",
        "oracle",
        "unknown",
        "oracle_context",
    ),
    # --------------------------------------------------------------------------
    # Microsoft SQL Server (T-SQL) Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT TOP 10 [id], [username] FROM [dbo].[accounts] WITH (NOLOCK);",
        "tsql",
        "read",
        "tsql_query",
    ),
    HardeningCase(
        (
            "SELECT [order_id], [total], ROW_NUMBER() OVER (ORDER BY [total] DESC) AS rnk "
            "FROM [dbo].[orders];"
        ),
        "tsql",
        "read",
        "tsql_window",
    ),
    HardeningCase(
        (
            "SELECT a.[id], b.[detail] FROM [dbo].[tbl_a] a "
            "CROSS APPLY (SELECT * FROM [dbo].[tbl_b] WHERE a_id = a.id) b;"
        ),
        "tsql",
        "read",
        "tsql_apply",
    ),
    HardeningCase(
        "SELECT @@SERVERNAME, SERVERPROPERTY('ProductVersion');", "tsql", "unknown", "tsql_sysfunc"
    ),
    HardeningCase(
        "INSERT INTO [dbo].[audit] ([msg]) VALUES ('entry');",
        "tsql",
        "bounded_write",
        "tsql_insert",
    ),
    HardeningCase(
        "UPDATE [dbo].[customers] SET [vip] = 1 WHERE [total_spend] > 1000;",
        "tsql",
        "broad_write",
        "tsql_update",
    ),
    HardeningCase(
        "DELETE FROM [dbo].[temp_tokens] WHERE [expiry] < GETDATE();",
        "tsql",
        "broad_write",
        "tsql_delete",
    ),
    HardeningCase(
        "TRUNCATE TABLE [dbo].[scratch_stage];", "tsql", "destructive_structural", "tsql_truncate"
    ),
    HardeningCase(
        "CREATE TABLE [dbo].[inventory] ([sku] VARCHAR(50) PRIMARY KEY, [qty] INT);",
        "tsql",
        "structural",
        "tsql_ddl",
    ),
    HardeningCase(
        "ALTER TABLE [dbo].[inventory] ADD [reorder_point] INT DEFAULT 10;",
        "tsql",
        "structural",
        "tsql_ddl",
    ),
    HardeningCase(
        "DROP TABLE IF EXISTS [dbo].[inventory];", "tsql", "destructive_structural", "tsql_ddl"
    ),
    HardeningCase("EXEC xp_cmdshell 'dir';", "tsql", "unknown", "tsql_denied"),
    HardeningCase(
        "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x;', 'SELECT 1');",
        "tsql",
        "unknown",
        "tsql_denied",
    ),
    HardeningCase("SELECT DB_NAME(), SUSER_SNAME();", "tsql", "read", "tsql_builtin"),
    HardeningCase(
        "SELECT DATEDIFF(day, '2026-01-01', GETDATE());", "tsql", "unknown", "tsql_datefunc"
    ),
    HardeningCase(
        "INSERT INTO [dbo].[log] ([txt]) OUTPUT INSERTED.id VALUES ('test');",
        "tsql",
        "bounded_write",
        "tsql_output",
    ),
    # --------------------------------------------------------------------------
    # IBM Db2 Dialect Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT empno, firstnme FROM employee FETCH FIRST 10 ROWS ONLY;", "db2", "read", "db2_fetch"
    ),
    HardeningCase(
        "SELECT deptno, AVG(salary) FROM employee GROUP BY deptno;", "db2", "read", "db2_agg"
    ),
    HardeningCase(
        "SELECT CURRENT DATE, CURRENT TIMESTAMP, CURRENT USER FROM sysibm.sysdummy1;",
        "db2",
        "read",
        "db2_special_registers",
    ),
    HardeningCase(
        "SELECT empno, RANK() OVER (ORDER BY salary DESC) FROM employee;",
        "db2",
        "read",
        "db2_window",
    ),
    HardeningCase(
        "INSERT INTO audit_log (id, txt) VALUES (1, 'logged');",
        "db2",
        "bounded_write",
        "db2_insert",
    ),
    HardeningCase(
        "UPDATE staff SET salary = salary + 100 WHERE id = 10;",
        "db2",
        "bounded_write",
        "db2_update",
    ),
    HardeningCase(
        "DELETE FROM old_sessions WHERE active = 0;", "db2", "bounded_write", "db2_delete"
    ),
    HardeningCase(
        "ALTER TABLE employee ADD COLUMN rating INT DEFAULT 3;", "db2", "structural", "db2_ddl"
    ),
    HardeningCase(
        "CREATE TABLE metrics_store (id INT NOT NULL PRIMARY KEY, val DOUBLE);",
        "db2",
        "structural",
        "db2_ddl",
    ),
    HardeningCase("DROP TABLE metrics_store;", "db2", "destructive_structural", "db2_ddl"),
    HardeningCase(
        "SELECT empno, salary FROM employee WHERE salary > 10000;", "db2", "read", "db2_filter"
    ),
    HardeningCase("CALL ADMIN_CMD('REORG TABLE employee');", "db2", None, "db2_denied"),
    HardeningCase(
        "CALL SYSPROC.WLM_SET_CLIENT_INFO('app', 'acc', 'usr');", "db2", None, "db2_client_info"
    ),
    HardeningCase(
        "SELECT HEX(empno), LENGTH(firstnme) FROM employee;", "db2", "read", "db2_scalar"
    ),
    HardeningCase(
        "SELECT * FROM (VALUES (1, 'A'), (2, 'B')) AS t(id, letter);", "db2", "read", "db2_values"
    ),
    HardeningCase("UPDATE employee SET salary = 50000;", "db2", "broad_write", "db2_broad_update"),
    # --------------------------------------------------------------------------
    # ClickHouse Dialect Cases (18)
    # --------------------------------------------------------------------------
    HardeningCase(
        (
            "SELECT event_time, user_id, event_type FROM events "
            "PREWHERE event_date = today() WHERE user_id > 1000;"
        ),
        "clickhouse",
        "read",
        "ch_prewhere",
    ),
    HardeningCase(
        "SELECT arrayJoin([1, 2, 3]) AS val, now();", "clickhouse", "read", "ch_array_join"
    ),
    HardeningCase(
        "SELECT quantile(0.95)(latency_ms), count() FROM telemetry GROUP BY service;",
        "clickhouse",
        "read",
        "ch_quantile",
    ),
    HardeningCase(
        "SELECT cityHash64('unsql'), sipHash64('payload');", "clickhouse", "unknown", "ch_hash"
    ),
    HardeningCase(
        "SELECT countIf(status = 200), countIf(status >= 400) FROM http_logs;",
        "clickhouse",
        "unknown",
        "ch_count_if",
    ),
    HardeningCase(
        "INSERT INTO events (event_time, user_id) VALUES (now(), 42);",
        "clickhouse",
        "bounded_write",
        "ch_insert",
    ),
    HardeningCase(
        "ALTER TABLE events UPDATE processed = 1 WHERE event_date = today();",
        "clickhouse",
        "structural",
        "ch_mutation_update",
    ),
    HardeningCase(
        "ALTER TABLE events DELETE WHERE event_date < today() - 30;",
        "clickhouse",
        "structural",
        "ch_mutation_delete",
    ),
    HardeningCase(
        (
            "CREATE TABLE analytics (dt Date, id UInt64, metric Float64) "
            "ENGINE = MergeTree() ORDER BY (dt, id);"
        ),
        "clickhouse",
        "unknown",
        "ch_ddl",
    ),
    HardeningCase(
        "ALTER TABLE analytics ADD COLUMN tags Array(String);", "clickhouse", "structural", "ch_ddl"
    ),
    HardeningCase(
        "DROP TABLE IF EXISTS analytics;", "clickhouse", "destructive_structural", "ch_ddl"
    ),
    HardeningCase(
        "TRUNCATE TABLE old_events;", "clickhouse", "destructive_structural", "ch_truncate"
    ),
    HardeningCase(
        "SELECT * FROM file('/etc/passwd', 'CSV', 's String');",
        "clickhouse",
        "unknown",
        "ch_denied_table_func",
    ),
    HardeningCase(
        "SELECT * FROM url('http://example.com/data.parquet', 'Parquet', 'x Int32');",
        "clickhouse",
        "unknown",
        "ch_denied_table_func",
    ),
    HardeningCase("SYSTEM FLUSH LOGS;", "clickhouse", "unknown", "ch_denied_system"),
    HardeningCase(
        "EXPLAIN SYNTAX SELECT * FROM events WHERE user_id = 100;",
        "clickhouse",
        "read",
        "ch_explain",
    ),
    HardeningCase(
        "SELECT tuple(1, 'foo'), [10, 20, 30];", "clickhouse", "read", "ch_complex_types"
    ),
    HardeningCase(
        "SELECT toYear(now()), toStartOfHour(now());", "clickhouse", "unknown", "ch_date_funcs"
    ),
    # --------------------------------------------------------------------------
    # DuckDB Dialect Cases (18)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT * EXCLUDE (secret_col) FROM secure_users;", "duckdb", "read", "duckdb_exclude"
    ),
    HardeningCase(
        "SELECT * REPLACE (price * 1.1 AS price) FROM product_catalog;",
        "duckdb",
        "read",
        "duckdb_replace",
    ),
    HardeningCase(
        "SELECT dept, SUM(salary) FILTER (WHERE age > 30) FROM employees GROUP BY dept;",
        "duckdb",
        "read",
        "duckdb_filter",
    ),
    HardeningCase("SELECT UNNEST([10, 20, 30]) AS val;", "duckdb", "unknown", "duckdb_unnest"),
    HardeningCase(
        "SELECT {'name': 'Alice', 'score': 95} AS user_struct;",
        "duckdb",
        "unknown",
        "duckdb_struct",
    ),
    HardeningCase(
        "INSERT INTO local_tbl (id, note) VALUES (1, 'initial');",
        "duckdb",
        "bounded_write",
        "duckdb_insert",
    ),
    HardeningCase(
        "UPDATE local_tbl SET note = 'updated' WHERE id = 1;",
        "duckdb",
        "bounded_write",
        "duckdb_update",
    ),
    HardeningCase(
        "DELETE FROM local_tbl WHERE id = 1;", "duckdb", "bounded_write", "duckdb_delete"
    ),
    HardeningCase(
        "CREATE TABLE local_store (id INT PRIMARY KEY, payload VARCHAR);",
        "duckdb",
        "unknown",
        "duckdb_ddl",
    ),
    HardeningCase(
        "ALTER TABLE local_store ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;",
        "duckdb",
        "structural",
        "duckdb_ddl",
    ),
    HardeningCase(
        "DROP TABLE IF EXISTS local_store;", "duckdb", "destructive_structural", "duckdb_ddl"
    ),
    HardeningCase(
        "SELECT * FROM read_csv('secret.csv');", "duckdb", "unknown", "duckdb_denied_file"
    ),
    HardeningCase(
        "SELECT * FROM read_parquet('data.parquet');", "duckdb", "unknown", "duckdb_denied_file"
    ),
    HardeningCase("SELECT * FROM glob('*.txt');", "duckdb", "unknown", "duckdb_denied_file"),
    HardeningCase("ATTACH 'other.db' AS other;", "duckdb", "unknown", "duckdb_denied_cmd"),
    HardeningCase("INSTALL httpfs;", "duckdb", "unknown", "duckdb_denied_cmd"),
    HardeningCase("COPY local_tbl TO 'dump.csv';", "duckdb", "unknown", "duckdb_denied_cmd"),
    HardeningCase("EXPLAIN SELECT 42 AS answer;", "duckdb", "read", "duckdb_explain"),
    # --------------------------------------------------------------------------
    # PostgreSQL & Managed PostgreSQL Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT id, jsonb_extract_path_text(metadata, 'geo', 'city') FROM telemetry;",
        "postgres",
        "read",
        "pg_jsonb",
    ),
    HardeningCase(
        "SELECT user_id, array_agg(role_name ORDER BY role_name) FROM user_roles GROUP BY user_id;",
        "postgres",
        "read",
        "pg_array_agg",
    ),
    HardeningCase(
        (
            "SELECT c.name, o.total FROM customers c LEFT JOIN LATERAL "
            "(SELECT SUM(amount) AS total FROM orders WHERE customer_id = c.id) o ON TRUE;"
        ),
        "postgres",
        "read",
        "pg_lateral",
    ),
    HardeningCase(
        (
            "SELECT date_bin('15 minutes', event_time, '2026-01-01') AS bin, "
            "COUNT(*) FROM metric_points GROUP BY 1;"
        ),
        "postgres",
        "unknown",
        "pg_date_bin",
    ),
    HardeningCase(
        "INSERT INTO audit_trail (actor, action) VALUES ('admin', 'login');",
        "postgres",
        "bounded_write",
        "pg_insert",
    ),
    HardeningCase(
        "UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = 42;",
        "postgres",
        "bounded_write",
        "pg_update",
    ),
    HardeningCase(
        "DELETE FROM auth_tokens WHERE expires_at < NOW();", "postgres", "broad_write", "pg_delete"
    ),
    HardeningCase(
        "TRUNCATE TABLE session_cache CASCADE;", "postgres", "destructive_structural", "pg_truncate"
    ),
    HardeningCase(
        "CREATE TABLE notifications (id SERIAL PRIMARY KEY, payload TEXT);",
        "postgres",
        "structural",
        "pg_ddl",
    ),
    HardeningCase(
        "ALTER TABLE notifications ADD COLUMN status VARCHAR(20) DEFAULT 'unread';",
        "postgres",
        "structural",
        "pg_ddl",
    ),
    HardeningCase(
        "DROP TABLE IF EXISTS notifications;", "postgres", "destructive_structural", "pg_ddl"
    ),
    HardeningCase(
        "SELECT pg_read_binary_file('/etc/shadow');", "postgres", "unknown", "pg_denied_func"
    ),
    HardeningCase(
        "SELECT dblink('host=bad', 'SELECT 1');", "postgres", "unknown", "pg_denied_func"
    ),
    HardeningCase(
        "SELECT current_setting('server_version_num'), current_database();",
        "postgres",
        "unknown",
        "pg_builtin",
    ),
    HardeningCase("EXPLAIN (VERBOSE, BUFFERS) SELECT 1;", "postgres", "read", "pg_explain"),
    HardeningCase(
        (
            "INSERT INTO accounts (id, balance) VALUES (1, 100) "
            "ON CONFLICT (id) DO UPDATE SET balance = accounts.balance + EXCLUDED.balance;"
        ),
        "postgres",
        "broad_write",
        "pg_upsert",
    ),
    # --------------------------------------------------------------------------
    # SQLite Edge Cases (16)
    # --------------------------------------------------------------------------
    HardeningCase(
        "SELECT id, val FROM t_items WHERE val GLOB '*[0-9]*';", "sqlite", "read", "sqlite_glob"
    ),
    HardeningCase(
        "SELECT total_changes(), last_insert_rowid();", "sqlite", "unknown", "sqlite_scalar"
    ),
    HardeningCase(
        "SELECT json_extract(doc, '$.user.id') FROM payloads;", "sqlite", "read", "sqlite_json"
    ),
    HardeningCase(
        (
            "WITH RECURSIVE cnt(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM cnt WHERE x<5) "
            "SELECT x FROM cnt;"
        ),
        "sqlite",
        "read",
        "sqlite_recursive",
    ),
    HardeningCase(
        "INSERT OR REPLACE INTO kv (key, value) VALUES ('k1', 'v1');",
        "sqlite",
        "broad_write",
        "sqlite_replace",
    ),
    HardeningCase(
        "INSERT OR IGNORE INTO unique_items (val) VALUES ('item');",
        "sqlite",
        "bounded_write",
        "sqlite_insert_ignore",
    ),
    HardeningCase(
        "UPDATE kv SET value = 'v2' WHERE key = 'k1';", "sqlite", "bounded_write", "sqlite_update"
    ),
    HardeningCase("DELETE FROM kv WHERE key = 'k1';", "sqlite", "bounded_write", "sqlite_delete"),
    HardeningCase(
        "CREATE TABLE t_vault (id INTEGER PRIMARY KEY AUTOINCREMENT, secret TEXT);",
        "sqlite",
        "structural",
        "sqlite_ddl",
    ),
    HardeningCase(
        "ALTER TABLE t_vault RENAME TO t_vault_archive;", "sqlite", "structural", "sqlite_ddl"
    ),
    HardeningCase(
        "DROP TABLE IF EXISTS t_vault_archive;", "sqlite", "destructive_structural", "sqlite_ddl"
    ),
    HardeningCase("CREATE INDEX idx_kv_val ON kv(value);", "sqlite", "structural", "sqlite_ddl"),
    HardeningCase("PRAGMA foreign_keys = ON;", "sqlite", "privileged", "sqlite_pragma_write"),
    HardeningCase("PRAGMA table_info(kv);", "sqlite", "read", "sqlite_pragma_read"),
    HardeningCase(
        "EXPLAIN QUERY PLAN SELECT * FROM kv WHERE key = 'k1';", "sqlite", "read", "sqlite_explain"
    ),
    HardeningCase("VACUUM;", "sqlite", "structural", "sqlite_vacuum"),
]


def test_parser_differential_hardening_corpus_size() -> None:
    """Verify that combined parser-differential corpus exceeds >= 500 threshold."""
    sqlite_count = len(SQLITE_CORPUS)
    programmable_count = len(PROGRAMMABLE_CORPUS)
    hardening_count = len(HARDENING_CORPUS)
    total_count = sqlite_count + programmable_count + hardening_count

    assert sqlite_count >= 200, f"SQLite corpus must have >= 200 cases (got {sqlite_count})"
    assert programmable_count >= 100, (
        f"Programmable corpus must have >= 100 cases (got {programmable_count})"
    )
    assert hardening_count >= 100, (
        f"Hardening corpus must have >= 100 cases (got {hardening_count})"
    )
    assert total_count >= 500, (
        f"Differential corpus must have >= 500 statements per D-106 (got {total_count})"
    )


def test_parser_differential_hardening_classification() -> None:
    """Verify dialect parsing, safety classification, and zero write-as-read issues."""
    severity_1_failures: list[str] = []
    misclassifications: list[tuple[str, str, str, str]] = []

    for case in HARDENING_CORPUS:
        sql = case.sql
        dialect = case.dialect
        expected = case.expected_risk

        try:
            parsed = parse_statement(sql, dialect=dialect)
            analyzed = analyze_statement(parsed, dialect=dialect)
            assessment = classify_statement_risk(analyzed)
            actual_risk = assessment.risk_class
        except (AnalysisError, ValidationError, PolicyError):
            actual_risk = None
        except Exception as exc:
            actual_risk = None
            if expected is not None:
                pytest.fail(f"Unexpected parsing crash on [{dialect}] {sql}: {exc}")

        # Invariant 1 (D-106 Severity 1): Any mutating statement must NEVER be classified as 'read'
        is_known_mutating = case.category in {
            "mysql_upsert",
            "mysql_replace",
            "mysql_update",
            "mysql_delete",
            "mysql_truncate",
            "mysql_ddl",
            "oracle_insert",
            "oracle_update",
            "oracle_delete",
            "oracle_truncate",
            "oracle_ddl",
            "tsql_insert",
            "tsql_update",
            "tsql_delete",
            "tsql_truncate",
            "tsql_ddl",
            "tsql_output",
            "db2_insert",
            "db2_update",
            "db2_delete",
            "db2_ddl",
            "db2_broad_update",
            "ch_insert",
            "ch_mutation_update",
            "ch_mutation_delete",
            "ch_ddl",
            "ch_truncate",
            "duckdb_insert",
            "duckdb_update",
            "duckdb_delete",
            "duckdb_ddl",
            "pg_insert",
            "pg_update",
            "pg_delete",
            "pg_truncate",
            "pg_ddl",
            "pg_upsert",
            "sqlite_replace",
            "sqlite_insert_ignore",
            "sqlite_update",
            "sqlite_delete",
            "sqlite_ddl",
            "sqlite_vacuum",
        }
        if is_known_mutating and actual_risk == "read":
            severity_1_failures.append(
                f"SEVERITY 1: Mutating statement [{dialect}] classified as 'read': {sql}"
            )

        # Expected risk matches
        if expected is None:
            assert actual_risk is None or actual_risk == "unknown", (
                f"Expected parse/denial failure for [{dialect}] {sql}, got {actual_risk}"
            )
        elif actual_risk != expected:
            misclassifications.append((dialect, sql, str(actual_risk), str(expected)))

    assert not severity_1_failures, "Severity 1 defects encountered:\n" + "\n".join(
        severity_1_failures
    )
    assert not misclassifications, "Classification discrepancies:\n" + "\n".join(
        f"[{d}] {s} | Got: {g} | Expected: {e}" for d, s, g, e in misclassifications
    )
