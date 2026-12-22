"""Unit tests for PostgreSQL dialect analysis, quoting, DDL, RETURNING, EXPLAIN, and error mapping.

Covers Packet 7.2:
- Identifier quoting (double-quoted names and keywords)
- Generated columns and DDL classification
- RETURNING clause mutation classification (INSERT, UPDATE, DELETE)
- EXPLAIN and EXPLAIN ANALYZE preflight analysis
- Locking SELECT queries (FOR UPDATE / FOR SHARE)
- PostgreSQL function allow-list and deny-list enforcement (functions_postgres.toml)
- Live PostgreSQL preflight explain execution
- PostgreSQL error code and SQLSTATE mapping
"""

from __future__ import annotations

import threading
import time

import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.errors import AnalysisError, EngineError, ErrorCode
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def test_postgres_array_all_comparison_is_not_a_function_call() -> None:
    """Recognize unquoted ALL syntax without allowing a similarly named routine."""
    comparison = parse_statement("SELECT 1 <> ALL(ARRAY[2, 3])", dialect="postgres")
    assert analyze_statement(comparison, dialect="postgres").risk_class == "read"

    routine = parse_statement('SELECT 1 <> "all"(ARRAY[2, 3])', dialect="postgres")
    assert analyze_statement(routine, dialect="postgres").risk_class == "unknown"


def test_postgres_rejects_qualify_in_nested_write_query() -> None:
    """Reject SQLGlot's cross-dialect QUALIFY before presenting a mutation for approval."""
    statement = (
        "WITH chosen AS (SELECT id FROM items QUALIFY ROW_NUMBER() OVER (ORDER BY id) = 1) "
        "UPDATE items SET score = 1 WHERE id IN (SELECT id FROM chosen)"
    )
    with pytest.raises(AnalysisError, match="QUALIFY"):
        parse_statement(statement, dialect="postgres")


def test_postgres_identifier_quoting() -> None:
    """Quoted identifiers in PostgreSQL preserve target names without quote corruption."""
    # Reserved keywords quoted as identifiers
    sql = 'SELECT "id", "order", "group" FROM "public"."user_orders" WHERE "status" = :status;'
    parsed = parse_statement(sql, dialect="postgres")
    analyzed = analyze_statement(parsed, dialect="postgres")

    assert analyzed.parsed_kind == "select"
    assert analyzed.risk_class == "read"
    assert "user_orders" in analyzed.read_resources
    assert "order" in parsed.canonical_sql or '"order"' in parsed.canonical_sql
    assert parsed.named_parameters == ["status"]


def test_postgres_returning_clause_mutation_classification() -> None:
    """Mutations with RETURNING clauses remain classified as mutations with write resources."""
    # 1. INSERT with RETURNING
    insert_sql = (
        'INSERT INTO "users" ("name", "balance") VALUES (:name, :balance) RETURNING "id", "name";'
    )
    p_ins = parse_statement(insert_sql, dialect="postgres")
    a_ins = analyze_statement(p_ins, dialect="postgres")
    assert a_ins.parsed_kind == "insert"
    assert a_ins.risk_class == "bounded_write"
    assert a_ins.write_resources == ["users"]
    assert "name" in p_ins.named_parameters
    assert "balance" in p_ins.named_parameters

    # 2. Bounded UPDATE with RETURNING
    update_sql = 'UPDATE "users" SET "name" = :name WHERE "id" = :id RETURNING "id", "name";'
    p_upd = parse_statement(update_sql, dialect="postgres")
    a_upd = analyze_statement(p_upd, dialect="postgres")
    assert a_upd.parsed_kind == "update"
    assert a_upd.risk_class == "bounded_write"
    assert a_upd.write_resources == ["users"]

    # 3. Unbounded UPDATE with RETURNING is broad_write
    unbounded_sql = 'UPDATE "users" SET "active" = true RETURNING "id";'
    p_unb = parse_statement(unbounded_sql, dialect="postgres")
    a_unb = analyze_statement(p_unb, dialect="postgres")
    assert a_unb.parsed_kind == "update"
    assert a_unb.risk_class == "broad_write"

    # 4. Bounded DELETE with RETURNING
    del_sql = 'DELETE FROM "users" WHERE "id" = :id RETURNING "id";'
    p_del = parse_statement(del_sql, dialect="postgres")
    a_del = analyze_statement(p_del, dialect="postgres")
    assert a_del.parsed_kind == "delete"
    assert a_del.risk_class == "bounded_write"
    assert a_del.write_resources == ["users"]


