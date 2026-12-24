"""Integration tests for programmable preview runs and write observation (D-122, Phase 17).

Verifies:
1. SQLite static write set closure with triggers and rollback verification.
2. PostgreSQL delta-only observation via pg_stat_xact_all_tables.
3. PostgreSQL partition-to-parent mapping via pg_inherits.
4. PostgreSQL sequence advance disclosure across rollback.
5. Negative delta detection failing closed to unobserved status.
6. Plan mode skipping preview runs (D-115).
7. Engine preview_rollback_safe capability enforcement.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_postgres_adapter import create_postgres_context
from tests.unit.test_sqlite_adapter import make_context as create_sqlite_context
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.preview import PreviewRunner

# --- SQLite Preview Tests ---


def test_sqlite_preview_rolled_back_cleanly(tmp_path: Path) -> None:
    """Test 1: SQLite preview observes mutations and always rolls back cleanly (D-122)."""
    db_file = str(tmp_path / "test_preview.db")
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE users (id INT PRIMARY KEY, name TEXT);")
    conn.commit()
    conn.close()

    ctx = create_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        runner = PreviewRunner(adapter)
        sql = "INSERT INTO users VALUES (1, 'Alice'), (2, 'Bob');"
        result = runner.execute_preview(sql, target_tables=["users"])

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True
        assert result.total_rows_affected == 2
        assert len(result.table_deltas) == 1
        assert result.table_deltas[0].table_name == "users"
        assert result.table_deltas[0].inserted == 2

        # Verify database has zero rows persisted after rollback
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        cur = raw_conn.execute("SELECT COUNT(*) FROM users;")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 0

    finally:
        adapter.disconnect()


def test_sqlite_preview_with_trigger_closure(tmp_path: Path) -> None:
    """Test 2: SQLite preview computes static write closure including triggers (D-122)."""
    db_file = str(tmp_path / "test_preview_trg.db")
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE accounts (id INT PRIMARY KEY, balance INT);")
    conn.execute("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, msg TEXT);")
    conn.execute("""
        CREATE TRIGGER tr_acc_audit AFTER INSERT ON accounts
        BEGIN
            INSERT INTO audit_log (msg) VALUES ('account created: ' || new.id);
        END;
    """)
    conn.commit()
    conn.close()

    ctx = create_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        snapshot = adapter.introspect()
        runner = PreviewRunner(adapter)
        sql = "INSERT INTO accounts VALUES (100, 5000);"

        result = runner.execute_preview(
            sql,
            target_tables=["accounts"],
            schema_snapshot=snapshot,
        )

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True
        # Both accounts and audit_log should be observed in deltas
        affected_tables = {d.table_name for d in result.table_deltas}
        assert "accounts" in affected_tables
        assert "audit_log" in affected_tables

        # Verify rollback restored zero state on both tables
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        r_acc = raw_conn.execute("SELECT COUNT(*) FROM accounts;").fetchone()
        assert r_acc is not None
        assert r_acc[0] == 0
        r_aud = raw_conn.execute("SELECT COUNT(*) FROM audit_log;").fetchone()
        assert r_aud is not None
        assert r_aud[0] == 0

    finally:
        adapter.disconnect()


def test_preview_skipped_in_plan_mode() -> None:
    """Test 3: Preview is skipped when policy_mode is 'plan' (D-115)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        runner = PreviewRunner(adapter)
        result = runner.execute_preview("INSERT INTO dummy VALUES (1);", policy_mode="plan")

        assert result.status == "skipped"
        assert result.is_observed is False
        assert "plan mode" in (result.error or "").lower()
    finally:
        adapter.disconnect()


def test_preview_skipped_for_unsafe_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test 4: Preview is refused if engine capability preview_rollback_safe is False."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    # Monkeypatch capabilities to simulate unsafe engine (e.g. Oracle / MySQL DDL)
    caps = adapter.capabilities.model_copy(update={"preview_rollback_safe": False})
    monkeypatch.setattr(adapter, "_capabilities", caps)

    try:
        runner = PreviewRunner(adapter)
        result = runner.execute_preview("CREATE TABLE unsafe_t (id INT);")

        assert result.status == "skipped"
        assert result.is_observed is False
        assert "does not support safe preview rollback" in (result.error or "")
    finally:
        adapter.disconnect()


# --- PostgreSQL Preview Tests ---


