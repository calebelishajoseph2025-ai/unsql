"""Integration tests for Microsoft SQL Server import and export conformance (Packet 20.8).

Verifies:
- Formula injection neutralization on CSV export (D-42, D-99).
- JSON export formatting and serialization.
- Transactional rollback on mid-batch DML errors ensuring zero partial writes (INV-04).
- Schema proposal mapping for T-SQL logical types (D-97).
"""

from __future__ import annotations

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
from unsql.engines.mssql import MSSQLConnectionConfig, MSSQLEngineAdapter
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.paths import PathPolicy
from unsql.io.schema_proposal import LogicalColumnType, sql_type_for_engine

MSSQL_HOST = "127.0.0.1"
MSSQL_PORT = 1433
MSSQL_PASS = os.environ.get("MSSQL_TEST_PASSWORD", "Unsql_MSSQL_Pass123!")


def _create_mssql_adapter() -> MSSQLEngineAdapter:
    os.environ["UNSQL_TEST_ALLOW_SA"] = "1"
    config = MSSQLConnectionConfig(
        host=MSSQL_HOST,
        port=MSSQL_PORT,
        user="sa",
        password=MSSQL_PASS,
        database="master",
        schema_name="dbo",
        trust_server_certificate=True,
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
        engine="mssql",
        server_version="2022",
        database_name="master",
        schema_name="dbo",
        role_name="sa",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:MSSQL_TEST_PASSWORD"},
    )
    return MSSQLEngineAdapter(context=context, config=config)


@pytest.fixture
def mssql_db() -> MSSQLEngineAdapter:
    ad = _create_mssql_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"SQL Server instance unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_csv_export_neutralizes_formula_injection(
    mssql_db: MSSQLEngineAdapter, tmp_path: Path
) -> None:
    """Exporting rows with formula prefixes in strings must neutralize them in CSV (D-42, D-99)."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_export_formula', 'U') IS NOT NULL "
        "DROP TABLE dbo.test_export_formula;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        """
        CREATE TABLE dbo.test_export_formula (
            id INT PRIMARY KEY,
            payload NVARCHAR(255) NOT NULL,
            val INT NOT NULL
        );
        """,
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_formula VALUES (1, '=cmd|'' /C calc''!A0', 100);",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_formula VALUES (2, '+12345_dangerous', 200);",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_formula VALUES (3, '@SUM(1,1)', 300);",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_formula VALUES (4, '-cmd|test', 350);",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_formula VALUES (5, 'Safe payload', 400);",
        raise_on_error=True,
    )
    mssql_db.commit()

    gw = _make_gateway(mssql_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql="SELECT id, payload, val FROM dbo.test_export_formula ORDER BY id ASC;",
        output_path="mssql_export.csv",
        export_format=ExportFormat.CSV,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    csv_text = rep.output_path.read_text(encoding="utf-8")
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)

    assert rows[0] == ["id", "payload", "val"]
    # Check that formulas are neutralized with leading apostrophe
    assert rows[1][1].startswith("'=")
    assert rows[2][1].startswith("'+")
    assert rows[3][1].startswith("'@")
    assert rows[4][1].startswith("'-")
    # Safe string is unmodified
    assert rows[5][1] == "Safe payload"


def test_json_export_conformance(mssql_db: MSSQLEngineAdapter, tmp_path: Path) -> None:
    """JSON export produces compliant structure without formula mangling (D-99)."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_export_json', 'U') IS NOT NULL DROP TABLE dbo.test_export_json;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        """
        CREATE TABLE dbo.test_export_json (
            id INT PRIMARY KEY,
            title NVARCHAR(100),
            active BIT
        );
        """,
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_json VALUES (1, 'Alpha', 1);",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_export_json VALUES (2, 'Beta', 0);",
        raise_on_error=True,
    )
    mssql_db.commit()

    gw = _make_gateway(mssql_db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql="SELECT id, title, active FROM dbo.test_export_json ORDER BY id ASC;",
        output_path="mssql_export.json",
        export_format=ExportFormat.JSON,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    data = json.loads(rep.output_path.read_text(encoding="utf-8"))
    assert len(data["rows"]) == 2
    assert data["rows"][0]["title"] == "Alpha"
    assert data["rows"][1]["title"] == "Beta"


def test_mid_batch_dml_rollback_on_conflict(mssql_db: MSSQLEngineAdapter) -> None:
    """Mid-batch error in a DML transaction cleanly rolls back all preceding rows (INV-04)."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_batch_users', 'U') IS NOT NULL DROP TABLE dbo.test_batch_users;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        """
        CREATE TABLE dbo.test_batch_users (
            user_id INT PRIMARY KEY,
            email NVARCHAR(100) NOT NULL UNIQUE
        );
        """,
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_batch_users VALUES (1, 'alice@example.com');",
        raise_on_error=True,
    )
    mssql_db.commit()

    # Begin batch import in transaction
    mssql_db.begin()
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_batch_users VALUES (2, 'bob@example.com');",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.test_batch_users VALUES (3, 'carol@example.com');",
        raise_on_error=True,
    )

    # Attempt to insert conflicting row (duplicate email)
    with pytest.raises(EngineError):
        mssql_db.execute_unit(
            "INSERT INTO dbo.test_batch_users VALUES (4, 'alice@example.com');",
            raise_on_error=True,
        )

    # Roll back transaction
    mssql_db.rollback()

    # Verify only initial row exists (bob and carol rolled back cleanly)
    res = mssql_db.execute_query(
        "SELECT user_id, email FROM dbo.test_batch_users ORDER BY user_id ASC;"
    )
    assert len(res.rows) == 1
    assert res.rows[0]["user_id"] == 1


def test_sql_type_proposal_for_mssql() -> None:
    """Logical types map to valid SQL Server / T-SQL storage types (D-97)."""
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "mssql") == "BIT"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "mssql") == "DATETIME2"
    assert sql_type_for_engine(LogicalColumnType.TEXT, "mssql") == "NVARCHAR(4000)"
    assert sql_type_for_engine(LogicalColumnType.REAL, "mssql") == "FLOAT"
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "mssql") in ("INT", "INTEGER")
    assert sql_type_for_engine(LogicalColumnType.DATE, "mssql") == "DATE"

    # Also test dialect aliases
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "tsql") == "BIT"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "sqlserver") == "DATETIME2"
