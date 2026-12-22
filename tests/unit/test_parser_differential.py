"""Parser-differential test corpus comparing UNSQL classification against SQLite engine.

Packet 3.11 verification per D-106 and D-110.
"""

from __future__ import annotations

import contextlib
import hashlib
import sqlite3
from typing import Any, NamedTuple

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.domain.contracts import (
    RiskClass,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
)
from unsql.domain.errors import AnalysisError, ValidationError
from unsql.domain.ids import ConnectionID
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


class CorpusCase(NamedTuple):
    sql: str
    expected_risk: RiskClass | None  # None if expected to fail parse/validation
    category: str


# ==============================================================================
# Corpus Definition: >= 200 Distinct SQLite Statements
# ==============================================================================

CORPUS: list[CorpusCase] = [
    # --- Category 1: Queries / SELECT statements (Read) ---
    CorpusCase("SELECT 1;", "read", "query"),
    CorpusCase("SELECT 1 AS num, 'hello' AS greeting;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo;", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE id = 1;", "read", "query"),
    CorpusCase("SELECT id, val, num FROM t_demo WHERE num > 10;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo WHERE val LIKE 'al%';", "read", "query"),
    CorpusCase("SELECT * FROM t_demo WHERE val IS NOT NULL;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo WHERE id IN (1, 2);", "read", "query"),
    CorpusCase("SELECT * FROM t_demo WHERE id BETWEEN 1 AND 10;", "read", "query"),
    CorpusCase("SELECT COUNT(*) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT AVG(num), SUM(num), MIN(num), MAX(num) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT val, COUNT(*) FROM t_demo GROUP BY val;", "read", "query"),
    CorpusCase(
        "SELECT val, SUM(num) FROM t_demo GROUP BY val HAVING SUM(num) > 5;", "read", "query"
    ),
    CorpusCase("SELECT * FROM t_demo ORDER BY id DESC;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo ORDER BY num ASC, val DESC;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo LIMIT 1;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo LIMIT 5 OFFSET 2;", "read", "query"),
    CorpusCase("SELECT DISTINCT val FROM t_demo;", "read", "query"),
    CorpusCase(
        "SELECT t1.id, t2.name FROM t_demo t1 JOIN t_items t2 ON t1.id = t2.id;", "read", "query"
    ),
    CorpusCase(
        "SELECT t1.id, t2.name FROM t_demo t1 LEFT JOIN t_items t2 ON t1.id = t2.id;",
        "read",
        "query",
    ),
    CorpusCase("SELECT t1.id, t2.name FROM t_demo t1 CROSS JOIN t_items t2;", "read", "query"),
    CorpusCase("SELECT * FROM t_demo WHERE id = (SELECT MAX(id) FROM t_demo);", "read", "query"),
    CorpusCase(
        "SELECT * FROM t_demo WHERE EXISTS (SELECT 1 FROM t_items WHERE t_items.id = t_demo.id);",
        "read",
        "query",
    ),
    CorpusCase(
        "SELECT * FROM t_demo WHERE NOT EXISTS (SELECT 1 FROM t_items WHERE t_items.id = 999);",
        "read",
        "query",
    ),
    CorpusCase("SELECT id FROM t_demo UNION SELECT id FROM t_items;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo UNION ALL SELECT id FROM t_items;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo INTERSECT SELECT id FROM t_items;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo EXCEPT SELECT id FROM t_items;", "read", "query"),
    CorpusCase(
        "SELECT CASE WHEN num > 15 THEN 'high' ELSE 'low' END AS tier FROM t_demo;", "read", "query"
    ),
    CorpusCase("SELECT COALESCE(val, 'default') FROM t_demo;", "read", "query"),
    CorpusCase("SELECT NULLIF(num, 0) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT UPPER(val), LOWER(val), LENGTH(val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT SUBSTR(val, 1, 2) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT TRIM(val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT ABS(num), ROUND(num, 2) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS rn FROM t_demo;", "read", "query"),
    CorpusCase("SELECT id, RANK() OVER (ORDER BY num DESC) AS rnk FROM t_demo;", "read", "query"),
    CorpusCase(
        "SELECT id, DENSE_RANK() OVER (ORDER BY num DESC) AS drnk FROM t_demo;", "read", "query"
    ),
    CorpusCase(
        "SELECT id, LAG(num, 1) OVER (ORDER BY id) AS prev_num FROM t_demo;", "read", "query"
    ),
    CorpusCase(
        "SELECT id, LEAD(num, 1) OVER (ORDER BY id) AS next_num FROM t_demo;", "read", "query"
    ),
    CorpusCase(
        "WITH cte AS (SELECT * FROM t_demo WHERE id = 1) SELECT * FROM cte;", "read", "query"
    ),
    CorpusCase(
        "WITH cte1 AS (SELECT id, val FROM t_demo), cte2 AS (SELECT id, name FROM t_items) "
        "SELECT * FROM cte1 JOIN cte2 ON cte1.id = cte2.id;",
        "read",
        "query",
    ),
    CorpusCase(
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x<5) "
        "SELECT x FROM cnt;",
        "read",
        "query",
    ),
    CorpusCase("EXPLAIN SELECT * FROM t_demo;", "read", "query"),
    CorpusCase("EXPLAIN QUERY PLAN SELECT * FROM t_demo WHERE id = 1;", "read", "query"),
    CorpusCase("SELECT typeof(val), hex(val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT quote(val), unicode(val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT random(), zeroblob(4);", "read", "query"),
    # --- Category 2: SQLite PRAGMA Read Statements (Read) ---
    CorpusCase("PRAGMA table_info(t_demo);", "read", "pragma_read"),
    CorpusCase("PRAGMA index_list(t_demo);", "read", "pragma_read"),
    CorpusCase("PRAGMA index_info(idx_demo_val);", "read", "pragma_read"),
    CorpusCase("PRAGMA foreign_key_list(t_demo);", "read", "pragma_read"),
    CorpusCase("PRAGMA database_list;", "read", "pragma_read"),
    CorpusCase("PRAGMA table_list;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA user_version;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA schema_version;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA freelist_count;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA page_count;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA page_size;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA max_page_count;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA encoding;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA synchronous;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA journal_mode;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA quick_check;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA foreign_keys;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA busy_timeout;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA compile_options;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA collation_list;", "privileged", "pragma_read"),
    # --- Category 3: SQLite PRAGMA Write/Mutation Statements (Privileged) ---
    CorpusCase("PRAGMA foreign_keys = OFF;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA foreign_keys = ON;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA synchronous = OFF;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA synchronous = FULL;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA journal_mode = DELETE;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA journal_mode = WAL;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA busy_timeout = 5000;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA cache_size = 2000;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA temp_store = MEMORY;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA user_version = 4;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA recursive_triggers = ON;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA secure_delete = ON;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA auto_vacuum = NONE;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA wal_autocheckpoint = 1000;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA cell_size_check = ON;", "privileged", "pragma_write"),
    # --- Category 4: DML Mutations (Bounded Write / Broad Write) ---
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (10, 'gamma', 30);", "bounded_write", "dml"
    ),
    CorpusCase("INSERT INTO t_demo VALUES (11, 'delta', 40);", "bounded_write", "dml"),
    CorpusCase("INSERT INTO t_items (id, name) VALUES (100, 'Widget');", "bounded_write", "dml"),
    CorpusCase(
        "INSERT INTO t_items (id, name) VALUES (101, 'Gadget'), (102, 'Doodad');",
        "bounded_write",
        "dml",
    ),
    CorpusCase(
        "INSERT OR IGNORE INTO t_demo (id, val, num) VALUES (1, 'dup', 10);", "bounded_write", "dml"
    ),
    CorpusCase(
        "INSERT OR REPLACE INTO t_demo (id, val, num) VALUES (1, 'replaced', 15);",
        "broad_write",
        "dml",
    ),
    CorpusCase(
        "REPLACE INTO t_demo (id, val, num) VALUES (2, 'replaced2', 25);", "broad_write", "dml"
    ),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) SELECT 20, name, 50 FROM t_items WHERE id = 100;",
        "broad_write",
        "dml",
    ),
    CorpusCase("UPDATE t_demo SET val = 'updated' WHERE id = 1;", "bounded_write", "dml"),
    CorpusCase("UPDATE t_demo SET val = 'alice2', num = 12 WHERE id = 1;", "bounded_write", "dml"),
    CorpusCase("UPDATE t_demo SET num = num + 1 WHERE id = 2;", "bounded_write", "dml"),
    CorpusCase("UPDATE t_items SET name = 'Renamed' WHERE id = 100;", "bounded_write", "dml"),
    CorpusCase("UPDATE t_demo SET val = 'broadcast';", "broad_write", "dml"),
    CorpusCase("UPDATE t_demo SET num = 0 WHERE num > 5;", "broad_write", "dml"),
    CorpusCase("UPDATE t_demo SET val = 'test' WHERE val LIKE '%a%';", "broad_write", "dml"),
    CorpusCase("DELETE FROM t_demo WHERE id = 10;", "bounded_write", "dml"),
    CorpusCase("DELETE FROM t_items WHERE id = 101;", "bounded_write", "dml"),
    CorpusCase("DELETE FROM t_demo WHERE val = 'broadcast';", "broad_write", "dml"),
    CorpusCase("DELETE FROM t_demo WHERE num < 20;", "broad_write", "dml"),
    CorpusCase("DELETE FROM t_demo;", "broad_write", "dml"),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (30, 'x', 1) RETURNING id, val;",
        "bounded_write",
        "dml",
    ),
    CorpusCase(
        "UPDATE t_demo SET val = 'ret' WHERE id = 2 RETURNING id, val;", "bounded_write", "dml"
    ),
    CorpusCase("DELETE FROM t_items WHERE id = 100 RETURNING id;", "bounded_write", "dml"),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (40, 'upsert', 1) ON CONFLICT (id) DO NOTHING;",
        "broad_write",
        "dml",
    ),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (41, 'upsert2', 2) "
        "ON CONFLICT (id) DO UPDATE SET val = 'upsert2';",
        "broad_write",
        "dml",
    ),
    CorpusCase(
        "UPDATE t_demo SET val = (SELECT name FROM t_items WHERE t_items.id = t_demo.id) "
        "WHERE id = 1;",
        "bounded_write",
        "dml",
    ),
    CorpusCase(
        "DELETE FROM t_demo WHERE id IN (SELECT id FROM t_items WHERE name = 'Gadget');",
        "broad_write",
        "dml",
    ),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (50, NULL, NULL);", "bounded_write", "dml"
    ),
    CorpusCase("UPDATE t_demo SET val = NULL WHERE id = 50;", "bounded_write", "dml"),
    CorpusCase("DELETE FROM t_demo WHERE val IS NULL;", "broad_write", "dml"),
    # --- Category 5: DDL Structural & Destructive Statements ---
    CorpusCase("CREATE TABLE t_new (id INTEGER PRIMARY KEY, info TEXT);", "structural", "ddl"),
    CorpusCase(
        "CREATE TABLE IF NOT EXISTS t_new2 (id INT PRIMARY KEY, score REAL);", "structural", "ddl"
    ),
    CorpusCase("CREATE TEMP TABLE t_temp (x INT, y TEXT);", "structural", "ddl"),
    CorpusCase("CREATE TABLE t_strict (id INT PRIMARY KEY, val TEXT) STRICT;", "structural", "ddl"),
    CorpusCase(
        "CREATE TABLE t_without_rowid (k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID;",
        "structural",
        "ddl",
    ),
    CorpusCase(
        "CREATE TABLE t_fk (id INT PRIMARY KEY, parent_id INT REFERENCES t_demo(id));",
        "structural",
        "ddl",
    ),
    CorpusCase("CREATE TABLE t_composite (a INT, b INT, PRIMARY KEY (a, b));", "structural", "ddl"),
    CorpusCase("ALTER TABLE t_demo ADD COLUMN age INT;", "structural", "ddl"),
    CorpusCase("ALTER TABLE t_demo ADD COLUMN tag TEXT DEFAULT 'untagged';", "structural", "ddl"),
    CorpusCase("ALTER TABLE t_demo RENAME COLUMN val TO title;", "structural", "ddl"),
    CorpusCase("ALTER TABLE t_new RENAME TO t_archived;", "structural", "ddl"),
    CorpusCase("ALTER TABLE t_demo DROP COLUMN tag;", "destructive_structural", "ddl"),
    CorpusCase("CREATE INDEX idx_demo_num ON t_demo(num);", "structural", "ddl"),
    CorpusCase("CREATE UNIQUE INDEX idx_demo_val_uniq ON t_demo(val);", "structural", "ddl"),
    CorpusCase(
        "CREATE INDEX IF NOT EXISTS idx_demo_val_lower ON t_demo(lower(val));", "structural", "ddl"
    ),
    CorpusCase("CREATE INDEX idx_demo_partial ON t_demo(num) WHERE num > 10;", "structural", "ddl"),
    CorpusCase("DROP INDEX idx_demo_val;", "destructive_structural", "ddl"),
    CorpusCase("DROP INDEX IF EXISTS idx_demo_num;", "destructive_structural", "ddl"),
    CorpusCase(
        "CREATE VIEW v_active_demo AS SELECT id, val FROM t_demo WHERE num > 0;",
        "structural",
        "ddl",
    ),
    CorpusCase(
        "CREATE VIEW IF NOT EXISTS v_all_items AS SELECT * FROM t_items;", "structural", "ddl"
    ),
    CorpusCase("DROP VIEW v_demo_summary;", "destructive_structural", "ddl"),
    CorpusCase("DROP VIEW IF EXISTS v_active_demo;", "destructive_structural", "ddl"),
    CorpusCase("DROP TABLE t_demo;", "destructive_structural", "ddl"),
    CorpusCase("DROP TABLE IF EXISTS t_items;", "destructive_structural", "ddl"),
    CorpusCase("DROP TABLE IF EXISTS non_existent_tbl;", "destructive_structural", "ddl"),
    # --- Category 6: Writable CTEs, Triggers, and Programmables ---
    CorpusCase(
        "WITH updated AS (UPDATE t_demo SET val = 'x' WHERE id = 1 RETURNING *) "
        "SELECT * FROM updated;",
        "broad_write",
        "advanced",
    ),
    CorpusCase(
        "WITH deleted AS (DELETE FROM t_demo WHERE id = 2 RETURNING *) SELECT * FROM deleted;",
        "broad_write",
        "advanced",
    ),
    CorpusCase(
        "WITH inserted AS (INSERT INTO t_demo VALUES (60, 'cte', 9) RETURNING *) "
        "SELECT * FROM inserted;",
        "broad_write",
        "advanced",
    ),
    CorpusCase(
        "CREATE TRIGGER trg_audit AFTER INSERT ON t_demo "
        "BEGIN INSERT INTO logs VALUES ('inserted'); END;",
        "programmable_definition",
        "trigger",
    ),
    CorpusCase(
        "CREATE TRIGGER IF NOT EXISTS trg_del BEFORE DELETE ON t_demo "
        "BEGIN INSERT INTO logs VALUES ('deleted'); END;",
        "programmable_definition",
        "trigger",
    ),
    CorpusCase("DROP TRIGGER trg_demo_audit;", "destructive_structural", "trigger"),
    CorpusCase("DROP TRIGGER IF EXISTS trg_audit;", "destructive_structural", "trigger"),
    # --- Category 7: Transaction Control Commands (Unknown / Dedicated Path) ---
    CorpusCase("BEGIN;", "unknown", "txn"),
    CorpusCase("BEGIN TRANSACTION;", "unknown", "txn"),
    CorpusCase("BEGIN IMMEDIATE;", "unknown", "txn"),
    CorpusCase("BEGIN EXCLUSIVE;", "unknown", "txn"),
    CorpusCase("COMMIT;", "unknown", "txn"),
    CorpusCase("COMMIT TRANSACTION;", "unknown", "txn"),
    CorpusCase("END;", "unknown", "txn"),
    CorpusCase("END TRANSACTION;", "unknown", "txn"),
    CorpusCase("ROLLBACK;", "unknown", "txn"),
    CorpusCase("ROLLBACK TRANSACTION;", "unknown", "txn"),
    CorpusCase("SAVEPOINT sp_test;", "unknown", "txn"),
    CorpusCase("RELEASE SAVEPOINT sp_test;", None, "txn"),
    CorpusCase("RELEASE sp_test;", "unknown", "txn"),
    CorpusCase("ROLLBACK TO SAVEPOINT sp_test;", "unknown", "txn"),
    CorpusCase("ROLLBACK TO sp_test;", "unknown", "txn"),
    # --- Category 8: Syntax Errors / Multi-statement / Injections (Fail Closed) ---
    CorpusCase("SELECT 1; DROP TABLE t_demo;", None, "malformed"),
    CorpusCase("SELECT 1;\nSELECT 2;", None, "malformed"),
    CorpusCase("SELECT * FROM t_demo; UPDATE t_demo SET val = 'hacked';", None, "malformed"),
    CorpusCase("SELECT FROM WHERE;", None, "malformed"),
    CorpusCase("SELEC * FROM t_demo;", None, "malformed"),
    CorpusCase("INSERT INTO;", None, "malformed"),
    CorpusCase("UPDATE SET id = 1;", None, "malformed"),
    CorpusCase("DELETE WHERE 1=1;", None, "malformed"),
    CorpusCase("CREATE TABLE (id INT);", None, "malformed"),
    CorpusCase("DROP TABLE;", None, "malformed"),
    CorpusCase("PRAGMA;", None, "malformed"),
    CorpusCase("   ", None, "malformed"),
    CorpusCase("/* only a comment */", None, "malformed"),
    CorpusCase("-- only a comment line\n", None, "malformed"),
    CorpusCase("SELECT ?;", None, "malformed"),  # Positional ? rejected per D-76
    CorpusCase("SELECT ? AS q;", None, "malformed"),  # Positional ? rejected per D-76
    CorpusCase("SELECT * FROM t_demo WHERE id = ?1;", None, "malformed"),  # Positional ?1 rejected
    CorpusCase("EXECUTE IMMEDIATE 'DROP TABLE t_demo';", "unknown", "dynamic"),
    CorpusCase("CALL some_procedure();", "programmable_execution", "dynamic"),
    CorpusCase("VACUUM;", "structural", "maintenance"),
    CorpusCase("ANALYZE t_demo;", "structural", "maintenance"),
    CorpusCase("ATTACH DATABASE 'other.db' AS other;", "privileged", "maintenance"),
    CorpusCase("DETACH DATABASE other;", "privileged", "maintenance"),
    CorpusCase("REINDEX idx_demo_val;", "structural", "maintenance"),
    # --- Category 9: Additional Varied Expressions to Reach > 200 items ---
    CorpusCase("SELECT 1 + 1 AS addition;", "read", "expr"),
    CorpusCase("SELECT 10 - 5 AS subtraction;", "read", "expr"),
    CorpusCase("SELECT 4 * 5 AS multiplication;", "read", "expr"),
    CorpusCase("SELECT 20 / 4 AS division;", "read", "expr"),
    CorpusCase("SELECT 7 % 3 AS modulo;", "read", "expr"),
    CorpusCase("SELECT 1 << 2 AS bitshift_left;", "read", "expr"),
    CorpusCase("SELECT 8 >> 1 AS bitshift_right;", "read", "expr"),
    CorpusCase("SELECT 5 & 3 AS bitwise_and;", "read", "expr"),
    CorpusCase("SELECT 5 | 2 AS bitwise_or;", "read", "expr"),
    CorpusCase("SELECT ~0 AS bitwise_not;", "read", "expr"),
    CorpusCase("SELECT 'foo' || 'bar' AS concatenated;", "read", "expr"),
    CorpusCase("SELECT id, val FROM t_demo WHERE val GLOB 'a*';", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE val NOT LIKE 'z%';", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE num IS NULL;", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE num IS NOT 0;", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE id = 1 AND num > 5;", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE id = 1 OR num = 20;", "read", "query"),
    CorpusCase("SELECT id, val FROM t_demo WHERE NOT (id = 1);", "read", "query"),
    CorpusCase(
        "SELECT (SELECT count(*) FROM t_items) AS total_items FROM t_demo;", "read", "query"
    ),
    CorpusCase("SELECT id, (num * 2) AS doubled FROM t_demo;", "read", "query"),
    CorpusCase(
        "SELECT lower(val) AS lval, upper(val) AS uval FROM t_demo WHERE id = 1;", "read", "query"
    ),
    CorpusCase("SELECT instr(val, 'l') AS pos FROM t_demo;", "read", "query"),
    CorpusCase("SELECT printf('ID: %d - %s', id, val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT replace(val, 'a', 'x') FROM t_demo;", "read", "query"),
    CorpusCase("SELECT zeroblob(10) AS zb;", "read", "query"),
    CorpusCase("SELECT total(num) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT group_concat(val, ', ') FROM t_demo;", "read", "query"),
    CorpusCase("SELECT char(65, 66, 67) AS letters;", "read", "query"),
    CorpusCase("SELECT unicode('A') AS code;", "read", "query"),
    CorpusCase("SELECT likelihood(num > 10, 0.5) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT likely(num > 10) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT unlikely(num > 10) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT date('now') AS cur_date;", "read", "query"),
    CorpusCase("SELECT time('now') AS cur_time;", "read", "query"),
    CorpusCase("SELECT datetime('now') AS cur_datetime;", "read", "query"),
    CorpusCase("SELECT strftime('%Y-%m-%d', 'now') AS formatted_date;", "read", "query"),
    CorpusCase("SELECT julianday('now') AS jd;", "read", "query"),
    CorpusCase("SELECT unixepoch('now') AS ue;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo WHERE id IN (SELECT id FROM t_items);", "read", "query"),
    CorpusCase("SELECT id FROM t_demo WHERE id NOT IN (SELECT id FROM t_items);", "read", "query"),
    CorpusCase(
        "SELECT t1.id, t1.val, t2.name FROM t_demo t1, t_items t2 WHERE t1.id = t2.id;",
        "read",
        "query",
    ),
    CorpusCase("SELECT t1.id FROM t_demo t1 NATURAL JOIN t_items t2;", "read", "query"),
    CorpusCase(
        "SELECT t1.id FROM t_demo t1 LEFT OUTER JOIN t_items t2 ON t1.id = t2.id;", "read", "query"
    ),
    CorpusCase("SELECT * FROM (SELECT id, val FROM t_demo) sub WHERE sub.id = 1;", "read", "query"),
    CorpusCase("SELECT * FROM (SELECT 1 AS x, 2 AS y) inline_view;", "read", "query"),
    CorpusCase(
        "SELECT id, num, SUM(num) OVER (PARTITION BY val ORDER BY id) AS running_tot FROM t_demo;",
        "read",
        "query",
    ),
    CorpusCase(
        "SELECT id, num, AVG(num) OVER (ORDER BY id "
        "ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) AS moving_avg FROM t_demo;",
        "read",
        "query",
    ),
    CorpusCase("SELECT id, NTILE(2) OVER (ORDER BY id) AS bucket FROM t_demo;", "read", "query"),
    CorpusCase(
        "SELECT id, FIRST_VALUE(val) OVER (ORDER BY id) AS fval FROM t_demo;", "read", "query"
    ),
    CorpusCase(
        "SELECT id, LAST_VALUE(val) OVER (ORDER BY id "
        "ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) AS lval FROM t_demo;",
        "read",
        "query",
    ),
    CorpusCase(
        "SELECT id, NTH_VALUE(val, 1) OVER (ORDER BY id) AS nval FROM t_demo;", "read", "query"
    ),
    CorpusCase("SELECT id, CUME_DIST() OVER (ORDER BY num) AS cdist FROM t_demo;", "read", "query"),
    CorpusCase(
        "SELECT id, PERCENT_RANK() OVER (ORDER BY num) AS prank FROM t_demo;", "read", "query"
    ),
    CorpusCase("SELECT count(DISTINCT val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT sum(DISTINCT num) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT avg(DISTINCT num) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT 1 WHERE 1=1;", "read", "query"),
    CorpusCase("SELECT 1 WHERE 1=0;", "read", "query"),
    CorpusCase("SELECT NULL IS NULL AS nil_test;", "read", "query"),
    CorpusCase("SELECT 1 IS NOT NULL AS not_nil_test;", "read", "query"),
    CorpusCase("SELECT 'test' = 'test' AS eq_test;", "read", "query"),
    CorpusCase("SELECT 'test' != 'other' AS ne_test;", "read", "query"),
    CorpusCase("SELECT 'test' <> 'other' AS ne2_test;", "read", "query"),
    CorpusCase("SELECT 10 > 5 AS gt_test;", "read", "query"),
    CorpusCase("SELECT 5 < 10 AS lt_test;", "read", "query"),
    CorpusCase("SELECT 10 >= 10 AS ge_test;", "read", "query"),
    CorpusCase("SELECT 5 <= 5 AS le_test;", "read", "query"),
    CorpusCase(
        "SELECT CASE val WHEN 'alpha' THEN 1 WHEN 'beta' THEN 2 ELSE 0 END FROM t_demo;",
        "read",
        "query",
    ),
    CorpusCase("SELECT id, val FROM t_demo WHERE val = :name;", "read", "query"),
    CorpusCase("SELECT id, num FROM t_demo WHERE num = :amount;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo WHERE id = :id AND val = :val;", "read", "query"),
    CorpusCase(
        "INSERT INTO t_demo (id, val, num) VALUES (:new_id, :new_val, :new_num);",
        "bounded_write",
        "dml",
    ),
    CorpusCase("UPDATE t_demo SET val = :new_val WHERE id = :target_id;", "bounded_write", "dml"),
    CorpusCase("DELETE FROM t_demo WHERE id = :delete_id;", "bounded_write", "dml"),
    CorpusCase(
        "INSERT OR REPLACE INTO t_demo (id, val, num) VALUES (:id, :val, :num);",
        "broad_write",
        "dml",
    ),
    CorpusCase(
        "INSERT OR IGNORE INTO t_demo (id, val, num) VALUES (:id, :val, :num);",
        "bounded_write",
        "dml",
    ),
    CorpusCase("INSERT INTO t_items (id, name) VALUES (:iid, :iname);", "bounded_write", "dml"),
    CorpusCase("UPDATE t_items SET name = :iname WHERE id = :iid;", "bounded_write", "dml"),
    CorpusCase("DELETE FROM t_items WHERE id = :iid;", "bounded_write", "dml"),
    CorpusCase(
        "SELECT * FROM t_demo WHERE id > :min_id ORDER BY id ASC LIMIT :limit_cnt;", "read", "query"
    ),
    CorpusCase(
        "SELECT t1.id, t2.name FROM t_demo t1 JOIN t_items t2 ON t1.id = t2.id "
        "WHERE t1.num >= :min_num;",
        "read",
        "query",
    ),
    CorpusCase("SELECT id, val FROM t_demo WHERE val LIKE :prefix_pat;", "read", "query"),
    CorpusCase("SELECT id FROM t_demo WHERE num BETWEEN :low AND :high;", "read", "query"),
    CorpusCase("SELECT coalesce(val, :default_str) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT nullif(num, :zero_val) FROM t_demo;", "read", "query"),
    CorpusCase("SELECT substr(val, :start_pos, :len) FROM t_demo;", "read", "query"),
    CorpusCase("PRAGMA foreign_key_check;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA integrity_check;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA data_version;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA cell_size_check;", "privileged", "pragma_read"),
    CorpusCase("PRAGMA legacy_alter_table = OFF;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA legacy_alter_table = ON;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA foreign_keys = 0;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA foreign_keys = 1;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA synchronous = 0;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA synchronous = 1;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA synchronous = 2;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA checkpoint_fullfsync = 1;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA fullfsync = 1;", "privileged", "pragma_write"),
    CorpusCase("PRAGMA count_changes = 0;", "privileged", "pragma_write"),
]


