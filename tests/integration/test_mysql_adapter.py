"""Integration tests for MySQL and MariaDB Engine Adapter (Packets 13.2, 13.3, 13.6).

Verifies against real container instances:
- MariaDB 11.4 on 127.0.0.1:3307
- MySQL 8.4 on 127.0.0.1:3306
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter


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


def _create_mariadb_adapter() -> MySQLEngineAdapter:
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=3307,
        user="unsql_admin",
        password=MARIADB_PASS,
        database="unsql_test_db",
        engine_type="mariadb",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="mariadb",
        server_version="11.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:MARIADB_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


def _create_mysql_adapter() -> MySQLEngineAdapter:
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=3306,
        user="unsql_admin",
        password=MYSQL_PASS,
        database="unsql_test_db",
        engine_type="mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAW",
        engine="mysql",
        server_version="8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:MYSQL_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


@pytest.fixture(params=["mariadb", "mysql"])
def db_adapter(request: pytest.FixtureRequest) -> MySQLEngineAdapter:
    """Parametrized fixture providing connected adapters for both MariaDB and MySQL."""
    adapter = _create_mariadb_adapter() if request.param == "mariadb" else _create_mysql_adapter()

    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"Live {request.param} container not reachable: {exc}")

    yield adapter
    adapter.disconnect()


def test_connection_lifecycle_and_health(db_adapter: MySQLEngineAdapter) -> None:
    """Adapter connects, reports healthy status with low latency, and cleanly disconnects."""
    assert db_adapter.is_connected() is True
    health = db_adapter.health()
    assert health.ok is True
    assert health.latency_ms >= 0.0


def test_crud_and_query_execution(db_adapter: MySQLEngineAdapter) -> None:
    """Execute DDL, insert records with parameters, and query results as dict rows."""
    # 1. Clean setup
    db_adapter.execute_unit("DROP TABLE IF EXISTS test_products;", raise_on_error=True)
    db_adapter.execute_unit(
        """
        CREATE TABLE test_products (
            id INT PRIMARY KEY AUTO_INCREMENT,
            name VARCHAR(100) NOT NULL,
            price DECIMAL(10, 2) NOT NULL,
            active BOOLEAN DEFAULT TRUE
        );
        """,
        raise_on_error=True,
    )

    # 2. Insert with parameters
    db_adapter.execute_unit(
        "INSERT INTO test_products (name, price) VALUES (%s, %s);",
        ("Widget A", 19.99),
        raise_on_error=True,
    )
    db_adapter.execute_unit(
        "INSERT INTO test_products (name, price) VALUES (%s, %s);",
        ("Gadget B", 49.50),
        raise_on_error=True,
    )
    db_adapter.commit()

    # 3. Query
    res = db_adapter.execute_query("SELECT id, name, price FROM test_products ORDER BY id ASC;")
    assert len(res.rows) == 2
    assert res.rows[0]["name"] == "Widget A"
    assert float(res.rows[0]["price"]) == 19.99
    assert res.rows[1]["name"] == "Gadget B"


def test_transaction_rollback_and_savepoints(db_adapter: MySQLEngineAdapter) -> None:
    """DML transactions roll back cleanly, and savepoints allow partial rollbacks."""
    db_adapter.execute_unit("DROP TABLE IF EXISTS test_ledger;", raise_on_error=True)
    db_adapter.execute_unit(
        "CREATE TABLE test_ledger (id INT PRIMARY KEY, amount INT);",
        raise_on_error=True,
    )

    # 1. Full transaction rollback
    db_adapter.begin()
    db_adapter.execute_unit("INSERT INTO test_ledger VALUES (1, 100);", raise_on_error=True)
    db_adapter.rollback()

    check1 = db_adapter.execute_query("SELECT COUNT(*) AS cnt FROM test_ledger;")
    assert check1.rows[0]["cnt"] == 0

    # 2. Savepoint partial rollback
    db_adapter.begin()
    db_adapter.execute_unit("INSERT INTO test_ledger VALUES (2, 200);", raise_on_error=True)
    db_adapter.savepoint("sp_halfway")
    db_adapter.execute_unit("INSERT INTO test_ledger VALUES (3, 300);", raise_on_error=True)
    db_adapter.rollback_to_savepoint("sp_halfway")
    db_adapter.commit()

    check2 = db_adapter.execute_query("SELECT id FROM test_ledger ORDER BY id;")
    assert [r["id"] for r in check2.rows] == [2]


def test_schema_introspection_and_fingerprint(db_adapter: MySQLEngineAdapter) -> None:
    """Schema introspection discovers tables, columns, constraints, and produces SHA-256."""
    db_adapter.execute_unit("DROP TABLE IF EXISTS test_customers;", raise_on_error=True)
    db_adapter.execute_unit(
        """
        CREATE TABLE test_customers (
            cust_id INT PRIMARY KEY,
            email VARCHAR(255) NOT NULL UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """,
        raise_on_error=True,
    )

    snapshot = db_adapter.introspect_schema()
    table_names = [t.name for t in snapshot.tables]
    assert "test_customers" in table_names
    tbl = next(t for t in snapshot.tables if t.name == "test_customers")
    col_names = [c.name for c in tbl.columns]
    assert "cust_id" in col_names
    assert "email" in col_names
    assert len(snapshot.schema_fingerprint) == 64  # SHA-256 hash


def test_constraint_violation_error_mapping(db_adapter: MySQLEngineAdapter) -> None:
    """Duplicate primary key raises EngineError with ENGINE_CONSTRAINT_VIOLATION."""
    db_adapter.execute_unit("DROP TABLE IF EXISTS test_keys;", raise_on_error=True)
    db_adapter.execute_unit("CREATE TABLE test_keys (id INT PRIMARY KEY);", raise_on_error=True)
    db_adapter.execute_unit("INSERT INTO test_keys VALUES (1);", raise_on_error=True)
    db_adapter.commit()

    with pytest.raises(EngineError) as exc_info:
        db_adapter.execute_unit("INSERT INTO test_keys VALUES (1);", raise_on_error=True)

    assert "constraint violation" in str(exc_info.value).lower()
