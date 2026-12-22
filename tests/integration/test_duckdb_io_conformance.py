"""Integration tests for DuckDB import and export conformance (Packet 24.8, D-165, D-167).

Verifies:
- Formula injection neutralization on CSV export (D-42, D-99).
- JSON export formatting and serialization (D-99).
- Batched insert execution on DuckDB.
- Schema proposal mapping for DuckDB logical types (D-97).
"""

# ruff: noqa: S608

from __future__ import annotations

import csv
import io
import json
import tempfile
from pathlib import Path

import pytest

from tests.unit.test_io_import_executor import _make_gateway
from unsql.domain.contracts import Actor
from unsql.engines.duckdb import DuckDBConnectionConfig, DuckDBEngineAdapter
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.paths import PathPolicy
from unsql.io.schema_proposal import LogicalColumnType, sql_type_for_engine


@pytest.fixture
def duckdb_io_adapter() -> DuckDBEngineAdapter:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "io_conformance.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        ctx = cfg.to_connection_context()
        adapter = DuckDBEngineAdapter(ctx, cfg)
        adapter.connect()
        yield adapter
        adapter.disconnect()


def test_duckdb_sql_type_mapping() -> None:
    assert sql_type_for_engine(LogicalColumnType.REAL, "duckdb") == "DOUBLE"
    assert sql_type_for_engine(LogicalColumnType.TEXT, "duckdb") == "VARCHAR"
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "duckdb") == "INTEGER"
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "duckdb") == "BOOLEAN"
    assert sql_type_for_engine(LogicalColumnType.DATE, "duckdb") == "DATE"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "duckdb") == "TIMESTAMP"


def test_csv_export_neutralizes_formula_injection_duckdb(
    duckdb_io_adapter: DuckDBEngineAdapter, tmp_path: Path
) -> None:
    table = "test_export_formula_duckdb"
    duckdb_io_adapter.execute_unit(f"CREATE TABLE {table} (id INT, payload VARCHAR, val INT);")
    duckdb_io_adapter.execute_unit(
        f"INSERT INTO {table} VALUES "
        f"(1, '=cmd|'' /C calc''!A0', 100), "
        f"(2, '+12345_dangerous', 200), "
        f"(3, '@SUM(1,1)', 300), "
        f"(4, '-cmd|test', 350), "
        f"(5, 'Safe payload', 400);"
    )

    gw = _make_gateway(duckdb_io_adapter)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, payload, val FROM {table} ORDER BY id ASC",
        output_path="duckdb_export.csv",
        export_format=ExportFormat.CSV,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    csv_text = rep.output_path.read_text(encoding="utf-8")
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)

    header = [c.lower() for c in rows[0]]
    assert header == ["id", "payload", "val"]
    assert rep.neutralized_cells_count == 4

    # Formula cells are neutralized with leading single quote
    assert rows[1][1].startswith("'=")
    assert rows[2][1].startswith("'+")
    assert rows[3][1].startswith("'@")
    assert rows[4][1].startswith("'-")
    # Safe cell is not modified
    assert rows[5][1] == "Safe payload"


def test_json_export_conformance_duckdb(
    duckdb_io_adapter: DuckDBEngineAdapter, tmp_path: Path
) -> None:
    table = "test_export_json_duckdb"
    duckdb_io_adapter.execute_unit(f"CREATE TABLE {table} (id INT, title VARCHAR, score DOUBLE);")
    duckdb_io_adapter.execute_unit(
        f"INSERT INTO {table} VALUES (1, 'Alpha', 95.50), (2, 'Beta', 88.25);"
    )

    gw = _make_gateway(duckdb_io_adapter)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, title, score FROM {table} ORDER BY id ASC",
        output_path="duckdb_export.json",
        export_format=ExportFormat.JSON,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    json_text = rep.output_path.read_text(encoding="utf-8")
    data = json.loads(json_text)

    assert isinstance(data, dict)
    rows = data["rows"]
    assert len(rows) == 2
    assert rows[0]["title"] == "Alpha"
    assert rows[0]["score"] == 95.50
    assert rows[1]["title"] == "Beta"


def test_duckdb_batched_insert_conformance(
    duckdb_io_adapter: DuckDBEngineAdapter,
) -> None:
    table = "test_batched_duckdb"
    duckdb_io_adapter.execute_unit(f"CREATE TABLE {table} (id INT, data VARCHAR);")

    batch_size = 25
    total_rows = 100
    for start_id in range(0, total_rows, batch_size):
        values = ", ".join(f"({i}, 'row_{i}')" for i in range(start_id, start_id + batch_size))
        res = duckdb_io_adapter.execute_unit(f"INSERT INTO {table} VALUES {values};")
        assert res.status == "ok"

    check = duckdb_io_adapter.execute_unit(f"SELECT COUNT(*) AS total FROM {table};")
    assert check.rows[0]["total"] == total_rows