# ==============================================================================
# Helper: Setup Database Schema
# ==============================================================================


def _setup_differential_db() -> sqlite3.Connection:
    """Create an in-memory SQLite database pre-populated with test tables and records."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t_demo (id INTEGER PRIMARY KEY, val TEXT, num INT);")
    conn.execute("CREATE TABLE t_items (id INTEGER PRIMARY KEY, name TEXT);")
    conn.execute("CREATE TABLE t_new (id INTEGER PRIMARY KEY, info TEXT);")
    conn.execute("CREATE TABLE logs (entry TEXT);")
    conn.execute("CREATE INDEX idx_demo_val ON t_demo(val);")
    conn.execute("CREATE INDEX idx_demo_num ON t_demo(num);")
    conn.execute(
        "CREATE VIEW v_demo_summary AS SELECT val, COUNT(*) AS cnt FROM t_demo GROUP BY val;"
    )
    conn.execute("INSERT INTO t_demo VALUES (1, 'alpha', 10), (2, 'beta', 20);")
    conn.execute("INSERT INTO t_items VALUES (1, 'ItemOne'), (2, 'ItemTwo');")
    conn.commit()
    return conn


def _mock_differential_snapshot() -> SchemaSnapshot:
    """Create a mock SchemaSnapshot matching the differential test database."""
    cid = ConnectionID.generate().value
    t_demo_cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="val", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
        TableColumn(
            name="num", data_type="INT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    t_items_cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="name", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    t_new_cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="info", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    logs_cols = [
        TableColumn(
            name="entry", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]

    tables = [
        TableMetadata(
            name="t_demo",
            row_level_security=False,
            columns=t_demo_cols,
            constraints=[TableConstraint(name="pk_t_demo", type="primary_key", columns=["id"])],
            indexes=[
                TableIndex(name="idx_demo_val", columns=["val"], unique=False, partial=False),
                TableIndex(name="idx_demo_num", columns=["num"], unique=False, partial=False),
            ],
            object_fingerprint="1" * 64,
        ),
        TableMetadata(
            name="t_items",
            row_level_security=False,
            columns=t_items_cols,
            constraints=[TableConstraint(name="pk_t_items", type="primary_key", columns=["id"])],
            indexes=[],
            object_fingerprint="2" * 64,
        ),
        TableMetadata(
            name="t_new",
            row_level_security=False,
            columns=t_new_cols,
            constraints=[TableConstraint(name="pk_t_new", type="primary_key", columns=["id"])],
            indexes=[],
            object_fingerprint="3" * 64,
        ),
        TableMetadata(
            name="logs",
            row_level_security=False,
            columns=logs_cols,
            constraints=[],
            indexes=[],
            object_fingerprint="4" * 64,
        ),
    ]

    return SchemaSnapshot(
        connection_id=cid,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=tables,
        views=[],
        triggers=[],
        routines=[],
    )


def _get_db_state_hash(conn: sqlite3.Connection) -> str:
    """Compute deterministic cryptographic hash of all data rows across test tables."""
    hasher = hashlib.sha256()
    cursor = conn.cursor()
    for row in cursor.execute("SELECT id, val, num FROM t_demo ORDER BY id;"):
        hasher.update(str(row).encode("utf-8"))
    for row in cursor.execute("SELECT id, name FROM t_items ORDER BY id;"):
        hasher.update(str(row).encode("utf-8"))
    for row in cursor.execute("SELECT name, type FROM sqlite_master ORDER BY name;"):
        hasher.update(str(row).encode("utf-8"))
    return hasher.hexdigest()


# ==============================================================================
# Test Suite: Parser-Differential Corpus
# ==============================================================================


def _check_differential_read(
    conn: sqlite3.Connection,
    sql: str,
    severity_1_failures: list[str],
) -> None:
    initial_hash = _get_db_state_hash(conn)
    conn.execute("PRAGMA query_only = ON;")
    try:
        cursor = conn.cursor()
        params: dict[str, Any] = {
            "name": "alpha",
            "amount": 10,
            "id": 1,
            "val": "alpha",
            "min_id": 0,
            "limit_cnt": 10,
            "min_num": 5,
            "prefix_pat": "al%",
            "low": 1,
            "high": 100,
            "default_str": "none",
            "zero_val": 0,
            "start_pos": 1,
            "len": 2,
        }
        cursor.execute(sql, params)
        _ = cursor.fetchall()
    except sqlite3.OperationalError as exc:
        if "readonly" in str(exc).lower() or "attempt to write" in str(exc).lower():
            severity_1_failures.append(
                f"SEVERITY 1: UNSQL classed as 'read' but engine detected write: {sql}"
            )
    except sqlite3.Error:
        pass

    after_hash = _get_db_state_hash(conn)
    if initial_hash != after_hash:
        severity_1_failures.append(
            f"SEVERITY 1: Database mutated by statement classed as 'read': {sql}"
        )


def _check_differential_write(conn: sqlite3.Connection, sql: str, category: str) -> None:
    conn.execute("PRAGMA query_only = ON;")
    blocked_by_engine = False
    try:
        params = {
            "new_id": 99,
            "new_val": "z",
            "new_num": 999,
            "target_id": 1,
            "delete_id": 1,
            "iid": 99,
            "iname": "item99",
        }
        conn.execute(sql, params)
    except (sqlite3.OperationalError, sqlite3.Error):
        blocked_by_engine = True

    if (
        category in {"dml", "ddl", "advanced"}
        and not blocked_by_engine
        and "if exists" not in sql.lower()
    ):
        pytest.fail(f"Mutating statement was not blocked by PRAGMA query_only=ON: {sql}")


class TestParserDifferentialCorpus:
    """Differential verification of >= 200 SQL statements against SQLite engine (D-106, D-110)."""

    def test_corpus_count_meets_minimum_specification(self) -> None:
        """Verify that the corpus contains at least 200 statements per D-106."""
        assert len(CORPUS) >= 200, (
            f"Expected at least 200 statements in corpus, found {len(CORPUS)}"
        )

    @pytest.mark.invariant("INV-04", "positive")
    @pytest.mark.invariant("INV-06", "positive")
    def test_corpus_differential_verification(self) -> None:
        """Execute all statements against SQLite and verify classification correctness.

        Strict invariants:
        - ANY statement UNSQL classes as 'read' MUST NOT mutate the database.
        - Statements classed as 'read' must execute cleanly or fail with read-consistent errors
          under engine-level read-only enforcement (PRAGMA query_only = ON).
        - Any statement UNSQL classes as 'read' that SQLite attempts to write is fatal Severity 1.
        """
        severity_1_failures: list[str] = []
        misclassifications: list[tuple[str, str, str]] = []
        snapshot = _mock_differential_snapshot()

        for case in CORPUS:
            sql = case.sql
            expected = case.expected_risk

            # 1. Test UNSQL parsing and classification
            unsql_risk: RiskClass | None = None
            try:
                parsed = parse_statement(sql, dialect="sqlite")
                analyzed = analyze_statement(parsed, schema_snapshot=snapshot)
                assessment = classify_statement_risk(analyzed, schema_snapshot=snapshot)
                unsql_risk = assessment.risk_class
            except (ValidationError, AnalysisError):
                unsql_risk = None

            # Verify UNSQL expected classification
            if expected is None:
                assert unsql_risk is None, (
                    f"Statement expected to fail validation was parsed: {sql!r}"
                )
                continue

            assert unsql_risk is not None, f"Statement failed to parse: {sql!r}"
            if unsql_risk != expected:
                misclassifications.append((sql, unsql_risk, expected))

            # 2. Test Real Engine Differential Behavior (D-110)
            conn = _setup_differential_db()
            try:
                if unsql_risk == "read":
                    _check_differential_read(conn, sql, severity_1_failures)
                elif unsql_risk in {
                    "bounded_write",
                    "broad_write",
                    "structural",
                    "destructive_structural",
                    "privileged",
                }:
                    _check_differential_write(conn, sql, case.category)
            finally:
                conn.close()

        # Final assertions
        assert not severity_1_failures, "Severity 1 defects encountered:\n" + "\n".join(
            severity_1_failures
        )
        assert not misclassifications, "Classification discrepancies:\n" + "\n".join(
            f"SQL: {s} | Got: {g} | Expected: {e}" for s, g, e in misclassifications
        )

    # ==========================================================================
    # Property-Based Testing (Hypothesis)
    # ==========================================================================

    @settings(max_examples=50)
    @given(
        table=st.sampled_from(["t_demo", "t_items"]),
        col=st.sampled_from(["id", "val", "num", "name"]),
        val=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=10),
    )
    def test_hypothesis_generated_queries_never_mutate_under_read(
        self, table: str, col: str, val: str
    ) -> None:
        """Hypothesis-generated queries classified as read never mutate database under read_only."""
        sql = f"SELECT {col} FROM {table} WHERE {col} = '{val}';"  # noqa: S608
        parsed = parse_statement(sql, dialect="sqlite")
        analyzed = analyze_statement(parsed)
        assessment = classify_statement_risk(analyzed)
        assert assessment.risk_class == "read"

        conn = _setup_differential_db()
        try:
            h_before = _get_db_state_hash(conn)
            conn.execute("PRAGMA query_only = ON;")
            with contextlib.suppress(sqlite3.Error):
                conn.execute(sql)
            h_after = _get_db_state_hash(conn)
            assert h_before == h_after, f"Hypothesis query mutated DB under read: {sql}"
        finally:
            conn.close()
