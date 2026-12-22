"""Phase 17 Verification Spike (Packet 17.1, D-119, D-122, D-124, D-125, D-145).

Tests:
1. sqlglot behavior on triggers, DO, CALL (D-119).
2. sqlite3.complete_statement on triggers and terminator normalization (D-119).
3. pg_stat_xact_all_tables deltas inside transaction and rollback (D-122).
4. BEGIN READ ONLY blocking writes even through STABLE/VOLATILE function chains (D-124).
5. PL/pgSQL syntax error rejection at CREATE vs missing table reference deferred (D-125).
6. psycopg notice handlers capturing RAISE NOTICE output (D-145 item 6).
"""

from __future__ import annotations

import sqlite3

import psycopg
import pytest
import sqlglot

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.engines.postgres import PostgresEngineAdapter

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")


def test_spike_1_sqlglot_programmable_parsing() -> None:
    """Spike 1: Verify sqlglot behavior on triggers, DO, and CALL (D-119)."""
    # SQLite trigger
    trig_sql = (
        "CREATE TRIGGER test_trig AFTER INSERT ON orders "
        "BEGIN "
        "UPDATE audit SET count = count + 1; "
        "INSERT INTO log VALUES (NEW.id); "
        "END;"
    )
    tokens = list(sqlglot.tokenize(trig_sql, read="sqlite"))
    assert len(tokens) > 0

    # PostgreSQL DO block
    do_sql = "DO $$ BEGIN RAISE NOTICE 'test'; END $$;"
    do_tokens = list(sqlglot.tokenize(do_sql, read="postgres"))
    assert len(do_tokens) > 0

    # PostgreSQL CALL procedure
    call_sql = "CALL process_orders(1, 'active');"
    call_tokens = list(sqlglot.tokenize(call_sql, read="postgres"))
    assert len(call_tokens) > 0


def test_spike_2_sqlite_complete_statement() -> None:
    """Spike 2: Verify sqlite3.complete_statement on triggers (D-119)."""
    trig_with_semi = "CREATE TRIGGER tr AFTER INSERT ON t BEGIN UPDATE a SET x = 1; END;"
    assert sqlite3.complete_statement(trig_with_semi) is True

    # Without trailing semicolon, complete_statement returns False
    trig_without_semi = trig_with_semi.rstrip(";")
    assert sqlite3.complete_statement(trig_without_semi) is False

    # Normalized with semicolon, it passes
    normalized = trig_without_semi.strip() + ";"
    assert sqlite3.complete_statement(normalized) is True