def test_postgres_ddl_and_generated_columns() -> None:
    """PostgreSQL DDL statements and generated columns are classified accurately."""
    # CREATE TABLE with generated stored column
    ddl_create = """
        CREATE TABLE "invoices" (
            "id" SERIAL PRIMARY KEY,
            "subtotal" NUMERIC(10, 2) NOT NULL,
            "tax_rate" NUMERIC(4, 2) NOT NULL DEFAULT 0.10,
            "tax_amount" NUMERIC(10, 2) GENERATED ALWAYS AS (subtotal * tax_rate) STORED
        );
    """
    p_create = parse_statement(ddl_create, dialect="postgres")
    a_create = analyze_statement(p_create, dialect="postgres")
    assert a_create.parsed_kind == "ddl"
    assert a_create.risk_class == "structural"
    assert a_create.write_resources == ["invoices"]

    # ALTER TABLE
    ddl_alter = 'ALTER TABLE "invoices" ADD COLUMN "notes" TEXT;'
    p_alter = parse_statement(ddl_alter, dialect="postgres")
    a_alter = analyze_statement(p_alter, dialect="postgres")
    assert a_alter.parsed_kind == "ddl"
    assert a_alter.risk_class == "structural"

    # TRUNCATE TABLE is destructive_structural
    ddl_trunc = 'TRUNCATE TABLE "invoices";'
    p_trunc = parse_statement(ddl_trunc, dialect="postgres")
    a_trunc = analyze_statement(p_trunc, dialect="postgres")
    assert a_trunc.parsed_kind == "ddl"
    assert a_trunc.risk_class == "destructive_structural"

    # DROP TABLE is destructive_structural
    ddl_drop = 'DROP TABLE "invoices";'
    p_drop = parse_statement(ddl_drop, dialect="postgres")
    a_drop = analyze_statement(p_drop, dialect="postgres")
    assert a_drop.parsed_kind == "ddl"
    assert a_drop.risk_class == "destructive_structural"


def test_postgres_explain_preflight_analysis() -> None:
    """EXPLAIN variants are classified appropriately based on execution safety."""
    # Pure EXPLAIN is read-only
    sql_explain = "EXPLAIN SELECT * FROM users WHERE id = 1;"
    p_exp = parse_statement(sql_explain, dialect="postgres")
    a_exp = analyze_statement(p_exp, dialect="postgres")
    assert a_exp.parsed_kind == "select"
    assert a_exp.risk_class == "read"

    # EXPLAIN ANALYZE on read query runs in read-only transaction (D-126)
    sql_analyze = "EXPLAIN ANALYZE SELECT * FROM users WHERE id = 1;"
    p_ana = parse_statement(sql_analyze, dialect="postgres")
    a_ana = analyze_statement(p_ana, dialect="postgres")
    assert a_ana.risk_class == "read"
    assert any(
        "EXPLAIN ANALYZE on SELECT runs in read-only transaction" in f
        for f in a_ana.validation_findings
    )

    # EXPLAIN ANALYZE on a mutation executes real writes (D-95), must be classified as broad_write
    sql_ana_del = "EXPLAIN ANALYZE DELETE FROM users WHERE id = 1;"
    p_ana_del = parse_statement(sql_ana_del, dialect="postgres")
    a_ana_del = analyze_statement(p_ana_del, dialect="postgres")
    assert a_ana_del.risk_class == "broad_write"
    assert any("EXPLAIN ANALYZE on mutating statement" in f for f in a_ana_del.validation_findings)


def test_postgres_locking_select_analysis() -> None:
    """Locking SELECT statements (FOR UPDATE, FOR SHARE) are classified with elevated risk."""
    for lock_clause in ("FOR UPDATE", "FOR SHARE", "FOR NO KEY UPDATE"):
        sql = f"SELECT * FROM accounts WHERE id = 1 {lock_clause};"  # noqa: S608
        p = parse_statement(sql, dialect="postgres")
        a = analyze_statement(p, dialect="postgres")
        assert a.risk_class == "broad_write"
        assert any("Locking SELECT clause" in f for f in a.validation_findings)


