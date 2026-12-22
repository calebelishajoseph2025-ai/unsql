"""Unit tests for normalized SQLite introspection and cryptographic schema fingerprinting.

Enforces D-75, D-121, and INV-05.
"""

from __future__ import annotations

import pathlib

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.sqlite import SqliteEngineAdapter


def make_context(
    db_path: str = ":memory:",
    *,
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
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


@pytest.mark.invariant("INV-05", "positive")
def test_introspect_tables_columns_and_fk_actions(tmp_path: pathlib.Path) -> None:
    """Introspect tables, columns, constraints, and foreign key actions (D-121)."""
    db_file = tmp_path / "tables_schema.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit(
            "CREATE TABLE orgs ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "  slug TEXT NOT NULL UNIQUE, "
            "  name TEXT NOT NULL"
            ");"
        )
        adapter.execute_unit(
            "CREATE TABLE users ("
            "  id INTEGER NOT NULL, "
            "  org_id INTEGER NOT NULL, "
            "  email TEXT NOT NULL, "
            "  active INTEGER DEFAULT 1, "
            "  created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
            "  PRIMARY KEY (id, org_id), "
            "  FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE ON UPDATE RESTRICT"
            ");"
        )

        snapshot = introspect_sqlite(adapter)

        # Internal sqlite_sequence table is excluded (D-75)
        table_names = [t.name for t in snapshot.tables]
        assert "sqlite_sequence" not in table_names
        assert table_names == ["orgs", "users"]

        orgs_meta = next(t for t in snapshot.tables if t.name == "orgs")
        assert len(orgs_meta.columns) == 3
        slug_col = next(c for c in orgs_meta.columns if c.name == "slug")
        assert slug_col.nullable is False
        assert slug_col.data_type == "TEXT"

        users_meta = next(t for t in snapshot.tables if t.name == "users")
        assert len(users_meta.columns) == 5

        pk_cons = next(k for k in users_meta.constraints if k.type == "primary_key")
        assert pk_cons.columns == ["id", "org_id"]

        fk_cons = next(k for k in users_meta.constraints if k.type == "foreign_key")
        assert fk_cons.referenced_table == "orgs"
        assert fk_cons.columns == ["org_id"]
        assert fk_cons.on_delete == "CASCADE"
        assert fk_cons.on_update == "RESTRICT"


@pytest.mark.invariant("INV-05", "positive")
def test_introspect_views_triggers_and_indexes(tmp_path: pathlib.Path) -> None:
    """Introspect views, triggers, and partial/unique indexes."""
    db_file = tmp_path / "objects_schema.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE items (id INT PRIMARY KEY, name TEXT, active INT);")
        adapter.execute_unit("CREATE UNIQUE INDEX idx_items_name ON items(name);")
        adapter.execute_unit("CREATE INDEX idx_items_active ON items(id) WHERE active = 1;")
        adapter.execute_unit(
            "CREATE VIEW active_items AS SELECT id, name FROM items WHERE active = 1;"
        )
        adapter.execute_unit(
            "CREATE TRIGGER trg_item_ins AFTER INSERT ON items "
            "WHEN (NEW.active = 1) "
            "BEGIN "
            "  SELECT 1; "
            "END;"
        )

        snapshot = introspect_sqlite(adapter)

        # Check indexes
        items_meta = snapshot.tables[0]
        assert len(items_meta.indexes) >= 2
        uq_idx = next(i for i in items_meta.indexes if i.name == "idx_items_name")
        assert uq_idx.unique is True
        part_idx = next(i for i in items_meta.indexes if i.name == "idx_items_active")
        assert part_idx.partial is True

        # Check view
        assert len(snapshot.views) == 1
        assert snapshot.views[0].name == "active_items"
        view_cols = [c.name for c in snapshot.views[0].columns]
        assert "id" in view_cols
        assert "name" in view_cols

        # Check trigger
        assert len(snapshot.triggers) == 1
        trg = snapshot.triggers[0]
        assert trg.name == "trg_item_ins"
        assert trg.timing == "after"
        assert trg.events == ["insert"]
        assert trg.when_clause is not None
        assert "NEW.active = 1" in trg.when_clause


@pytest.mark.invariant("INV-05", "positive")
def test_schema_fingerprint_determinism_and_order_invariance(tmp_path: pathlib.Path) -> None:
    """Two databases with same schema in different creation order match fingerprints (D-75)."""
    db1 = tmp_path / "db1.db"
    db2 = tmp_path / "db2.db"

    # DB 1: Create table A then table B
    adapter1 = SqliteEngineAdapter(make_context(str(db1)))
    with adapter1:
        adapter1.execute_unit("CREATE TABLE alpha (id INT PRIMARY KEY, name TEXT);")
        adapter1.execute_unit("CREATE TABLE beta (id INT PRIMARY KEY, alpha_id INT);")
        adapter1.execute_unit("CREATE VIEW v_alpha AS SELECT id FROM alpha;")
        snap1 = introspect_sqlite(adapter1)

    # DB 2: Create table B then table A
    adapter2 = SqliteEngineAdapter(make_context(str(db2)))
    with adapter2:
        adapter2.execute_unit("CREATE TABLE beta (id INT PRIMARY KEY, alpha_id INT);")
        adapter2.execute_unit("CREATE TABLE alpha (id INT PRIMARY KEY, name TEXT);")
        adapter2.execute_unit("CREATE VIEW v_alpha AS SELECT id FROM alpha;")
        snap2 = introspect_sqlite(adapter2)

    assert snap1.schema_fingerprint == snap2.schema_fingerprint
    assert snap1.tables[0].object_fingerprint == snap2.tables[0].object_fingerprint
    assert snap1.tables[1].object_fingerprint == snap2.tables[1].object_fingerprint
    assert snap1.views[0].object_fingerprint == snap2.views[0].object_fingerprint


def test_schema_fingerprint_sensitivity_to_structural_changes(tmp_path: pathlib.Path) -> None:
    """Modifications to columns or foreign key actions alter fingerprint (D-121)."""
    base_db = tmp_path / "base.db"
    with SqliteEngineAdapter(make_context(str(base_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE CASCADE"
            ");"
        )
        base_snap = introspect_sqlite(adapter)

    # 1. Modify column
    mod_col_db = tmp_path / "mod_col.db"
    with SqliteEngineAdapter(make_context(str(mod_col_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE CASCADE, "
            "  extra TEXT"
            ");"
        )
        mod_col_snap = introspect_sqlite(adapter)
    assert mod_col_snap.schema_fingerprint != base_snap.schema_fingerprint

    # 2. Modify foreign key action (CASCADE -> SET NULL per D-121)
    mod_fk_db = tmp_path / "mod_fk.db"
    with SqliteEngineAdapter(make_context(str(mod_fk_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE SET NULL"
            ");"
        )
        mod_fk_snap = introspect_sqlite(adapter)
    assert mod_fk_snap.schema_fingerprint != base_snap.schema_fingerprint
    assert (
        mod_fk_snap.tables[0].object_fingerprint != base_snap.tables[0].object_fingerprint
        or mod_fk_snap.tables[1].object_fingerprint != base_snap.tables[1].object_fingerprint
    )