def test_spike_3_pg_stat_xact_all_tables_deltas() -> None:
    """Spike 3: Verify pg_stat_xact_all_tables deltas inside transaction (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS spike_obs CASCADE;")
            cur.execute("CREATE TABLE spike_obs (id INT PRIMARY KEY, val TEXT);")
            adapter.raw_connection.commit()

            # Begin transaction to inspect transaction-local stats
            cur.execute("BEGIN;")

            # Query baseline xact stats for spike_obs
            cur.execute(
                "SELECT COALESCE(n_tup_ins, 0) AS ins, COALESCE(n_tup_upd, 0) AS upd, "
                "COALESCE(n_tup_del, 0) AS del "
                "FROM pg_stat_xact_all_tables WHERE relname = 'spike_obs';"
            )
            base_row = cur.fetchone()
            base_ins = base_row["ins"] if base_row else 0

            # Execute write inside transaction
            cur.execute("INSERT INTO spike_obs VALUES (1, 'delta_test');")

            # Query updated xact stats
            cur.execute(
                "SELECT COALESCE(n_tup_ins, 0) AS ins, COALESCE(n_tup_upd, 0) AS upd, "
                "COALESCE(n_tup_del, 0) AS del "
                "FROM pg_stat_xact_all_tables WHERE relname = 'spike_obs';"
            )
            delta_row = cur.fetchone()
            assert delta_row is not None
            delta_ins = delta_row["ins"] - base_ins
            assert delta_ins == 1

            # Roll back preview
            cur.execute("ROLLBACK;")

            # Table has zero persisted rows after rollback
            cur.execute("SELECT COUNT(*) AS cnt FROM spike_obs;")
            res = cur.fetchone()
            assert res is not None
            assert res["cnt"] == 0

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS spike_obs CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_spike_4_read_only_transaction_blocks_writes() -> None:
    """Spike 4: BEGIN READ ONLY blocks writes even through function chains (D-124)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS spike_ro_target CASCADE;")
            cur.execute("CREATE TABLE spike_ro_target (id INT PRIMARY KEY, val TEXT);")

            # Create volatile writer function
            cur.execute("""
                CREATE OR REPLACE FUNCTION spike_writer_func() RETURNS INT AS $$
                BEGIN
                    INSERT INTO spike_ro_target VALUES (1, 'leak');
                    RETURN 1;
                END;
                $$ LANGUAGE plpgsql VOLATILE;
            """)

            # Create function labeled STABLE that calls the volatile function
            cur.execute("""
                CREATE OR REPLACE FUNCTION spike_stable_wrapper() RETURNS INT AS $$
                BEGIN
                    RETURN spike_writer_func();
                END;
                $$ LANGUAGE plpgsql STABLE;
            """)
            adapter.raw_connection.commit()

            # Attempt to execute inside READ ONLY transaction
            cur.execute("BEGIN READ ONLY;")
            with pytest.raises(psycopg.errors.ReadOnlySqlTransaction) as exc_info:
                cur.execute("SELECT spike_stable_wrapper();")
            assert exc_info.value.sqlstate == "25006"
            cur.execute("ROLLBACK;")

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS spike_stable_wrapper();")
            cur.execute("DROP FUNCTION IF EXISTS spike_writer_func();")
            cur.execute("DROP TABLE IF EXISTS spike_ro_target CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_spike_5_plpgsql_syntax_rejection_vs_missing_ref() -> None:
    """Spike 5: PL/pgSQL syntax error rejected at CREATE; missing reference deferred (D-125)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            # 1. Syntax error in PL/pgSQL is rejected immediately at CREATE
            invalid_syntax_sql = """
                CREATE OR REPLACE FUNCTION spike_bad_syntax() RETURNS VOID AS $$
                BEGIN
                    THIS IS NOT VALID PLPGSQL SYNTAX !!!
                END;
                $$ LANGUAGE plpgsql;
            """
            with pytest.raises(psycopg.errors.SyntaxError):
                cur.execute(invalid_syntax_sql)

            # 2. Syntactically valid PL/pgSQL referencing non-existent table is accepted at CREATE
            deferred_ref_sql = """
                CREATE OR REPLACE FUNCTION spike_deferred_ref() RETURNS VOID AS $$
                BEGIN
                    INSERT INTO non_existent_table_xyz VALUES (1);
                END;
                $$ LANGUAGE plpgsql;
            """
            cur.execute(deferred_ref_sql)
            adapter.raw_connection.commit()

            # But fails at runtime when called
            with pytest.raises(psycopg.errors.UndefinedTable):
                cur.execute("SELECT spike_deferred_ref();")

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS spike_deferred_ref();")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_spike_6_psycopg_notice_handlers() -> None:
    """Spike 6: psycopg notice handlers capture RAISE NOTICE output (D-145 item 6)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    notices: list[str] = []

    def notice_callback(diag: psycopg.errors.Diagnostic) -> None:
        notices.append(diag.message_primary or "")

    adapter.raw_connection.add_notice_handler(notice_callback)

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DO $$ BEGIN RAISE NOTICE 'unsql_spike_notice_hello'; END $$;")
            assert any("unsql_spike_notice_hello" in n for n in notices)
    finally:
        adapter.disconnect()
