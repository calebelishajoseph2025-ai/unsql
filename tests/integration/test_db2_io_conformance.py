"""Integration tests for IBM Db2 import and export conformance (Packet 21.8).

Verifies:
- Formula injection neutralization on CSV export (D-42, D-99).
- JSON export formatting and serialization (D-99).
- Transactional rollback on mid-batch DML errors ensuring zero partial writes (INV-04).
- Schema proposal mapping for Db2 logical types (D-97).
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
from unsql.domain.errors import EngineError
from unsql.domain.ids import ConnectionID
from unsql.engines.db2 import Db2ConnectionConfig, Db2EngineAdapter
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.paths import PathPolicy
from unsql.io.schema_proposal import LogicalColumnType, sql_type_for_engine


def _load_env_passwords() -> dict[str, str]:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    creds = {}
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            raw_line = line.strip()
            if "=" in raw_line and not raw_line.startswith("#"):
                k, v = raw_line.split("=", 1)
                creds[k.strip()] = v.strip()
    return creds


CREDS = _load_env_passwords()
DB2_PASS = CREDS.get("DB2_TEST_PASSWORD", os.environ.get("DB2_TEST_PASSWORD", "Unsql_Db2_Pass123!"))


def _create_db2_adapter() -> Db2EngineAdapter:
    os.environ["UNSQL_TEST_ALLOW_DB2INST1"] = "1"
    config = Db2ConnectionConfig(
        host="127.0.0.1",
        port=50000,
        user="db2inst1",
        password=DB2_PASS,
        database="unsqldb",
        schema_name="DB2INST1",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=True,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=True,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="db2",
        server_version="11.5",
        database_name="unsqldb",
        schema_name="DB2INST1",
        role_name="db2inst1",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:DB2_TEST_PASSWORD"},
    )
    return Db2EngineAdapter(context=context, config=config)


@pytest.fixture
def db2_db() -> Db2EngineAdapter:
    ad = _create_db2_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"Db2 instance unreachable: {exc}")
    yield ad
    ad.disconnect()


def _drop_table_quietly(adapter: Db2EngineAdapter, table_name: str) -> None:
    with contextlib.suppress(Exception):
        adapter.execute_unit(f"DROP TABLE {table_name}")
        adapter.commit()


def test_csv_export_neutralizes_formula_injection(db2_db: Db2EngineAdapter, tmp_path: Path) -> None:
    """Exporting rows with formula prefixes in strings must neutralize them in CSV (D-42, D-99)."""
    table = "test_export_formula"
    _drop_table_quietly(db2_db, table)

    db2_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            id INT NOT NULL PRIMARY KEY,
            payload VARCHAR(255) NOT NULL,
            val INT NOT NULL
        )
        """
    )
    db2_db.commit()

    db2_db.execute_unit(f"INSERT INTO {table} VALUES (1, '=cmd|'' /C calc''!A0', 100)")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (2, '+12345_dangerous', 200)")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (3, '@SUM(1,1)', 300)")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (4, '-cmd|test', 350)")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (5, 'Safe payload', 400)")
    db2_db.commit()

    gw = _make_gateway(db2_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, payload, val FROM {table} ORDER BY id ASC",
        output_path="db2_export.csv",
        export_format=ExportFormat.CSV,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    csv_text = rep.output_path.read_text(encoding="utf-8")
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)

    # In Db2 column names are uppercase
    header = [c.upper() for c in rows[0]]
    assert header == ["ID", "PAYLOAD", "VAL"]
    assert rep.neutralized_cells_count == 4

    # Formula cells are neutralized with leading single quote
    assert rows[1][1].startswith("'=")
    assert rows[2][1].startswith("'+")
    assert rows[3][1].startswith("'@")
    assert rows[4][1].startswith("'-")
    # Safe cell is not modified
    assert rows[5][1] == "Safe payload"

    _drop_table_quietly(db2_db, table)


def test_json_export_conformance(db2_db: Db2EngineAdapter, tmp_path: Path) -> None:
    """JSON export produces compliant structure without formula mangling (D-99)."""
    table = "test_export_json"
    _drop_table_quietly(db2_db, table)

    db2_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            id INT NOT NULL PRIMARY KEY,
            title VARCHAR(100) NOT NULL,
            score DECIMAL(5, 2) NOT NULL
        )
        """
    )
    db2_db.commit()

    db2_db.execute_unit(f"INSERT INTO {table} VALUES (1, 'Alpha', 95.50)")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (2, 'Beta', 88.25)")
    db2_db.commit()

    gw = _make_gateway(db2_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql=f"SELECT id, title, score FROM {table} ORDER BY id ASC",
        output_path="db2_export.json",
        export_format=ExportFormat.JSON,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    data = json.loads(rep.output_path.read_text(encoding="utf-8"))
    assert len(data["rows"]) == 2
    assert data["rows"][0]["TITLE"] == "Alpha"
    assert data["rows"][1]["TITLE"] == "Beta"

    _drop_table_quietly(db2_db, table)


def test_mid_batch_dml_rollback_on_conflict(db2_db: Db2EngineAdapter) -> None:
    """Mid-batch error in a DML transaction cleanly rolls back all preceding rows (INV-04)."""
    table = "test_batch_users"
    _drop_table_quietly(db2_db, table)

    db2_db.execute_unit(
        f"""
        CREATE TABLE {table} (
            user_id INT NOT NULL PRIMARY KEY,
            email VARCHAR(100) NOT NULL UNIQUE
        )
        """
    )
    db2_db.commit()

    db2_db.execute_unit(f"INSERT INTO {table} VALUES (1, 'alice@example.com')")
    db2_db.commit()

    # Begin batch import in transaction
    db2_db.begin()
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (2, 'bob@example.com')")
    db2_db.execute_unit(f"INSERT INTO {table} VALUES (3, 'carol@example.com')")

    # Attempt to insert conflicting row (duplicate email)
    with pytest.raises(EngineError):
        db2_db.execute_unit(
            f"INSERT INTO {table} VALUES (4, 'alice@example.com')",
            raise_on_error=True,
        )

    # Roll back transaction
    db2_db.rollback()

    # Verify only initial row exists (bob and carol rolled back cleanly)
    res = db2_db.execute_unit(f"SELECT user_id, email FROM {table} ORDER BY user_id ASC")
    assert len(res.rows) == 1
    assert res.rows[0]["USER_ID"] == 1

    _drop_table_quietly(db2_db, table)


def test_sql_type_proposal_for_db2() -> None:
    """Logical types map to valid Db2 storage types (D-97)."""
    assert sql_type_for_engine(LogicalColumnType.TEXT, "db2") == "VARCHAR(4000)"
    assert sql_type_for_engine(LogicalColumnType.REAL, "db2") == "DECIMAL(18, 6)"
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "db2") in ("INT", "INTEGER")
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "db2") == "BOOLEAN"
    assert sql_type_for_engine(LogicalColumnType.DATE, "db2") == "DATE"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "db2") == "TIMESTAMP"
