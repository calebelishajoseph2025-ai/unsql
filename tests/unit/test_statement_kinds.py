"""Tests for Statement Kinds Matrix (Packet 17.5, D-126, D-78, D-80, D-117, D-121, D-124).

Verifies every row in docs/phase17/statement-kinds.md (SK-01 through SK-64).
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import (
    RoutineMetadata,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
)
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.fixture
def mock_snapshot() -> SchemaSnapshot:
    """Fixture schema snapshot with keys, triggers, foreign keys, and routines."""
    users_tbl = TableMetadata(
        name="users",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="name", data_type="TEXT", nullable=True, sensitive=False),
            TableColumn(name="email", data_type="TEXT", nullable=True, sensitive=False),
            TableColumn(name="active", data_type="INTEGER", nullable=True, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_users", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_users_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="1" * 64,
    )
    orders_tbl = TableMetadata(
        name="orders",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="user_id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="subtotal", data_type="NUMERIC", nullable=True, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_orders", type="primary_key", columns=["id"]),
            TableConstraint(
                name="fk_orders_users",
                type="foreign_key",
                columns=["user_id"],
                referenced_table="users",
                referenced_columns=["id"],
                on_delete="CASCADE",
                on_update="CASCADE",
            ),
        ],
        indexes=[
            TableIndex(name="idx_orders_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="2" * 64,
    )
    accounts_tbl = TableMetadata(
        name="accounts",
        row_level_security=False,
        columns=[
            TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
            TableColumn(name="balance", data_type="NUMERIC", nullable=False, sensitive=False),
        ],
        constraints=[
            TableConstraint(name="pk_accounts", type="primary_key", columns=["id"]),
        ],
        indexes=[
            TableIndex(name="idx_acc_id", columns=["id"], unique=True, partial=False),
        ],
        object_fingerprint="3" * 64,
    )
    tr_audit = TriggerMetadata(
        name="tr_accounts_audit",
        table_name="accounts",
        timing="after",
        events=["update"],
        source_hash="a" * 64,
        object_fingerprint="2" * 64,
    )
    tax_routine = RoutineMetadata(
        name="calculate_tax",
        kind="function",
        language="plpgsql",
        compile_status="valid",
        volatility="stable",
        security_definer=False,
        source_hash="b" * 64,
        object_fingerprint="3" * 64,
    )
    return SchemaSnapshot(
        connection_id="con_" + "1" * 26,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint="c" * 64,
        tables=[users_tbl, orders_tbl, accounts_tbl],
        views=[],
        triggers=[tr_audit],
        routines=[tax_routine],
        sequences=[],
        types=[],
        materialized_views=[],
    )


# --- SK-01 to SK-09: Advanced SELECT queries ---


def test_sk01_basic_select() -> None:
    analyzed = analyze_statement(parse_statement("SELECT id, name FROM users WHERE active = 1;"))
    assert analyzed.risk_class == "read"


def test_sk02_select_window_function() -> None:
    sql = "SELECT id, val, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY id) FROM emp;"
    analyzed = analyze_statement(parse_statement(sql))
    assert analyzed.risk_class == "read"


def test_sk03_select_with_cte() -> None:
    sql = "WITH active_users AS (SELECT * FROM users WHERE active = 1) SELECT * FROM active_users;"
    analyzed = analyze_statement(parse_statement(sql))
    assert analyzed.risk_class == "read"


def test_sk04_select_recursive_cte() -> None:
    sql = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x<10) "
        "SELECT * FROM cnt;"
    )
    analyzed = analyze_statement(parse_statement(sql))
    assert analyzed.risk_class == "read"


def test_sk05_select_lateral_join() -> None:
    sql = (
        "SELECT e.id, d.name FROM employees e, "
        "LATERAL (SELECT name FROM departments WHERE id = e.dept_id) d;"
    )
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "read"


def test_sk06_select_set_operators() -> None:
    analyzed = analyze_statement(parse_statement("SELECT id FROM a INTERSECT SELECT id FROM b;"))
    assert analyzed.risk_class == "read"


def test_sk07_select_grouping_sets_rollup() -> None:
    sql = "SELECT dept_id, count(*) FROM emp GROUP BY ROLLUP (dept_id);"
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "read"


def test_sk08_select_json_builtins() -> None:
    analyzed = analyze_statement(
        parse_statement("SELECT json_extract(doc, '$.name') FROM configs;")
    )
    assert analyzed.risk_class == "read"


def test_sk09_select_array_unnest() -> None:
    analyzed = analyze_statement(
        parse_statement("SELECT unnest(tags) FROM articles;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "read"


# --- SK-10 to SK-14: EXPLAIN variants ---


def test_sk10_explain_select() -> None:
    analyzed = analyze_statement(parse_statement("EXPLAIN SELECT * FROM users;"))
    assert analyzed.risk_class == "read"


def test_sk11_explain_analyze_select() -> None:
    analyzed = analyze_statement(
        parse_statement("EXPLAIN ANALYZE SELECT * FROM users;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "read"


def test_sk12_explain_analyze_dml() -> None:
    sql = "EXPLAIN ANALYZE UPDATE users SET name = 'x' WHERE id = 1;"
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "broad_write"


def test_sk13_explain_analyze_ddl_prohibited() -> None:
    analyzed = analyze_statement(
        parse_statement("EXPLAIN ANALYZE DROP TABLE users;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "unknown"


def test_sk14_explain_analyze_programmable_prohibited() -> None:
    analyzed = analyze_statement(
        parse_statement("EXPLAIN ANALYZE CALL my_proc();", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "unknown"


# --- SK-15 to SK-16: Locking SELECT and SELECT INTO ---


def test_sk15_select_for_update() -> None:
    analyzed = analyze_statement(
        parse_statement("SELECT * FROM accounts WHERE id = 1 FOR UPDATE;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "broad_write"


def test_sk16_select_into() -> None:
    analyzed = analyze_statement(
        parse_statement("SELECT * INTO users_archive FROM users;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "broad_write"


# --- SK-17 to SK-27: Mutating DML ---


def test_sk17_bounded_insert_values(mock_snapshot: SchemaSnapshot) -> None:
    sql = "INSERT INTO users (id, name) VALUES (:id, :name);"
    analyzed = analyze_statement(
        parse_statement(sql),
        parameters={"id": 1, "name": "Alice"},
        schema_snapshot=mock_snapshot,
    )
    assert analyzed.risk_class == "bounded_write"


def test_sk18_insert_select() -> None:
    analyzed = analyze_statement(parse_statement("INSERT INTO log (msg) SELECT error FROM errors;"))
    assert analyzed.risk_class == "broad_write"


def test_sk19_insert_on_conflict() -> None:
    sql = "INSERT INTO users (id, name) VALUES (1, 'Alice') ON CONFLICT (id) DO NOTHING;"
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "broad_write"


def test_sk20_bounded_update_by_primary_key(mock_snapshot: SchemaSnapshot) -> None:
    sql = "UPDATE users SET name = :name WHERE id = :id;"
    analyzed = analyze_statement(
        parse_statement(sql),
        parameters={"name": "Alice", "id": 1},
        schema_snapshot=mock_snapshot,
    )
    assessment = classify_statement_risk(analyzed, schema_snapshot=mock_snapshot)
    assert assessment.risk_class == "bounded_write"
    assert assessment.is_bounded is True


def test_sk21_broad_update_without_predicate() -> None:
    analyzed = analyze_statement(parse_statement("UPDATE users SET active = 0;"))
    assert analyzed.risk_class == "broad_write"


def test_sk22_update_from() -> None:
    sql = (
        "UPDATE accounts a SET balance = a.balance + b.bonus FROM bonuses b WHERE a.id = b.acc_id;"
    )
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "broad_write"


def test_sk23_bounded_delete_by_primary_key(mock_snapshot: SchemaSnapshot) -> None:
    sql = "DELETE FROM users WHERE id = :id;"
    analyzed = analyze_statement(
        parse_statement(sql),
        parameters={"id": 1},
        schema_snapshot=mock_snapshot,
    )
    assessment = classify_statement_risk(analyzed, schema_snapshot=mock_snapshot)
    assert assessment.risk_class == "bounded_write"


def test_sk24_broad_delete_without_predicate() -> None:
    analyzed = analyze_statement(parse_statement("DELETE FROM sessions;"))
    assert analyzed.risk_class == "broad_write"


def test_sk25_delete_using() -> None:
    sql = "DELETE FROM accounts a USING bad_accounts b WHERE a.id = b.id;"
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "broad_write"


def test_sk26_merge_into() -> None:
    sql = (
        "MERGE INTO customer c USING new_customer n ON c.id = n.id "
        "WHEN MATCHED THEN UPDATE SET name = n.name;"
    )
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "broad_write"


def test_sk27_refresh_materialized_view() -> None:
    analyzed = analyze_statement(
        parse_statement("REFRESH MATERIALIZED VIEW monthly_sales;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "broad_write"


# --- SK-28 to SK-43: Structural DDL ---


def test_sk28_create_table() -> None:
    analyzed = analyze_statement(
        parse_statement("CREATE TABLE logs (id INT PRIMARY KEY, msg TEXT);")
    )
    assert analyzed.risk_class == "structural"


def test_sk29_create_temp_table() -> None:
    analyzed = analyze_statement(parse_statement("CREATE TEMP TABLE scratch (k TEXT, v TEXT);"))
    assert analyzed.risk_class == "structural"


def test_sk30_create_index() -> None:
    analyzed = analyze_statement(parse_statement("CREATE INDEX idx_users_email ON users (email);"))
    assert analyzed.risk_class == "structural"


def test_sk31_create_index_concurrently() -> None:
    analyzed = analyze_statement(
        parse_statement(
            "CREATE INDEX CONCURRENTLY idx_audit_time ON audit (ts);", dialect="postgres"
        ),
        dialect="postgres",
    )
    assert analyzed.risk_class == "structural"


def test_sk32_create_view() -> None:
    sql = "CREATE VIEW active_users_v AS SELECT * FROM users WHERE active = 1;"
    analyzed = analyze_statement(parse_statement(sql))
    assert analyzed.risk_class == "structural"


def test_sk33_create_materialized_view() -> None:
    sql = (
        "CREATE MATERIALIZED VIEW sales_summary AS SELECT dept, sum(amt) FROM sales GROUP BY dept;"
    )
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "structural"


def test_sk34_create_sequence() -> None:
    analyzed = analyze_statement(
        parse_statement("CREATE SEQUENCE order_id_seq START 1;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "structural"


def test_sk35_alter_sequence() -> None:
    analyzed = analyze_statement(
        parse_statement("ALTER SEQUENCE order_id_seq RESTART WITH 100;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "structural"


def test_sk36_create_type_domain() -> None:
    analyzed = analyze_statement(
        parse_statement("CREATE TYPE status_enum AS ENUM ('open', 'closed');", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "structural"


def test_sk37_create_schema() -> None:
    analyzed = analyze_statement(
        parse_statement("CREATE SCHEMA reporting;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "structural"


def test_sk38_alter_table_add_column() -> None:
    analyzed = analyze_statement(parse_statement("ALTER TABLE users ADD COLUMN age INT;"))
    assert analyzed.risk_class == "structural"


def test_sk39_alter_table_drop_column() -> None:
    analyzed = analyze_statement(
        parse_statement("ALTER TABLE users DROP COLUMN legacy_field;", dialect="postgres"),
        dialect="postgres",
    )
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "destructive_structural"
    assert assessment.requires_typed_confirmation is True


def test_sk40_alter_table_change_column_type() -> None:
    analyzed = analyze_statement(
        parse_statement("ALTER TABLE users ALTER COLUMN age TYPE BIGINT;", dialect="postgres"),
        dialect="postgres",
    )
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "destructive_structural"
    assert assessment.requires_typed_confirmation is True


def test_sk41_comment_on() -> None:
    analyzed = analyze_statement(
        parse_statement("COMMENT ON TABLE users IS 'Master accounts';", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "structural"


def test_sk42_analyze_reindex() -> None:
    analyzed = analyze_statement(parse_statement("ANALYZE users;"))
    assert analyzed.risk_class == "structural"


def test_sk43_vacuum() -> None:
    analyzed = analyze_statement(parse_statement("VACUUM;"))
    assert analyzed.risk_class == "structural"


# --- SK-44 to SK-49: Destructive & Privileged ---


def test_sk44_drop_table() -> None:
    analyzed = analyze_statement(parse_statement("DROP TABLE old_users;"))
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "destructive_structural"
    assert assessment.requires_typed_confirmation is True


def test_sk45_truncate_table() -> None:
    analyzed = analyze_statement(
        parse_statement("TRUNCATE TABLE session_logs;", dialect="postgres"), dialect="postgres"
    )
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "destructive_structural"
    assert assessment.requires_typed_confirmation is True


def test_sk46_grant_revoke() -> None:
    analyzed = analyze_statement(
        parse_statement("GRANT SELECT ON users TO report_reader;", dialect="postgres"),
        dialect="postgres",
    )
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "privileged"
    assert assessment.requires_typed_confirmation is True


def test_sk47_set_session_var() -> None:
    analyzed = analyze_statement(
        parse_statement("SET search_path = public, custom;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "privileged"


def test_sk48_sqlite_pragma_readonly() -> None:
    analyzed = analyze_statement(
        parse_statement("PRAGMA table_info(users);", dialect="sqlite"), dialect="sqlite"
    )
    assert analyzed.risk_class == "read"


def test_sk49_sqlite_pragma_privileged() -> None:
    analyzed = analyze_statement(
        parse_statement("PRAGMA foreign_keys = OFF;", dialect="sqlite"), dialect="sqlite"
    )
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "privileged"
    assert assessment.requires_typed_confirmation is True


# --- SK-50 to SK-53: Programmable definitions and executions ---


@pytest.mark.invariant("INV-16", "positive")
def test_sk50_create_trigger() -> None:
    sql = (
        "CREATE TRIGGER tr_audit AFTER INSERT ON accounts "
        "BEGIN INSERT INTO audit VALUES (new.id); END;"
    )
    analyzed = analyze_statement(parse_statement(sql))
    assert analyzed.risk_class == "programmable_definition"


def test_sk51_create_function() -> None:
    sql = (
        "CREATE FUNCTION calc(x INT) RETURNS INT AS "
        "$$ BEGIN RETURN x + 1; END; $$ LANGUAGE plpgsql;"
    )
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "programmable_definition"


def test_sk52_call_procedure() -> None:
    analyzed = analyze_statement(
        parse_statement("CALL process_queue(100);", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "programmable_execution"


def test_sk53_do_anonymous_block() -> None:
    analyzed = analyze_statement(
        parse_statement("DO $$ BEGIN PERFORM 1; END; $$;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "programmable_execution"


# --- SK-54 to SK-57: Function resolution & pinning (D-124) ---


def test_sk54_select_unpinned_udf_from_snapshot(mock_snapshot: SchemaSnapshot) -> None:
    sql = "SELECT calculate_tax(subtotal) FROM orders;"
    analyzed = analyze_statement(
        parse_statement(sql, dialect="postgres"), dialect="postgres", schema_snapshot=mock_snapshot
    )
    assert analyzed.risk_class == "programmable_execution"
    assert any("user-defined" in f.lower() for f in analyzed.validation_findings)


def test_sk55_select_pinned_udf(mock_snapshot: SchemaSnapshot) -> None:
    sql = "SELECT calculate_tax(subtotal) FROM orders;"
    analyzed = analyze_statement(
        parse_statement(sql, dialect="postgres"),
        dialect="postgres",
        schema_snapshot=mock_snapshot,
        pinned_functions={"calculate_tax"},
    )
    assert analyzed.risk_class == "read"
    assert any("pinned" in f.lower() for f in analyzed.validation_findings)


def test_sk56_select_unlisted_unknown_function(mock_snapshot: SchemaSnapshot) -> None:
    sql = "SELECT non_existent_func(1) FROM users;"
    analyzed = analyze_statement(
        parse_statement(sql, dialect="postgres"), dialect="postgres", schema_snapshot=mock_snapshot
    )
    assert analyzed.risk_class == "unknown"


@pytest.mark.invariant("INV-16", "negative")
def test_sk57_select_explicitly_denied_function() -> None:
    sql = "SELECT pg_sleep(5);"
    analyzed = analyze_statement(parse_statement(sql, dialect="postgres"), dialect="postgres")
    assert analyzed.risk_class == "unknown"


# --- SK-58 to SK-59: Trigger side-effects and cascades (D-121) ---


def test_sk58_update_on_table_with_trigger_escalates(mock_snapshot: SchemaSnapshot) -> None:
    sql = "UPDATE accounts SET balance = :bal WHERE id = :id;"
    analyzed = analyze_statement(
        parse_statement(sql),
        parameters={"bal": 100, "id": 1},
        schema_snapshot=mock_snapshot,
    )
    assessment = classify_statement_risk(analyzed, schema_snapshot=mock_snapshot)
    assert assessment.risk_class == "broad_write"
    assert any("trigger_side_effects" in r for r in assessment.reasons)


def test_sk59_delete_on_table_with_cascade_fk(mock_snapshot: SchemaSnapshot) -> None:
    sql = "DELETE FROM users WHERE id = :id;"
    analyzed = analyze_statement(
        parse_statement(sql),
        parameters={"id": 1},
        schema_snapshot=mock_snapshot,
    )
    assessment = classify_statement_risk(analyzed, schema_snapshot=mock_snapshot)
    assert assessment.risk_class == "bounded_write"
    assert any("cascade_effects" in r for r in assessment.reasons)


# --- SK-60 to SK-64: Prohibited and Coordinator-Owned statements ---


def test_sk60_lock_table() -> None:
    analyzed = analyze_statement(
        parse_statement("LOCK TABLE users IN EXCLUSIVE MODE;", dialect="postgres"),
        dialect="postgres",
    )
    assert analyzed.risk_class == "unknown"


def test_sk61_copy() -> None:
    analyzed = analyze_statement(
        parse_statement("COPY users TO '/tmp/users.csv';", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "unknown"


def test_sk62_listen_notify() -> None:
    analyzed = analyze_statement(
        parse_statement("LISTEN order_created;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "unknown"


def test_sk63_transaction_control() -> None:
    analyzed = analyze_statement(parse_statement("BEGIN TRANSACTION;"))
    assert analyzed.risk_class == "unknown"


def test_sk64_dynamic_sql_execute() -> None:
    analyzed = analyze_statement(
        parse_statement("EXECUTE stmt;", dialect="postgres"), dialect="postgres"
    )
    assert analyzed.risk_class == "unknown"