def test_postgres_preview_delta_observation() -> None:
    """Test 5: PostgreSQL preview observes delta in pg_stat_xact_all_tables (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_pg_users CASCADE;")
            cur.execute("CREATE TABLE pv_pg_users (id INT PRIMARY KEY, name TEXT);")
            adapter.raw_connection.commit()

        runner = PreviewRunner(adapter)
        sql = "INSERT INTO pv_pg_users VALUES (1, 'Alice'), (2, 'Bob');"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True
        assert result.total_rows_affected == 2

        pv_delta = next((d for d in result.table_deltas if d.table_name == "pv_pg_users"), None)
        assert pv_delta is not None
        assert pv_delta.inserted == 2
        assert pv_delta.updated == 0
        assert pv_delta.deleted == 0

        # Verify table has zero rows committed
        with adapter.raw_connection.cursor() as cur:
            cur.execute("SELECT count(*) AS cnt FROM pv_pg_users;")
            row = cur.fetchone()
            assert isinstance(row, dict)
            assert row["cnt"] == 0

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_pg_users CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_with_trigger_writes() -> None:
    """Test 6: PostgreSQL preview captures trigger write side-effects (D-121, D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_orders CASCADE;")
            cur.execute("DROP TABLE IF EXISTS pv_order_audit CASCADE;")
            cur.execute("CREATE TABLE pv_orders (id INT PRIMARY KEY, status TEXT);")
            cur.execute("CREATE TABLE pv_order_audit (order_id INT, msg TEXT);")
            cur.execute("""
                CREATE OR REPLACE FUNCTION pv_audit_trigger() RETURNS TRIGGER AS $$
                BEGIN
                    INSERT INTO pv_order_audit VALUES (NEW.id, 'created');
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
            """)
            cur.execute("""
                CREATE TRIGGER tr_order_audit AFTER INSERT ON pv_orders
                FOR EACH ROW EXECUTE FUNCTION pv_audit_trigger();
            """)
            adapter.raw_connection.commit()

        runner = PreviewRunner(adapter)
        sql = "INSERT INTO pv_orders VALUES (101, 'pending');"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True

        table_names = {d.table_name for d in result.table_deltas}
        assert "pv_orders" in table_names
        assert "pv_order_audit" in table_names

        # Both rolled back
        with adapter.raw_connection.cursor() as cur:
            cur.execute("SELECT count(*) AS cnt FROM pv_orders;")
            r_ord = cur.fetchone()
            assert r_ord is not None
            assert r_ord["cnt"] == 0
            cur.execute("SELECT count(*) AS cnt FROM pv_order_audit;")
            r_aud = cur.fetchone()
            assert r_aud is not None
            assert r_aud["cnt"] == 0

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_orders CASCADE;")
            cur.execute("DROP TABLE IF EXISTS pv_order_audit CASCADE;")
            cur.execute("DROP FUNCTION IF EXISTS pv_audit_trigger CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_partition_mapping() -> None:
    """Test 7: Partition writes map to parent table name via pg_inherits (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_measurements CASCADE;")
            cur.execute("""
                CREATE TABLE pv_measurements (id INT, dt DATE) PARTITION BY RANGE (dt);
            """)
            cur.execute("""
                CREATE TABLE pv_meas_2026 PARTITION OF pv_measurements
                FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
            """)
            adapter.raw_connection.commit()

        runner = PreviewRunner(adapter)
        sql = "INSERT INTO pv_measurements VALUES (1, '2026-06-01');"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True

        # Check that partition delta exists and maps to parent
        assert any("pv_measurements" in d.table_name for d in result.table_deltas)

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_measurements CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_sequence_advances_disclosed() -> None:
    """Test 8: Sequence advances survive rollback and are disclosed (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_items CASCADE;")
            cur.execute("CREATE TABLE pv_items (id SERIAL PRIMARY KEY, val TEXT);")
            adapter.raw_connection.commit()

        runner = PreviewRunner(adapter)
        sql = "INSERT INTO pv_items (val) VALUES ('item-1');"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True
        # Sequence advance disclosed in result
        assert len(result.sequence_advances) > 0
        assert any("pv_items_id_seq" in s for s in result.sequence_advances)

        # Confirm table has 0 rows
        with adapter.raw_connection.cursor() as cur:
            cur.execute("SELECT count(*) AS cnt FROM pv_items;")
            r_item = cur.fetchone()
            assert r_item is not None
            assert r_item["cnt"] == 0

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_items CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_negative_delta_invalidation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test 9: Negative delta invalidates observation and marks result unobserved (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_neg_test CASCADE;")
            cur.execute("CREATE TABLE pv_neg_test (id INT PRIMARY KEY);")
            adapter.raw_connection.commit()

        runner = PreviewRunner(adapter)

        # Monkeypatch _query_pg_xact_stats on the second call to return negative delta
        original_query = runner._query_pg_xact_stats
        call_count = 0

        def mock_query(cur: Any) -> dict[tuple[str, str], tuple[int, int, int]]:
            nonlocal call_count
            res = original_query(cur)
            call_count += 1
            if call_count >= 2:
                # Corrupt stats to simulate negative delta counter carry-over
                key = ("public", "pv_neg_test")
                res[key] = (0, 0, 0)  # previous was 10
            else:
                key = ("public", "pv_neg_test")
                res[key] = (10, 0, 0)
            return res

        monkeypatch.setattr(runner, "_query_pg_xact_stats", mock_query)

        sql = "INSERT INTO pv_neg_test VALUES (1);"
        result = runner.execute_preview(sql)

        # Negative delta must invalidate observation (D-122)
        assert result.status == "unobserved"
        assert result.is_observed is False
        assert result.rolled_back is True
        assert "negative delta detected" in (result.error or "").lower()

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_neg_test CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_counter_carryover_delta_subtraction() -> None:
    """Test 10: Prior transaction counters carry over but delta subtraction is exact (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_carryover CASCADE;")
            cur.execute("CREATE TABLE pv_carryover (id INT PRIMARY KEY, val TEXT);")
            adapter.raw_connection.commit()

            # Perform a write in an earlier rolled-back transaction to seed counters
            cur.execute("BEGIN;")
            cur.execute("INSERT INTO pv_carryover VALUES (999, 'seed');")
            cur.execute("ROLLBACK;")

        runner = PreviewRunner(adapter)
        sql = "INSERT INTO pv_carryover VALUES (1, 'a'), (2, 'b'), (3, 'c');"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True
        # Exact delta must be 3, regardless of prior transaction counter residual
        pv_delta = next((d for d in result.table_deltas if d.table_name == "pv_carryover"), None)
        assert pv_delta is not None
        assert pv_delta.inserted == 3
        assert pv_delta.updated == 0
        assert pv_delta.deleted == 0

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS pv_carryover CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_postgres_preview_timeout_enforcement() -> None:
    """Test 11: Statement timeout inside preview aborts execution and rolls back (D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not reachable: {exc}")

    assert adapter.raw_connection is not None

    try:
        runner = PreviewRunner(adapter)
        # Execute query that exceeds timeout
        sql = "SELECT pg_sleep(3);"
        result = runner.execute_preview(sql, timeout_seconds=0.5)

        assert result.status == "unobserved"
        assert result.is_observed is False
        assert result.rolled_back is True
        assert "canceling statement due to statement timeout" in (result.error or "").lower()

    finally:
        adapter.disconnect()


def test_sqlite_preview_schema_change_tracked(tmp_path: Path) -> None:
    """Test 12: DDL inside SQLite preview updates schema_changed and rolls back (D-122)."""
    db_file = str(tmp_path / "test_preview_ddl.db")
    ctx = create_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        runner = PreviewRunner(adapter)
        sql = "CREATE TABLE pv_temp_table (id INT, val TEXT);"
        result = runner.execute_preview(sql)

        assert result.status == "observed"
        assert result.is_observed is True
        assert result.rolled_back is True

        # Confirm table was rolled back and does not exist in master
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        cur = raw_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pv_temp_table';"
        )
        assert cur.fetchone() is None

    finally:
        adapter.disconnect()


def test_sqlite_preview_counts_quoted_table_names(tmp_path: Path) -> None:
    adapter = SqliteEngineAdapter(create_sqlite_context(str(tmp_path / "quoted.db")))
    adapter.connect()
    try:
        conn = adapter.raw_connection
        assert conn is not None
        conn.execute('CREATE TABLE "Team ""A""" (id INTEGER PRIMARY KEY);')
        conn.execute('CREATE INDEX "Team ""A"" Index" ON "Team ""A""" (id);')

        snapshot = adapter.introspect()
        assert snapshot.tables[0].columns[0].name == "id"
        assert snapshot.tables[0].indexes[0].name == 'Team "A" Index'
        result = PreviewRunner(adapter).execute_preview(
            'INSERT INTO "Team ""A""" VALUES (1);',
            target_tables=['Team "A"'],
            schema_snapshot=snapshot,
        )

        assert result.is_observed
        assert result.rolled_back
        assert result.table_deltas[0].inserted == 1
        assert conn.execute('SELECT * FROM "Team ""A""";').fetchall() == []
    finally:
        adapter.disconnect()