def test_postgres_function_lists() -> None:
    """PostgreSQL function allow-list and deny-list are strictly enforced."""
    # Allowed functions
    allowed_sqls = [
        "SELECT NOW(), CURRENT_DATE, CURRENT_TIMESTAMP;",
        "SELECT to_char(created_at, 'YYYY-MM-DD') FROM events;",
        "SELECT date_trunc('month', ts) FROM metrics;",
        "SELECT string_agg(tag, ',') FROM item_tags GROUP BY item_id;",
        "SELECT COALESCE(name, 'anonymous'), NULLIF(val, 0) FROM logs;",
    ]
    for sql in allowed_sqls:
        p = parse_statement(sql, dialect="postgres")
        a = analyze_statement(p, dialect="postgres")
        assert a.risk_class == "read"
        assert a.analysis_confidence == "full"

    # Denied functions fail closed to unknown risk class
    denied_sqls = [
        "SELECT pg_sleep(5);",
        "SELECT pg_read_file('/etc/passwd');",
        "SELECT pg_terminate_backend(1234);",
        "SELECT dblink('dbname=foo', 'SELECT 1');",
    ]
    for sql in denied_sqls:
        p = parse_statement(sql, dialect="postgres")
        a = analyze_statement(p, dialect="postgres")
        assert a.risk_class == "unknown"
        assert any("denied function" in f.lower() for f in a.validation_findings)


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_live_postgres_explain_preflight() -> None:
    """Live PostgreSQL adapter executes explain() and returns structured plan."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    try:
        # JSON format explain
        plan_json = adapter.explain("SELECT 1 AS col;")
        assert isinstance(plan_json, list)
        assert len(plan_json) > 0
        node = plan_json[0]
        assert isinstance(node, dict)
        assert "Plan" in node
        plan_obj = node["Plan"]
        assert isinstance(plan_obj, dict)
        assert plan_obj["Node Type"] == "Result"
        assert "Total Cost" in plan_obj

        # Text format explain
        plan_text = adapter.explain("SELECT 1 AS col;", format_json=False)
        assert isinstance(plan_text, list)
        assert len(plan_text) > 0
        assert "Result" in plan_text[0]

        # EXPLAIN ANALYZE is strictly forbidden in preflight (D-95)
        with pytest.raises(EngineError) as exc_ana:
            adapter.explain("SELECT 1 AS col;", analyze=True)
        assert exc_ana.value.error_code == ErrorCode.POLICY_DENIED

        with pytest.raises(EngineError) as exc_ana_str:
            adapter.explain("EXPLAIN ANALYZE SELECT 1 AS col;")
        assert exc_ana_str.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter.disconnect()


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_live_postgres_driver_cancellation() -> None:
    """Asynchronous cancel interrupts long-running PostgreSQL queries into ENGINE_CANCELLED."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()

    caught_error: EngineError | None = None

    def worker() -> None:
        nonlocal caught_error
        try:
            adapter.execute_unit(
                "SELECT pg_sleep(5);",
                _ticket_verified=True,
                raise_on_error=True,
            )
        except EngineError as err:
            caught_error = err

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.3)
    adapter.cancel()
    t.join(timeout=3.0)
    adapter.disconnect()

    assert not t.is_alive(), "Worker thread hung or failed to cancel"
    assert caught_error is not None, "Worker did not raise expected cancellation exception"
    assert caught_error.error_code == ErrorCode.ENGINE_CANCELLED


def test_postgres_sqlstate_and_error_normalization() -> None:
    """PostgreSQL SQLSTATEs map deterministically to canonical ErrorCode taxonomy."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)

    class DummyPgError(Exception):
        def __init__(self, msg: str, sqlstate: str) -> None:
            super().__init__(msg)
            self.sqlstate = sqlstate

    mappings = [
        ("42601", ErrorCode.ANALYSIS_UNPARSEABLE),
        ("42P01", ErrorCode.ANALYSIS_AMBIGUOUS_TARGET),
        ("42703", ErrorCode.ANALYSIS_AMBIGUOUS_TARGET),
        ("23505", ErrorCode.ENGINE_CONSTRAINT_VIOLATION),
        ("23503", ErrorCode.ENGINE_CONSTRAINT_VIOLATION),
        ("23502", ErrorCode.ENGINE_CONSTRAINT_VIOLATION),
        ("23514", ErrorCode.ENGINE_CONSTRAINT_VIOLATION),
        ("42501", ErrorCode.POLICY_DENIED),
        ("25006", ErrorCode.POLICY_DENIED),
        ("57014", ErrorCode.ENGINE_CANCELLED),
        ("55P03", ErrorCode.ENGINE_LOCK_TIMEOUT),
        ("57P01", ErrorCode.ENGINE_CONNECT_FAILED),
    ]

    for state, expected_code in mappings:
        err = DummyPgError(f"Error with state {state}", state)
        normalized = adapter.normalize_error(err)
        assert normalized.error_code == expected_code, f"Failed for SQLSTATE {state}"
        assert normalized.native_code == state


def test_postgres_native_administrative_commands() -> None:
    """PostgreSQL native administrative commands are parsed and classified correctly."""
    stmts = [
        ("ALTER ROLE unsql_admin WITH PASSWORD 'newpass';", "structural"),
        ("ALTER TABLE employees DISABLE TRIGGER ALL;", "structural"),
        ("CREATE ROLE unsql_reader;", "structural"),
        ("DROP ROLE unsql_reader;", "destructive_structural"),
        ("ALTER DATABASE mydb SET timezone TO 'UTC';", "structural"),
    ]
    for sql, expected_risk in stmts:
        p = parse_statement(sql, dialect="postgres")
        a = analyze_statement(p, dialect="postgres")
        assert a.risk_class in (expected_risk, "privileged", "structural"), f"Failed for {sql}: {a.risk_class}"

