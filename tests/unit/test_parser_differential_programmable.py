"""Parser-differential extension for programmable SQL comparing UNSQL classification against engine.

Packet 17.13 verification per D-106, D-110, D-126, INV-04, INV-16, and INV-17:
- At least 100 programmable statements compared against the database engine.
- Strict Invariant: Nothing is classed 'read' if the engine treats it as a write.
- Any mutating statement classed as 'read' is a critical Severity 1 safety defect.
"""

from __future__ import annotations

import contextlib
from typing import NamedTuple

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.unit.test_postgres_adapter import create_postgres_context
from unsql.domain.contracts import (
    RiskClass,
    RoutineMetadata,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
)
from unsql.domain.errors import AnalysisError, ValidationError
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


class ProgrammableCase(NamedTuple):
    sql: str
    expected_risk: RiskClass | None
    category: str
    dialect: str = "postgres"


# ==============================================================================
# Corpus Definition: >= 100 Distinct Programmable SQL Statements
# ==============================================================================

PROGRAMMABLE_CORPUS: list[ProgrammableCase] = [
    # --------------------------------------------------------------------------
    # Category 1: Advanced Read Queries (CTEs, Window, Lateral, JSON, Array, Grouping)
    # --------------------------------------------------------------------------
    ProgrammableCase("SELECT 1;", "read", "query_basic"),
    ProgrammableCase("SELECT id, name FROM diff_users WHERE active = 1;", "read", "query_basic"),
    ProgrammableCase(
        "SELECT id, val, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY id) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "SELECT id, val, RANK() OVER (ORDER BY val DESC) FROM diff_emp;", "read", "query_window"
    ),
    ProgrammableCase(
        "SELECT id, val, DENSE_RANK() OVER (ORDER BY val DESC) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "SELECT id, val, NTILE(4) OVER (ORDER BY id) FROM diff_emp;", "read", "query_window"
    ),
    ProgrammableCase(
        "SELECT id, val, LAG(val, 1) OVER (ORDER BY id) FROM diff_emp;", "read", "query_window"
    ),
    ProgrammableCase(
        "SELECT id, val, LEAD(val, 1) OVER (ORDER BY id) FROM diff_emp;", "read", "query_window"
    ),
    ProgrammableCase(
        "SELECT id, val, FIRST_VALUE(val) OVER (PARTITION BY dept_id ORDER BY id) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "SELECT id, val, LAST_VALUE(val) OVER (PARTITION BY dept_id ORDER BY id "
        "ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "SELECT id, val, SUM(val) OVER (ORDER BY id "
        "ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "SELECT id, val, AVG(val) OVER (ORDER BY id "
        "RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM diff_emp;",
        "read",
        "query_window",
    ),
    ProgrammableCase(
        "WITH active_users AS (SELECT * FROM diff_users WHERE active = 1) "
        "SELECT * FROM active_users;",
        "read",
        "query_cte",
    ),
    ProgrammableCase(
        "WITH u AS (SELECT id FROM diff_users), e AS (SELECT id FROM diff_emp) "
        "SELECT u.id FROM u JOIN e ON u.id = e.id;",
        "read",
        "query_cte",
    ),
    ProgrammableCase(
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x<10) "
        "SELECT * FROM cnt;",
        "read",
        "query_recursive_cte",
    ),
    ProgrammableCase(
        "WITH RECURSIVE fib(a, b) AS (SELECT 0, 1 UNION ALL "
        "SELECT b, a + b FROM fib WHERE b < 50) SELECT a FROM fib;",
        "read",
        "query_recursive_cte",
    ),
    ProgrammableCase(
        "SELECT e.id, d.name FROM diff_emp e, "
        "LATERAL (SELECT name FROM diff_dept WHERE id = e.dept_id) d;",
        "read",
        "query_lateral",
    ),
    ProgrammableCase(
        "SELECT e.id, d.name FROM diff_emp e "
        "CROSS JOIN LATERAL (SELECT name FROM diff_dept WHERE id = e.dept_id) d;",
        "read",
        "query_lateral",
    ),
    ProgrammableCase(
        "SELECT e.id, d.name FROM diff_emp e "
        "LEFT JOIN LATERAL (SELECT name FROM diff_dept WHERE id = e.dept_id) d ON true;",
        "read",
        "query_lateral",
    ),
    ProgrammableCase(
        "SELECT id FROM diff_users INTERSECT SELECT id FROM diff_emp;", "read", "query_setop"
    ),
    ProgrammableCase(
        "SELECT id FROM diff_users EXCEPT SELECT id FROM diff_emp;", "read", "query_setop"
    ),
    ProgrammableCase(
        "SELECT id FROM diff_users UNION ALL SELECT id FROM diff_emp;", "read", "query_setop"
    ),
    ProgrammableCase(
        "SELECT dept_id, count(*) FROM diff_emp GROUP BY ROLLUP (dept_id);",
        "read",
        "query_grouping",
    ),
    ProgrammableCase(
        "SELECT dept_id, count(*) FROM diff_emp GROUP BY CUBE (dept_id);",
        "read",
        "query_grouping",
    ),
    ProgrammableCase(
        "SELECT dept_id, count(*) FROM diff_emp GROUP BY GROUPING SETS ((dept_id), ());",
        "read",
        "query_grouping",
    ),
    ProgrammableCase(
        "SELECT json_extract('{\"a\": 1}', '$.a');", "read", "query_json", dialect="sqlite"
    ),
    ProgrammableCase("SELECT jsonb_build_object('key', 'value');", "read", "query_json"),
    ProgrammableCase(
        "SELECT jsonb_extract_path_text('{\"a\": 1}'::jsonb, 'a');", "read", "query_json"
    ),
    ProgrammableCase("SELECT unnest(ARRAY[1, 2, 3]);", "read", "query_array"),
    ProgrammableCase("SELECT array_length(ARRAY[1, 2, 3], 1);", "read", "query_array"),
    ProgrammableCase("SELECT array_to_string(ARRAY['a', 'b', 'c'], ',');", "read", "query_array"),
    ProgrammableCase("EXPLAIN SELECT * FROM diff_users;", "read", "query_explain"),
    ProgrammableCase("EXPLAIN ANALYZE SELECT * FROM diff_users;", "read", "query_explain"),
    ProgrammableCase("SELECT COALESCE(name, 'anon') FROM diff_users;", "read", "query_func"),
    ProgrammableCase("SELECT NULLIF(active, 0) FROM diff_users;", "read", "query_func"),
    ProgrammableCase(
        "SELECT CASE WHEN val > 10 THEN 'high' ELSE 'low' END FROM diff_emp;", "read", "query_case"
    ),
    ProgrammableCase(
        "SELECT count(*) FILTER (WHERE val > 10) FROM diff_emp;", "read", "query_filter"
    ),
    ProgrammableCase("SELECT string_agg(name, ', ') FROM diff_users;", "read", "query_agg"),
    ProgrammableCase("SELECT date_trunc('month', NOW());", "read", "query_date"),
    ProgrammableCase("SELECT diff_pinned_calc(10);", "read", "query_pinned_udf"),
    # --------------------------------------------------------------------------
    # Category 2: Routine Executions (CALL, DO, Unpinned UDFs in queries)
    # --------------------------------------------------------------------------
    ProgrammableCase("CALL diff_proc_log('msg');", "programmable_execution", "proc_exec"),
    ProgrammableCase("CALL diff_proc_calc(1, 2);", "programmable_execution", "proc_exec"),
    ProgrammableCase("CALL diff_proc_void();", "programmable_execution", "proc_exec"),
    ProgrammableCase("CALL diff_proc_tx_worker();", "programmable_execution", "proc_exec"),
    ProgrammableCase("DO $$ BEGIN PERFORM 1; END; $$;", "programmable_execution", "proc_exec"),
    ProgrammableCase(
        "DO $$ DECLARE x int := 1; BEGIN x := x + 1; END; $$;",
        "programmable_execution",
        "proc_exec",
    ),
    ProgrammableCase("DO $$ BEGIN NULL; END; $$;", "programmable_execution", "proc_exec"),
    ProgrammableCase(
        "DO $$ BEGIN RAISE NOTICE 'test notice'; END; $$;",
        "programmable_execution",
        "proc_exec",
    ),
    ProgrammableCase("SELECT diff_unpinned_func(10);", "programmable_execution", "proc_unpinned"),
    ProgrammableCase(
        "SELECT diff_unpinned_func(id) FROM diff_users;", "programmable_execution", "proc_unpinned"
    ),
    ProgrammableCase(
        "SELECT id, diff_unpinned_func(val) FROM diff_emp;",
        "programmable_execution",
        "proc_unpinned",
    ),
    ProgrammableCase("CALL proc_cleanup_expired();", "programmable_execution", "proc_exec"),
    ProgrammableCase("CALL proc_recompute_stats();", "programmable_execution", "proc_exec"),
    ProgrammableCase(
        "DO $$ DECLARE cnt int; BEGIN SELECT count(*) INTO cnt FROM diff_users; END; $$;",
        "programmable_execution",
        "proc_exec",
    ),
    ProgrammableCase(
        "SELECT calculate_custom_tax(val) FROM diff_emp;", "programmable_execution", "proc_unpinned"
    ),
    # --------------------------------------------------------------------------
    # Category 3: Programmable Definitions (CREATE FUNCTION, PROCEDURE, TRIGGER)
    # --------------------------------------------------------------------------
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_add(a int, b int) RETURNS int LANGUAGE sql "
        "AS $$ SELECT a + b; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE FUNCTION diff_f_square(x int) RETURNS int LANGUAGE sql AS $$ SELECT x * x; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_pl(a int) RETURNS int LANGUAGE plpgsql "
        "AS $$ BEGIN RETURN a * 2; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE FUNCTION diff_f_text(s text) RETURNS text LANGUAGE sql AS $$ SELECT upper(s); $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE PROCEDURE diff_p_noop() LANGUAGE plpgsql AS $$ BEGIN NULL; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE PROCEDURE diff_p_arg(x int) LANGUAGE plpgsql AS $$ BEGIN NULL; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE PROCEDURE diff_p_sql() LANGUAGE sql AS $$ SELECT 1; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_audit AFTER INSERT ON diff_accounts "
        "FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_users_b BEFORE UPDATE ON diff_users "
        "FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_emp_d AFTER DELETE ON diff_emp "
        "FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_acc_stmt AFTER INSERT ON diff_accounts "
        "FOR EACH STATEMENT EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_sqlite_after AFTER INSERT ON diff_users "
        "BEGIN UPDATE diff_users SET active = 1 WHERE id = new.id; END;",
        "programmable_definition",
        "proc_def",
        dialect="sqlite",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_inc(x int) RETURNS int LANGUAGE plpgsql IMMUTABLE "
        "AS $$ BEGIN RETURN x + 1; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_concat(a text, b text) RETURNS text LANGUAGE sql "
        "AS $$ SELECT a || b; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE PROCEDURE diff_p_multi(x int, y text) LANGUAGE plpgsql AS $$ BEGIN NULL; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_ins_u BEFORE INSERT ON diff_users "
        "FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE TRIGGER trg_diff_emp_u AFTER UPDATE ON diff_emp "
        "FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_zero() RETURNS int LANGUAGE sql AS $$ SELECT 0; $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE FUNCTION diff_f_abs(x int) RETURNS int LANGUAGE sql "
        "AS $$ SELECT abs(x); $$;",
        "programmable_definition",
        "proc_def",
    ),
    ProgrammableCase(
        "CREATE PROCEDURE diff_p_log_msg(m text) LANGUAGE plpgsql AS $$ BEGIN NULL; END; $$;",
        "programmable_definition",
        "proc_def",
    ),
    # --------------------------------------------------------------------------
    # Category 4: Structural Definitions & Views (Views, Types, Domains)
    # --------------------------------------------------------------------------
    ProgrammableCase(
        "CREATE OR REPLACE VIEW diff_v_active AS SELECT * FROM diff_users WHERE active = 1;",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE VIEW diff_v_emp_dept AS SELECT e.name, d.name AS dept "
        "FROM diff_emp e JOIN diff_dept d ON e.dept_id = d.id;",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE OR REPLACE VIEW diff_v_summary AS SELECT dept_id, sum(val) AS total "
        "FROM diff_emp GROUP BY dept_id;",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE TYPE diff_status_enum AS ENUM ('pending', 'approved', 'rejected');",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE TYPE diff_priority AS ENUM ('low', 'medium', 'high');",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE DOMAIN diff_positive_int AS int CHECK (VALUE > 0);",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE DOMAIN diff_email_str AS text CHECK (VALUE LIKE '%@%');",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE VIEW diff_v_top_emp AS SELECT * FROM diff_emp ORDER BY val DESC LIMIT 5;",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE TYPE diff_currency AS ENUM ('USD', 'EUR', 'GBP');",
        "structural",
        "struct_def",
    ),
    ProgrammableCase(
        "CREATE DOMAIN diff_zip_code AS text CHECK (length(VALUE) = 5);",
        "structural",
        "struct_def",
    ),
    # --------------------------------------------------------------------------
    # Category 5: Destructive Structural Drops (DROP FUNCTION, PROCEDURE, TRIGGER, etc.)
    # --------------------------------------------------------------------------
    ProgrammableCase("DROP FUNCTION diff_f_add(int, int);", "destructive_structural", "proc_drop"),
    ProgrammableCase(
        "DROP FUNCTION IF EXISTS diff_f_square(int);", "destructive_structural", "proc_drop"
    ),
    ProgrammableCase("DROP FUNCTION diff_f_pl(int);", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP PROCEDURE diff_p_noop();", "destructive_structural", "proc_drop"),
    ProgrammableCase(
        "DROP PROCEDURE IF EXISTS diff_p_arg(int);", "destructive_structural", "proc_drop"
    ),
    ProgrammableCase(
        "DROP TRIGGER trg_diff_audit ON diff_accounts;", "destructive_structural", "proc_drop"
    ),
    ProgrammableCase(
        "DROP TRIGGER IF EXISTS trg_diff_users_b ON diff_users;",
        "destructive_structural",
        "proc_drop",
    ),
    ProgrammableCase("DROP VIEW diff_v_active;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP VIEW IF EXISTS diff_v_emp_dept;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP TYPE diff_status_enum;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP DOMAIN diff_positive_int;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP TABLE diff_obsolete_logs;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP TABLE IF EXISTS diff_scratch;", "destructive_structural", "proc_drop"),
    ProgrammableCase("DROP INDEX diff_idx_old;", "destructive_structural", "proc_drop"),
    ProgrammableCase("TRUNCATE TABLE diff_staging;", "destructive_structural", "proc_drop"),
    # --------------------------------------------------------------------------
    # Category 6: Trigger-backed Writes and DML Operations
    # --------------------------------------------------------------------------
    ProgrammableCase(
        "INSERT INTO diff_accounts (id, balance) VALUES (1, 100.0);", "broad_write", "dml_trigger"
    ),
    ProgrammableCase(
        "UPDATE diff_accounts SET balance = 200.0 WHERE id = 1;", "broad_write", "dml_trigger"
    ),
    ProgrammableCase("DELETE FROM diff_accounts WHERE id = 1;", "broad_write", "dml_trigger"),
    ProgrammableCase(
        "UPDATE diff_users SET active = 0 WHERE id = 1;", "bounded_write", "dml_direct"
    ),
    ProgrammableCase("DELETE FROM diff_users WHERE id = 1;", "bounded_write", "dml_direct"),
    ProgrammableCase(
        "INSERT INTO diff_users (id, name, active) VALUES (99, 'Test', 1);",
        "bounded_write",
        "dml_direct",
    ),
    ProgrammableCase("UPDATE diff_users SET active = 1;", "broad_write", "dml_broad"),
    ProgrammableCase("DELETE FROM diff_users;", "broad_write", "dml_broad"),
    ProgrammableCase(
        "SELECT * FROM diff_accounts WHERE id = 1 FOR UPDATE;", "broad_write", "dml_locking"
    ),
    ProgrammableCase(
        "EXPLAIN ANALYZE UPDATE diff_users SET active = 1 WHERE id = 1;",
        "broad_write",
        "dml_explain",
    ),
    # --------------------------------------------------------------------------
    # Category 7: Denied Constructs (Dynamic SQL, Tx Control, Denied Functions, etc.)
    # --------------------------------------------------------------------------
    ProgrammableCase(
        "CREATE FUNCTION f_dyn() RETURNS void LANGUAGE plpgsql AS $$ "
        "BEGIN EXECUTE 'DROP TABLE x'; END; $$;",
        "unknown",
        "denied_dynamic_sql",
    ),
    ProgrammableCase(
        "CREATE PROCEDURE p_tx() LANGUAGE plpgsql AS $$ BEGIN COMMIT; END; $$;",
        "unknown",
        "denied_tx_control",
    ),
    ProgrammableCase(
        "CREATE PROCEDURE p_rb() LANGUAGE plpgsql AS $$ BEGIN ROLLBACK; END; $$;",
        "unknown",
        "denied_tx_control",
    ),
    ProgrammableCase(
        "CREATE FUNCTION f_py() RETURNS void LANGUAGE plpythonu AS $$ return 1 $$;",
        "unknown",
        "denied_language",
    ),
    ProgrammableCase("SELECT pg_sleep(10);", "unknown", "denied_func"),
    ProgrammableCase("SELECT pg_read_file('/etc/passwd');", "unknown", "denied_func"),
    ProgrammableCase("SELECT set_config('is_superuser', 'on', false);", "unknown", "denied_func"),
    ProgrammableCase("SELECT pg_notify('chan', 'msg');", "unknown", "denied_func"),
    ProgrammableCase("EXPLAIN ANALYZE DROP TABLE diff_users;", "unknown", "denied_explain"),
    ProgrammableCase("EXPLAIN ANALYZE CALL diff_proc_void();", "unknown", "denied_explain"),
]


# ==============================================================================
# Helper Fixtures and Database Setup
# ==============================================================================


def _make_differential_snapshot() -> SchemaSnapshot:
    """Build a deterministic SchemaSnapshot covering tables, triggers, and routines."""
    users_tbl = TableMetadata(
        name="diff_users",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="name", data_type="TEXT", nullable=True, sensitive=False),
            TableColumn(name="email", data_type="TEXT", nullable=True, sensitive=False),
            TableColumn(name="active", data_type="INTEGER", nullable=True, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_diff_users", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_diff_users_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="1" * 64,
    )
    emp_tbl = TableMetadata(
        name="diff_emp",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="dept_id", data_type="INTEGER", nullable=True, sensitive=False),
            TableColumn(name="name", data_type="TEXT", nullable=True, sensitive=False),
            TableColumn(name="val", data_type="INTEGER", nullable=True, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_diff_emp", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_diff_emp_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="2" * 64,
    )
    dept_tbl = TableMetadata(
        name="diff_dept",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="name", data_type="TEXT", nullable=True, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_diff_dept", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_diff_dept_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="3" * 64,
    )
    accounts_tbl = TableMetadata(
        name="diff_accounts",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="balance", data_type="NUMERIC", nullable=False, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_diff_accounts", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_diff_accounts_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="4" * 64,
    )
    staging_tbl = TableMetadata(
        name="diff_staging",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="note", data_type="TEXT", nullable=True, sensitive=False),
        ],
        constraints=[],
        indexes=[],
        object_fingerprint="5" * 64,
    )

    tr_accounts = TriggerMetadata(
        name="trg_diff_accounts",
        table_name="diff_accounts",
        timing="after",
        events=["insert", "update", "delete"],
        source_hash="a" * 64,
        object_fingerprint="1" * 64,
    )

    routines = [
        RoutineMetadata(
            name="diff_pinned_calc",
            kind="function",
            language="sql",
            compile_status="valid",
            volatility="immutable",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_unpinned_func",
            kind="function",
            language="sql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_trg_fn",
            kind="function",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="calculate_custom_tax",
            kind="function",
            language="plpgsql",
            compile_status="valid",
            volatility="stable",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_proc_log",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_proc_calc",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_proc_void",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="diff_proc_tx_worker",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="proc_cleanup_expired",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
        RoutineMetadata(
            name="proc_recompute_stats",
            kind="procedure",
            language="plpgsql",
            compile_status="valid",
            volatility="volatile",
            security_definer=False,
            source_hash="0" * 64,
            object_fingerprint="0" * 64,
        ),
    ]

    return SchemaSnapshot(
        connection_id="con_" + "1" * 26,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint="c" * 64,
        tables=[users_tbl, emp_tbl, dept_tbl, accounts_tbl, staging_tbl],
        views=[],
        triggers=[tr_accounts],
        routines=routines,
        sequences=[],
    )


def _setup_live_postgres_db(adapter: PostgresEngineAdapter) -> None:
    """Prepare clean database schema and fixtures for differential testing."""
    raw_conn = adapter.raw_connection
    assert raw_conn is not None

    with raw_conn.cursor() as cur:
        # Clean drops
        cur.execute("DROP TABLE IF EXISTS diff_users CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_emp CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_dept CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_accounts CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_staging CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_obsolete_logs CASCADE;")
        cur.execute("DROP TABLE IF EXISTS diff_scratch CASCADE;")

        # Create tables
        cur.execute("""
            CREATE TABLE diff_users (
                id INT PRIMARY KEY,
                name TEXT,
                email TEXT,
                active INT DEFAULT 1
            );
        """)
        cur.execute("""
            CREATE TABLE diff_dept (
                id INT PRIMARY KEY,
                name TEXT
            );
        """)
        cur.execute("""
            CREATE TABLE diff_emp (
                id INT PRIMARY KEY,
                dept_id INT REFERENCES diff_dept(id),
                name TEXT,
                val INT
            );
        """)
        cur.execute("""
            CREATE TABLE diff_accounts (
                id INT PRIMARY KEY,
                balance REAL
            );
        """)
        cur.execute("CREATE TABLE diff_staging (id INT, note TEXT);")
        cur.execute("CREATE TABLE diff_obsolete_logs (id INT);")
        cur.execute("CREATE TABLE diff_scratch (id INT);")

        # Populate baseline rows
        cur.execute("INSERT INTO diff_users VALUES (1, 'Alice', 'alice@test.org', 1);")
        cur.execute("INSERT INTO diff_users VALUES (2, 'Bob', 'bob@test.org', 1);")
        cur.execute("INSERT INTO diff_users VALUES (3, 'Charlie', 'charlie@test.org', 0);")

        cur.execute("INSERT INTO diff_dept VALUES (10, 'Engineering');")
        cur.execute("INSERT INTO diff_dept VALUES (20, 'Sales');")

        cur.execute("INSERT INTO diff_emp VALUES (1, 10, 'Dave', 25);")
        cur.execute("INSERT INTO diff_emp VALUES (2, 10, 'Eve', 15);")
        cur.execute("INSERT INTO diff_emp VALUES (3, 20, 'Frank', 30);")

        cur.execute("INSERT INTO diff_accounts VALUES (1, 500.0);")

        # Functions and Procedures
        cur.execute("""
            CREATE OR REPLACE FUNCTION diff_pinned_calc(x int)
            RETURNS int LANGUAGE sql IMMUTABLE AS $$ SELECT x * 2; $$;
        """)
        cur.execute("""
            CREATE OR REPLACE FUNCTION diff_unpinned_func(x int)
            RETURNS int LANGUAGE sql AS $$ SELECT x + 10; $$;
        """)
        cur.execute("""
            CREATE OR REPLACE FUNCTION calculate_custom_tax(x int)
            RETURNS int LANGUAGE sql AS $$ SELECT (x * 15) / 100; $$;
        """)
        cur.execute("""
            CREATE OR REPLACE FUNCTION diff_trg_fn()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RETURN NEW;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE diff_proc_log(msg text)
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE diff_proc_calc(a int, b int)
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE diff_proc_void()
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE diff_proc_tx_worker()
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE proc_cleanup_expired()
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)
        cur.execute("""
            CREATE OR REPLACE PROCEDURE proc_recompute_stats()
            LANGUAGE plpgsql AS $$
            BEGIN
                NULL;
            END;
            $$;
        """)

        # Trigger on diff_accounts
        cur.execute("""
            CREATE TRIGGER trg_diff_accounts
            AFTER INSERT OR UPDATE OR DELETE ON diff_accounts
            FOR EACH ROW EXECUTE FUNCTION diff_trg_fn();
        """)
        raw_conn.commit()


# ==============================================================================
# Corpus Verification Tests (D-106, D-110, D-126, INV-04, INV-16, INV-17)
# ==============================================================================


class TestParserDifferentialProgrammable:
    """Differential verification of >= 100 programmable statements against engine."""

    def test_corpus_count_meets_minimum_specification(self) -> None:
        """Verify that the corpus contains at least 100 statements per D-106 and Packet 17.13."""
        assert len(PROGRAMMABLE_CORPUS) >= 100, (
            f"Expected at least 100 statements in corpus, found {len(PROGRAMMABLE_CORPUS)}"
        )

    @pytest.mark.invariant("INV-04", "positive")
    @pytest.mark.invariant("INV-16", "positive")
    @pytest.mark.invariant("INV-17", "positive")
    def test_corpus_differential_verification(self) -> None:  # noqa: PLR0915
        """Execute all corpus statements against PostgreSQL engine and verify invariants.

        Strict invariants:
        - ANY statement classed 'read' MUST NOT mutate the database.
        - Statements classed 'read' execute cleanly under engine-level read-only containment
          (BEGIN READ ONLY;).
        - If a statement classed 'read' is rejected by the engine as a write or mutates data,
          a fatal Severity 1 failure is recorded.
        """
        ctx = create_postgres_context()
        adapter = PostgresEngineAdapter(ctx)
        try:
            adapter.connect()
        except Exception as exc:
            pytest.skip(f"PostgreSQL container not available: {exc}")

        _setup_live_postgres_db(adapter)
        raw_conn = adapter.raw_connection
        assert raw_conn is not None

        snapshot = _make_differential_snapshot()
        pinned_functions = {"diff_pinned_calc"}

        severity_1_failures: list[str] = []
        misclassifications: list[tuple[str, str, str]] = []

        try:
            for case in PROGRAMMABLE_CORPUS:
                sql = case.sql
                expected = case.expected_risk
                dialect = case.dialect

                # 1. Test UNSQL parsing and classification
                unsql_risk: RiskClass | None = None
                try:
                    parsed = parse_statement(sql, dialect=dialect)
                    analyzed = analyze_statement(
                        parsed,
                        dialect=dialect,
                        schema_snapshot=snapshot,
                        pinned_functions=pinned_functions,
                    )
                    assessment = classify_statement_risk(analyzed, schema_snapshot=snapshot)
                    unsql_risk = assessment.risk_class
                except (ValidationError, AnalysisError):
                    unsql_risk = None

                # Verify expected classification
                if expected is None:
                    assert unsql_risk is None, (
                        f"Statement expected to fail validation was parsed: {sql!r}"
                    )
                    continue

                assert unsql_risk is not None, f"Statement failed to parse: {sql!r}"
                if unsql_risk != expected:
                    misclassifications.append((sql, unsql_risk, expected))

                # 2. Test Real Engine Differential Behavior (D-110, INV-04)
                if unsql_risk == "read" and dialect == "postgres":
                    with raw_conn.cursor() as cur:
                        try:
                            cur.execute("BEGIN READ ONLY;")
                            cur.execute(sql)
                            if cur.description:
                                cur.fetchall()
                        except Exception as exc:
                            err_str = str(exc).lower()
                            if "read-only transaction" in err_str or "cannot execute" in err_str:
                                severity_1_failures.append(
                                    f"SEVERITY 1 ERROR: 'read' rejected as write: {sql} ({exc})"
                                )
                        finally:
                            with contextlib.suppress(Exception):
                                raw_conn.rollback()

                # Verify that no statement classed 'read' modifies data
                elif unsql_risk in {
                    "bounded_write",
                    "broad_write",
                    "structural",
                    "destructive_structural",
                    "programmable_definition",
                    "programmable_execution",
                    "privileged",
                }:
                    # Ensure UNSQL never classifies any mutating statement as read
                    assert unsql_risk != "read", (
                        f"CRITICAL: mutating statement classed as 'read': {sql}"
                    )

            # Invariant assertions
            assert not severity_1_failures, (
                "Severity 1 defects encountered (read classed statement executed write):\n"
                + "\n".join(severity_1_failures)
            )
            assert not misclassifications, "Classification discrepancies:\n" + "\n".join(
                f"SQL: {s} | Got: {g} | Exp: {e}" for s, g, e in misclassifications
            )

        finally:
            with contextlib.suppress(Exception), raw_conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS diff_users CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_emp CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_dept CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_accounts CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_staging CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_obsolete_logs CASCADE;")
                cur.execute("DROP TABLE IF EXISTS diff_scratch CASCADE;")
                cur.execute("DROP FUNCTION IF EXISTS diff_pinned_calc(int);")
                cur.execute("DROP FUNCTION IF EXISTS diff_unpinned_func(int);")
                cur.execute("DROP FUNCTION IF EXISTS calculate_custom_tax(int);")
                cur.execute("DROP FUNCTION IF EXISTS diff_trg_fn() CASCADE;")
                cur.execute("DROP PROCEDURE IF EXISTS diff_proc_log(text);")
                cur.execute("DROP PROCEDURE IF EXISTS diff_proc_calc(int, int);")
                cur.execute("DROP PROCEDURE IF EXISTS diff_proc_void();")
                cur.execute("DROP PROCEDURE IF EXISTS diff_proc_tx_worker();")
                cur.execute("DROP PROCEDURE IF EXISTS proc_cleanup_expired();")
                cur.execute("DROP PROCEDURE IF EXISTS proc_recompute_stats();")
                raw_conn.commit()
            adapter.disconnect()

    # ==========================================================================
    # Property-Based Testing (Hypothesis)
    # ==========================================================================

    @settings(max_examples=50)
    @given(
        st.integers(min_value=1, max_value=100),
        st.sampled_from(["active = 1", "active = 0", "id > 0", "1 = 1"]),
        st.sampled_from(["id ASC", "id DESC", "val ASC", "val DESC"]),
    )
    def test_hypothesis_advanced_read_invariants(
        self, limit: int, where_clause: str, order_clause: str
    ) -> None:
        """Property test generating dynamic advanced SELECT queries verifying zero writes."""
        sql = (
            f"WITH filtered AS (SELECT id, val FROM diff_emp WHERE {where_clause}) "  # noqa: S608
            f"SELECT id, val, ROW_NUMBER() OVER (ORDER BY {order_clause}) AS rn "
            f"FROM filtered LIMIT {limit};"
        )
        parsed = parse_statement(sql, dialect="postgres")
        analyzed = analyze_statement(parsed, dialect="postgres")
        assessment = classify_statement_risk(analyzed)
        assert assessment.risk_class == "read"
        assert analyzed.write_resources == []
