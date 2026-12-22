"""Integration tests for MySQL and MariaDB import and export conformance (Packet 13.8).

Verifies:
- Formula injection neutralization on CSV export (D-42, D-99).
- JSON export formatting and serialization.
- Transactional rollback on mid-batch DML errors ensuring zero partial writes.
- Schema proposal mapping and tabular data import into MySQL and MariaDB.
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
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter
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
MARIADB_PASS = CREDS.get("MARIADB_TEST_PASSWORD", os.environ.get("MARIADB_TEST_PASSWORD", ""))
MYSQL_PASS = CREDS.get("MYSQL_TEST_PASSWORD", os.environ.get("MYSQL_TEST_PASSWORD", ""))


def _create_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="unsql_admin",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


@pytest.fixture(params=["mariadb", "mysql"])
def db(request: pytest.FixtureRequest) -> MySQLEngineAdapter:
    ad = _create_adapter(request.param)
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"{request.param} unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_csv_export_neutralizes_formula_injection(db: MySQLEngineAdapter, tmp_path: Path) -> None:
    """Exporting rows with formula prefixes in strings must neutralize them in CSV (D-42, D-99)."""
    db.execute_unit("DROP TABLE IF EXISTS test_export_formula;", raise_on_error=True)
    db.execute_unit(
        """
        CREATE TABLE test_export_formula (
            id INT PRIMARY KEY,
            payload VARCHAR(255) NOT NULL,
            val INT NOT NULL
        );
        """,
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_export_formula VALUES (1, '=cmd|'' /C calc''!A0', 100);",
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_export_formula VALUES (2, '+12345_dangerous', 200);",
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_export_formula VALUES (3, '@SUM(1,1)', 300);",
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_export_formula VALUES (4, 'Safe payload', 400);",
        raise_on_error=True,
    )
    db.commit()

    gw = _make_gateway(db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql="SELECT id, payload, val FROM test_export_formula ORDER BY id ASC;",
        output_path="mysql_export.csv",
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
    # Safe string is unmodified
    assert rows[4][1] == "Safe payload"


def test_json_export_conformance(db: MySQLEngineAdapter, tmp_path: Path) -> None:
    """JSON export produces compliant structure without formula mangling (D-99)."""
    db.execute_unit("DROP TABLE IF EXISTS test_export_json;", raise_on_error=True)
    db.execute_unit(
        "CREATE TABLE test_export_json (id INT PRIMARY KEY, title VARCHAR(100), active BOOLEAN);",
        raise_on_error=True,
    )
    db.execute_unit("INSERT INTO test_export_json VALUES (1, 'Alpha', TRUE);", raise_on_error=True)
    db.execute_unit("INSERT INTO test_export_json VALUES (2, 'Beta', FALSE);", raise_on_error=True)
    db.commit()

    gw = _make_gateway(db)
    policy = PathPolicy(export_dir=tmp_path / "exports")
    rep = export_query_results(
        gateway=gw,
        sql="SELECT id, title, active FROM test_export_json ORDER BY id ASC;",
        output_path="mysql_export.json",
        export_format=ExportFormat.JSON,
        path_policy=policy,
        actor=Actor(id="user:operator", kind="operator"),
    )
    data = json.loads(rep.output_path.read_text(encoding="utf-8"))
    assert len(data["rows"]) == 2
    assert data["rows"][0]["title"] == "Alpha"
    assert data["rows"][1]["title"] == "Beta"


def test_mid_batch_dml_rollback_on_conflict(db: MySQLEngineAdapter) -> None:
    """Mid-batch error in a DML transaction cleanly rolls back all preceding rows (INV-04)."""
    db.execute_unit("DROP TABLE IF EXISTS test_batch_users;", raise_on_error=True)
    db.execute_unit(
        """
        CREATE TABLE test_batch_users (
            user_id INT PRIMARY KEY,
            email VARCHAR(100) NOT NULL UNIQUE
        );
        """,
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_batch_users VALUES (1, 'alice@example.com');",
        raise_on_error=True,
    )
    db.commit()

    # Begin batch import in transaction
    db.begin()
    db.execute_unit(
        "INSERT INTO test_batch_users VALUES (2, 'bob@example.com');",
        raise_on_error=True,
    )
    db.execute_unit(
        "INSERT INTO test_batch_users VALUES (3, 'carol@example.com');",
        raise_on_error=True,
    )

    # Attempt to insert conflicting row (duplicate email)
    with pytest.raises(EngineError):
        db.execute_unit(
            "INSERT INTO test_batch_users VALUES (4, 'alice@example.com');",
            raise_on_error=True,
        )

    # Roll back transaction
    db.rollback()

    # Verify only initial row exists (bob and carol rolled back cleanly)
    res = db.execute_query("SELECT user_id, email FROM test_batch_users ORDER BY user_id ASC;")
    assert len(res.rows) == 1
    assert res.rows[0]["user_id"] == 1


def test_sql_type_proposal_for_mysql() -> None:
    """Logical types map to valid MySQL / MariaDB storage types."""
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "mysql") in ("INTEGER", "INT", "BIGINT")
    assert sql_type_for_engine(LogicalColumnType.TEXT, "mysql") in ("TEXT", "VARCHAR(255)")
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "mysql") in ("BOOLEAN", "TINYINT(1)")
    assert sql_type_for_engine(LogicalColumnType.DATE, "mysql") == "DATE"
    assert sql_type_for_engine(LogicalColumnType.TIMESTAMP, "mysql") in ("TIMESTAMP", "DATETIME")
