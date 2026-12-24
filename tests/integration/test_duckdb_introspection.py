"""Integration tests for DuckDB catalog introspection and schema fingerprinting
(Packet 24.4, D-165, D-167).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from unsql.engines.duckdb import (
    DuckDBConnectionConfig,
    DuckDBEngineAdapter,
)


@pytest.fixture
def duckdb_introspection_adapter() -> DuckDBEngineAdapter:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "introspection_test.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        ctx = cfg.to_connection_context()
        adapter = DuckDBEngineAdapter(ctx, cfg)
        adapter.connect()
        yield adapter
        adapter.disconnect()


def test_duckdb_introspection_tables_and_columns(
    duckdb_introspection_adapter: DuckDBEngineAdapter,
) -> None:
    # Set up schema
    duckdb_introspection_adapter.execute_unit(
        "CREATE TABLE departments ("
        "  dept_id INT PRIMARY KEY, "
        "  dept_name VARCHAR NOT NULL, "
        "  budget DOUBLE DEFAULT 1000.0"
        ");"
    )
    duckdb_introspection_adapter.execute_unit(
        "CREATE TABLE employees ("
        "  emp_id INT PRIMARY KEY, "
        "  dept_id INT, "
        "  full_name VARCHAR NOT NULL, "
        "  active BOOLEAN DEFAULT TRUE"
        ");"
    )
    duckdb_introspection_adapter.execute_unit(
        "CREATE VIEW active_employees AS "
        "SELECT emp_id, full_name, dept_id FROM employees WHERE active = true;"
    )

    snapshot = duckdb_introspection_adapter.introspect()

    assert len(snapshot.tables) == 2
    table_map = {t.name: t for t in snapshot.tables}

    # Verify departments
    assert "departments" in table_map
    dept = table_map["departments"]
    dept_pk = [c.columns for c in dept.constraints if c.type == "primary_key"]
    assert dept_pk == [["dept_id"]]
    dept_cols = {c.name: c for c in dept.columns}
    assert "dept_id" in dept_cols
    assert dept_cols["dept_id"].data_type.upper() in ("INTEGER", "INT", "INT4")
    assert "dept_name" in dept_cols
    assert "budget" in dept_cols

    # Verify employees
    assert "employees" in table_map
    emp = table_map["employees"]
    emp_pk = [c.columns for c in emp.constraints if c.type == "primary_key"]
    assert emp_pk == [["emp_id"]]
    emp_cols = {c.name: c for c in emp.columns}
    assert "emp_id" in emp_cols
    assert "full_name" in emp_cols
    assert "active" in emp_cols

    # Verify views
    assert len(snapshot.views) == 1
    assert snapshot.views[0].name == "active_employees"

    # Verify fingerprint determinism
    assert len(snapshot.schema_fingerprint) == 64
    snapshot2 = duckdb_introspection_adapter.introspect()
    assert snapshot2.schema_fingerprint == snapshot.schema_fingerprint

    # Verify drift detection: adding a column changes the fingerprint
    duckdb_introspection_adapter.execute_unit("ALTER TABLE employees ADD COLUMN title VARCHAR;")
    snapshot3 = duckdb_introspection_adapter.introspect()
    assert snapshot3.schema_fingerprint != snapshot.schema_fingerprint
    assert len(table_map["employees"].columns) + 1 == len(
        {t.name: t for t in snapshot3.tables}["employees"].columns
    )


def test_duckdb_introspection_binds_schema_name(
    duckdb_introspection_adapter: DuckDBEngineAdapter,
) -> None:
    adapter = duckdb_introspection_adapter
    adapter.execute_unit("""CREATE SCHEMA "team's data";""", raise_on_error=True)
    adapter.execute_unit(
        """CREATE TABLE "team's data".departments (id INT PRIMARY KEY);""",
        raise_on_error=True,
    )
    adapter.execute_unit(
        """CREATE INDEX department_id ON "team's data".departments (id);""",
        raise_on_error=True,
    )
    adapter.execute_unit(
        """CREATE VIEW "team's data".active AS SELECT * FROM "team's data".departments;""",
        raise_on_error=True,
    )

    snapshot = adapter.introspect("team's data")
    assert [table.name for table in snapshot.tables] == ["departments"]
    assert [column.name for column in snapshot.tables[0].columns] == ["id"]
    assert [c.columns for c in snapshot.tables[0].constraints if c.type == "primary_key"] == [["id"]]
    assert [index.name for index in snapshot.tables[0].indexes] == ["department_id"]
    assert [view.name for view in snapshot.views] == ["active"]
