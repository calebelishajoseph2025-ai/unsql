"""Unit and integration tests for programmable object introspection and drift (Packet 17.3, D-121).

Tests:
1. SchemaSnapshot contract extension with triggers, routines, sequences, types, and matviews.
2. SQLite trigger introspection, source hashing, and drift detection.
3. PostgreSQL complete programmable object introspection:
   - Routines (functions/procedures) with language, volatility, and source hashing.
   - Triggers with timing, events, and source hashing.
   - Sequences with min/max/increment.
   - Types and domains (enums, composites).
   - Materialized views.
4. Schema drift detection sensitivity to programmable object additions, removals, and changes.
"""

from __future__ import annotations

import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    SchemaSnapshot,
)
from unsql.engines.drift import detect_schema_drift
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter


def create_sqlite_context(db_path: str = ":memory:") -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


def test_schema_snapshot_contract_has_programmable_collections() -> None:
    """SchemaSnapshot model supports sequences, types, and materialized_views."""
    fields = SchemaSnapshot.model_fields
    assert "sequences" in fields
    assert "types" in fields
    assert "materialized_views" in fields


def test_sqlite_trigger_introspection_and_drift() -> None:
    """SQLite introspects triggers with source hashing and detects trigger drift (D-121)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    try:
        adapter.execute_unit(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT);", _ticket_verified=True
        )
        adapter.execute_unit(
            "CREATE TABLE audit (item_id INTEGER, action TEXT);", _ticket_verified=True
        )

        snap1 = introspect_sqlite(adapter)
        assert len(snap1.triggers) == 0

        # Add trigger
        adapter.execute_unit(
            "CREATE TRIGGER tr_items_insert AFTER INSERT ON items "
            "BEGIN "
            "INSERT INTO audit VALUES (new.id, 'inserted'); "
            "END;",
            _ticket_verified=True,
        )

        snap2 = introspect_sqlite(adapter)
        assert len(snap2.triggers) == 1
        tr = snap2.triggers[0]
        assert tr.name == "tr_items_insert"
        assert tr.table_name == "items"
        assert tr.timing == "after"
        assert "insert" in tr.events
        assert len(tr.source_hash) == 64
        assert snap2.schema_fingerprint != snap1.schema_fingerprint

        # Drift detection
        drift = detect_schema_drift(snap1, snap2)
        assert drift.has_drift is True
        assert any("trigger:tr_items_insert" in a for a in drift.added_resources)

        # Test SQLite auto-increment sequence introspection
        adapter.execute_unit(
            "CREATE TABLE seq_items (id INTEGER PRIMARY KEY AUTOINCREMENT, val TEXT);",
            _ticket_verified=True,
        )
        adapter.execute_unit(
            "INSERT INTO seq_items (val) VALUES ('x');",
            _ticket_verified=True,
        )
        snap3 = introspect_sqlite(adapter)
        assert len(snap3.sequences) == 1
        assert snap3.sequences[0].name == "seq_items"
    finally:
        adapter.disconnect()


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_postgres_programmable_introspection_and_drift() -> None:  # noqa: PLR0915
    """PostgreSQL introspects functions, triggers, sequences, types, matviews with hashes."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        with adapter.raw_connection.cursor() as cur:
            # Cleanup previous fixtures
            cur.execute("DROP MATERIALIZED VIEW IF EXISTS test_prog_mv CASCADE;")
            cur.execute("DROP TRIGGER IF EXISTS tr_prog_audit ON test_prog_tbl CASCADE;")
            cur.execute("DROP FUNCTION IF EXISTS test_prog_audit_fn() CASCADE;")
            cur.execute("DROP FUNCTION IF EXISTS test_calc_bonus(INT) CASCADE;")
            cur.execute("DROP TABLE IF EXISTS test_prog_tbl CASCADE;")
            cur.execute("DROP SEQUENCE IF EXISTS test_prog_seq CASCADE;")
            cur.execute("DROP TYPE IF EXISTS test_prog_status_enum CASCADE;")
            adapter.raw_connection.commit()

        # Baseline snapshot
        snap_base = adapter.introspect()

        with adapter.raw_connection.cursor() as cur:
            # 1. Create table
            cur.execute("CREATE TABLE test_prog_tbl (id INT PRIMARY KEY, score INT);")

            # 2. Create custom enum type
            cur.execute(
                "CREATE TYPE test_prog_status_enum AS ENUM ('draft', 'published', 'archived');"
            )

            # 3. Create sequence
            cur.execute("CREATE SEQUENCE test_prog_seq START WITH 100 INCREMENT BY 5;")

            # 4. Create routine (function)
            cur.execute("""
                CREATE OR REPLACE FUNCTION test_calc_bonus(p_score INT) RETURNS INT AS $$
                BEGIN
                    RETURN p_score * 2;
                END;
                $$ LANGUAGE plpgsql IMMUTABLE;
            """)

            # 5. Create trigger function and trigger
            cur.execute("""
                CREATE OR REPLACE FUNCTION test_prog_audit_fn() RETURNS TRIGGER AS $$
                BEGIN
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
            """)
            cur.execute("""
                CREATE TRIGGER tr_prog_audit
                BEFORE INSERT ON test_prog_tbl
                FOR EACH ROW EXECUTE FUNCTION test_prog_audit_fn();
            """)

            # 6. Create materialized view
            cur.execute(
                "CREATE MATERIALIZED VIEW test_prog_mv AS SELECT id, score FROM test_prog_tbl;"
            )
            adapter.raw_connection.commit()

        # Introspect with programmable objects
        snap_target = adapter.introspect()
        assert snap_target.schema_fingerprint != snap_base.schema_fingerprint

        # Verify routines
        routines = {r.name: r for r in snap_target.routines}
        assert "test_calc_bonus" in routines
        fn = routines["test_calc_bonus"]
        assert fn.language.lower() == "plpgsql"
        assert fn.volatility == "immutable"
        assert len(fn.source_hash) == 64

        # Verify triggers
        triggers = {t.name: t for t in snap_target.triggers}
        assert "tr_prog_audit" in triggers
        tr = triggers["tr_prog_audit"]
        assert tr.table_name == "test_prog_tbl"
        assert tr.timing == "before"
        assert len(tr.source_hash) == 64

        # Verify sequences
        sequences = {s.name: s for s in snap_target.sequences}
        assert "test_prog_seq" in sequences
        seq = sequences["test_prog_seq"]
        assert seq.increment_by == 5
        assert seq.start_value == 100

        # Verify types
        types = {t.name: t for t in snap_target.types}
        assert "test_prog_status_enum" in types
        t_enum = types["test_prog_status_enum"]
        assert t_enum.kind == "enum"
        assert "published" in t_enum.values

        # Verify materialized views
        matviews = {m.name: m for m in snap_target.materialized_views}
        assert "test_prog_mv" in matviews

        # Drift detection
        drift = detect_schema_drift(snap_base, snap_target)
        assert drift.has_drift is True
        assert any("routine:test_calc_bonus" in a for a in drift.added_resources)
        assert any("trigger:tr_prog_audit" in a for a in drift.added_resources)
        assert any("sequence:test_prog_seq" in a for a in drift.added_resources)
        assert any("type:test_prog_status_enum" in a for a in drift.added_resources)
        assert any("materialized_view:test_prog_mv" in a for a in drift.added_resources)

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP MATERIALIZED VIEW IF EXISTS test_prog_mv CASCADE;")
            cur.execute("DROP TRIGGER IF EXISTS tr_prog_audit ON test_prog_tbl CASCADE;")
            cur.execute("DROP FUNCTION IF EXISTS test_prog_audit_fn() CASCADE;")
            cur.execute("DROP FUNCTION IF EXISTS test_calc_bonus(INT) CASCADE;")
            cur.execute("DROP TABLE IF EXISTS test_prog_tbl CASCADE;")
            cur.execute("DROP SEQUENCE IF EXISTS test_prog_seq CASCADE;")
            cur.execute("DROP TYPE IF EXISTS test_prog_status_enum CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()
