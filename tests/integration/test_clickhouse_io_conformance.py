"""Integration tests for ClickHouse import and export conformance (Packet 22.8).

Verifies:
- Formula injection neutralization on CSV export (D-42, D-99).
- JSON export formatting and serialization (D-99).
- Batched insert execution on ClickHouse MergeTree tables.
- Schema proposal mapping for ClickHouse logical types (D-97).
"""

# ruff: noqa: S608

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
from pathlib import Path

import pytest

from tests.unit.test_io_import_executor import _make_gateway
from unsql.domain.contracts import Actor, ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.clickhouse import (
    ClickHouseConnectionConfig,
    ClickHouseEngineAdapter,
)
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.paths import PathPolicy
from unsql.io.schema_proposal import LogicalColumnType, sql_type_for_engine


def _get_ch_password() -> str:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("CLICKHOUSE_TEST_PASSWORD="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("CLICKHOUSE_TEST_PASSWORD", "")


CH_PASS = _get_ch_password()


def _create_clickhouse_adapter() -> ClickHouseEngineAdapter:
    config = ClickHouseConnectionConfig(
        host="127.0.0.1",
        port=8123,
        user="unsql_admin",
        password=CH_PASS,
        database="unsql_test_db",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=False,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="clickhouse",
        server_version="24.3",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:CLICKHOUSE_TEST_PASSWORD"},
    )
    return ClickHouseEngineAdapter(context=context, config=config, enforce_tickets=False)


@pytest.fixture
def ch_db() -> ClickHouseEngineAdapter:
    ad = _create_clickhouse_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"ClickHouse instance unreachable: {exc}")
    yield ad
    ad.disconnect()


def _drop_table_quietly(adapter: ClickHouseEngineAdapter, table_name: str) -> None:
    with contextlib.suppress(Exception):
        adapter.execute_unit(f"DROP TABLE IF EXISTS {table_name}")


@pytest.mark.real_engine
def test_csv_export_neutralizes_formula_injection(
    ch_db: ClickHouseEngineAdapter, tmp_path: Path
) -> None:
    """Exporting rows with formula prefixes in strings must neutralize them in CSV (D-42, D-99)."""
    table = "test_export_formula_ch"
    _drop_table_quietly(ch_db, table)

    ch_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            id UInt32,
            payload String,
            val Int32
        ) ENGINE = MergeTree ORDER BY id
        """
    )

    ch_db.execute_unit(f"INSERT INTO {table} VALUES (1, '=cmd|'' /C calc''!A0', 100)")
    ch_db.execute_unit(f"INSERT INTO {table} VALUES (2, '+12345_dangerous', 200)")
    ch_db.execute_unit(f"INSERT INTO {table} VALUES (3, '@SUM(1,1)', 300)")
    ch_db.execute_unit(f"INSERT INTO {table} VALUES (4, '-cmd|test', 350)")
    ch_db.execute_unit(f"INSERT INTO {table} VALUES (5, 'Safe payload', 400)")

    gw = _make_gateway(ch_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, payload, val FROM {table} ORDER BY id ASC",
        output_path="ch_export.csv",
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

    _drop_table_quietly(ch_db, table)


@pytest.mark.real_engine
def test_json_export_conformance(ch_db: ClickHouseEngineAdapter, tmp_path: Path) -> None:
    """JSON export produces compliant structure without formula mangling (D-99)."""
    table = "test_export_json_ch"
    _drop_table_quietly(ch_db, table)

    ch_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            id UInt32,
            title String,
            score Float64
        ) ENGINE = MergeTree ORDER BY id
        """
    )

    ch_db.execute_unit(f"INSERT INTO {table} VALUES (1, 'Alpha', 95.50)")
    ch_db.execute_unit(f"INSERT INTO {table} VALUES (2, 'Beta', 88.25)")

    gw = _make_gateway(ch_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, title, score FROM {table} ORDER BY id ASC",
        output_path="ch_export.json",
        export_format=ExportFormat.JSON,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    data = json.loads(rep.output_path.read_text(encoding="utf-8"))
    assert len(data["rows"]) == 2
    assert data["rows"][0]["title"] == "Alpha"
    assert data["rows"][1]["title"] == "Beta"

    _drop_table_quietly(ch_db, table)


@pytest.mark.real_engine
def test_batched_insert_conformance(ch_db: ClickHouseEngineAdapter) -> None:
    """Multi-row batched insert inserts multiple tuples in a single statement."""
    table = "test_batch_ch"
    _drop_table_quietly(ch_db, table)

    ch_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            id UInt32,
            sku String,
            amount Float64
        ) ENGINE = MergeTree ORDER BY id
        """
    )

    # Insert batch of 5 records
    batch_sql = (
        f"INSERT INTO {table} VALUES "
        f"(1, 'SKU-001', 10.50), "
        f"(2, 'SKU-002', 20.00), "
        f"(3, 'SKU-003', 35.75), "
        f"(4, 'SKU-004', 50.00), "
        f"(5, 'SKU-005', 99.99)"
    )
    res_batch = ch_db.execute_unit(batch_sql)
    assert res_batch.status == "ok"

    res = ch_db.execute_unit(f"SELECT id, sku, amount FROM {table} ORDER BY id ASC")
    assert res.status == "ok"
    assert len(res.rows) == 5
    assert res.rows[0]["sku"] == "SKU-001"
    assert res.rows[4]["sku"] == "SKU-005"

    _drop_table_quietly(ch_db, table)


def test_sql_type_proposal_for_clickhouse() -> None:
    """Logical types map to valid ClickHouse storage types (D-97)."""
    assert sql_type_for_engine(LogicalColumnType.TEXT, "clickhouse") == "String"
    assert sql_type_for_engine(LogicalColumnType.REAL, "clickhouse") == "Float64"
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "clickhouse") == "Int64"
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "clickhouse") == "Bool"
    assert sql_type_for_engine(LogicalColumnType.DATE, "clickhouse") == "Date32"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "clickhouse") == "DateTime64(3)"
