"""Unit tests for schema drift detection and reporting.

Enforces D-75, D-121, and INV-05.
"""

from __future__ import annotations

import pathlib

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.engines.drift import detect_schema_drift
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.sqlite import SqliteEngineAdapter


def make_context(
    db_path: str = ":memory:",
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
def test_drift_identical_snapshots(tmp_path: pathlib.Path) -> None:
    """Identical schemas produce has_drift=False and empty diff collections."""
    db = tmp_path / "identical.db"
    with SqliteEngineAdapter(make_context(str(db))) as adapter:
        adapter.execute_unit("CREATE TABLE items (id INT PRIMARY KEY, name TEXT);")
        snap1 = introspect_sqlite(adapter)
        snap2 = introspect_sqlite(adapter)

    report = detect_schema_drift(snap1, snap2)
    assert report.has_drift is False
    assert report.base_fingerprint == report.target_fingerprint
    assert len(report.added_resources) == 0
    assert len(report.removed_resources) == 0
    assert len(report.modified_resources) == 0


def test_drift_table_added_and_removed(tmp_path: pathlib.Path) -> None:
    """Adding or dropping tables is captured under added_resources and removed_resources."""
    db1 = tmp_path / "drift1.db"
    db2 = tmp_path / "drift2.db"

    with SqliteEngineAdapter(make_context(str(db1))) as a1:
        a1.execute_unit("CREATE TABLE users (id INT PRIMARY KEY);")
        snap1 = introspect_sqlite(a1)

    with SqliteEngineAdapter(make_context(str(db2))) as a2:
        a2.execute_unit("CREATE TABLE orders (id INT PRIMARY KEY);")
        snap2 = introspect_sqlite(a2)

    report = detect_schema_drift(snap1, snap2)
    assert report.has_drift is True
    assert "table:orders" in report.added_resources
    assert "table:users" in report.removed_resources


def test_drift_column_alterations(tmp_path: pathlib.Path) -> None:
    """Column addition, removal, and type/nullable modifications are detailed."""
    db1 = tmp_path / "base_col.db"
    db2 = tmp_path / "mod_col.db"

    with SqliteEngineAdapter(make_context(str(db1))) as a1:
        a1.execute_unit("CREATE TABLE person (id INT PRIMARY KEY, age INT, bio TEXT);")
        snap1 = introspect_sqlite(a1)

    with SqliteEngineAdapter(make_context(str(db2))) as a2:
        # bio removed, email added, age changed to TEXT NOT NULL
        a2.execute_unit("CREATE TABLE person (id INT PRIMARY KEY, age TEXT NOT NULL, email TEXT);")
        snap2 = introspect_sqlite(a2)

    report = detect_schema_drift(snap1, snap2)
    assert report.has_drift is True
    assert len(report.modified_resources) == 1

    table_drift = report.modified_resources[0]
    assert table_drift.name == "person"
    assert table_drift.change_type == "modified"

    details_str = " ".join(table_drift.details)
    assert "column added: email" in details_str
    assert "column removed: bio" in details_str
    assert "column type changed: age INT -> TEXT" in details_str
    assert "column nullable changed: age True -> False" in details_str


@pytest.mark.invariant("INV-05", "positive")
def test_drift_foreign_key_action_alterations(tmp_path: pathlib.Path) -> None:
    """Foreign key referential action changes (D-121) are detected in drift."""
    db1 = tmp_path / "fk_base.db"
    db2 = tmp_path / "fk_mod.db"

    with SqliteEngineAdapter(make_context(str(db1))) as a1:
        a1.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        a1.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  parent_id INT REFERENCES parent(id) ON DELETE CASCADE"
            ");"
        )
        snap1 = introspect_sqlite(a1)

    with SqliteEngineAdapter(make_context(str(db2))) as a2:
        a2.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        a2.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  parent_id INT REFERENCES parent(id) ON DELETE SET NULL"
            ");"
        )
        snap2 = introspect_sqlite(a2)

    report = detect_schema_drift(snap1, snap2)
    assert report.has_drift is True
    child_drift = next(d for d in report.modified_resources if d.name == "child")
    details_str = " ".join(child_drift.details)
    assert "foreign key on_delete changed" in details_str
    assert "CASCADE -> SET NULL" in details_str


def test_drift_views_and_triggers(tmp_path: pathlib.Path) -> None:
    """Changes to views and triggers are detected in drift."""
    db1 = tmp_path / "view_trg1.db"
    db2 = tmp_path / "view_trg2.db"

    with SqliteEngineAdapter(make_context(str(db1))) as a1:
        a1.execute_unit("CREATE TABLE docs (id INT PRIMARY KEY, title TEXT);")
        a1.execute_unit("CREATE VIEW v_docs AS SELECT id FROM docs;")
        a1.execute_unit("CREATE TRIGGER trg_doc AFTER INSERT ON docs BEGIN SELECT 1; END;")
        snap1 = introspect_sqlite(a1)

    with SqliteEngineAdapter(make_context(str(db2))) as a2:
        a2.execute_unit("CREATE TABLE docs (id INT PRIMARY KEY, title TEXT);")
        a2.execute_unit("CREATE VIEW v_docs AS SELECT id, title FROM docs;")
        a2.execute_unit("CREATE TRIGGER trg_doc AFTER INSERT ON docs BEGIN SELECT 2; END;")
        snap2 = introspect_sqlite(a2)

    report = detect_schema_drift(snap1, snap2)
    assert report.has_drift is True
    kinds = {d.kind for d in report.modified_resources}
    assert "view" in kinds
    assert "trigger" in kinds
