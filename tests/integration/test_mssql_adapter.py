"""Integration tests for Microsoft SQL Server adapter contract (Packet 20.3, 20.4, 20.6).

Verifies against live SQL Server 2022 container on 127.0.0.1:1433:
- Connect, disconnect, and health diagnosis.
- CRUD execution with parameter binding.
- Transactional atomicity and transactional DDL rollback (D-165).
- Savepoint lifecycle (SAVE TRANSACTION / ROLLBACK TRANSACTION).
- Catalog introspection: tables, columns, constraints, indexes, views, and SHA-256 fingerprinting.
- Statement timeouts and query cancellation via pyodbc.
- Deterministic error normalization to UNSQL ErrorCode taxonomy.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.mssql import (
    MSSQLConnectionConfig,
    MSSQLEngineAdapter,
    diagnose_mssql_connection,
    diagnose_mssql_driver,
)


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
MSSQL_PASS = CREDS.get("MSSQL_TEST_PASSWORD", os.environ.get("MSSQL_TEST_PASSWORD", ""))


def _create_mssql_adapter() -> MSSQLEngineAdapter:
    os.environ["UNSQL_TEST_ALLOW_SA"] = "1"
    config = MSSQLConnectionConfig(
        host="127.0.0.1",
        port=1433,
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
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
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
    """Fixture providing connected MSSQLEngineAdapter against live test instance."""
    adapter = _create_mssql_adapter()
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"Live SQL Server container not reachable: {exc}")
    yield adapter
    adapter.disconnect()


def test_driver_and_connection_diagnostics(mssql_db: MSSQLEngineAdapter) -> None:
    """Driver and connection health checks report operational status."""
    driver_diag = diagnose_mssql_driver()
    assert driver_diag.driver_available is True
    assert driver_diag.healthy is True
    assert any("sql server" in d.lower() for d in driver_diag.odbc_drivers)

    conn_health = diagnose_mssql_connection(mssql_db.config)
    assert conn_health.ok is True
    assert conn_health.latency_ms > 0
    assert "sql server" in conn_health.message.lower()


def test_crud_and_parameter_binding(mssql_db: MSSQLEngineAdapter) -> None:
    """Basic CRUD operations execute with ? and :named parameter binding."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_products', 'U') IS NOT NULL DROP TABLE dbo.test_products;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        """
        CREATE TABLE dbo.test_products (
            id INT PRIMARY KEY,
            name NVARCHAR(100) NOT NULL,
            price DECIMAL(10,2) NOT NULL
        );
        """,
        raise_on_error=True,
    )

    # Insert with positional params
    res1 = mssql_db.execute_unit(
        "INSERT INTO dbo.test_products (id, name, price) VALUES (?, ?, ?);",
        [1, "Widget A", 19.99],
        raise_on_error=True,
    )
    assert res1.status == "ok"
    assert res1.rows_affected == 1

    # Insert with named params
    res2 = mssql_db.execute_unit(
        "INSERT INTO dbo.test_products (id, name, price) VALUES (:id, :name, :price);",
        {"id": 2, "name": "Widget B", "price": 29.99},
        raise_on_error=True,
    )
    assert res2.status == "ok"
    assert res2.rows_affected == 1

    # Query
    qres = mssql_db.execute_query("SELECT id, name, price FROM dbo.test_products ORDER BY id ASC;")
    assert qres.status == "ok"
    assert len(qres.rows) == 2
    assert qres.rows[0]["name"] == "Widget A"
    assert qres.rows[1]["name"] == "Widget B"


def test_transactional_ddl_rollback(mssql_db: MSSQLEngineAdapter) -> None:
    """DDL operations wrap cleanly inside transactions and roll back (D-165)."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.tx_ddl_table', 'U') IS NOT NULL DROP TABLE dbo.tx_ddl_table;",
        raise_on_error=True,
    )

    mssql_db.begin()
    mssql_db.execute_unit(
        "CREATE TABLE dbo.tx_ddl_table (id INT PRIMARY KEY, val NVARCHAR(50));",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "INSERT INTO dbo.tx_ddl_table VALUES (1, 'temporary');",
        raise_on_error=True,
    )
    mssql_db.rollback()

    # Verify table does not exist
    check = mssql_db.execute_query(
        "SELECT COUNT(*) AS cnt FROM sys.tables WHERE name = 'tx_ddl_table';"
    )
    assert check.rows[0]["cnt"] == 0


def test_savepoint_lifecycle(mssql_db: MSSQLEngineAdapter) -> None:
    """SAVE TRANSACTION and ROLLBACK TRANSACTION isolate intermediate operations."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.sp_items', 'U') IS NOT NULL DROP TABLE dbo.sp_items;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "CREATE TABLE dbo.sp_items (id INT PRIMARY KEY, val NVARCHAR(50));",
        raise_on_error=True,
    )

    mssql_db.begin()
    mssql_db.execute_unit("INSERT INTO dbo.sp_items VALUES (1, 'initial');", raise_on_error=True)
    mssql_db.create_savepoint("sp1")
    mssql_db.execute_unit("INSERT INTO dbo.sp_items VALUES (2, 'doomed');", raise_on_error=True)
    mssql_db.rollback_savepoint("sp1")
    mssql_db.execute_unit("INSERT INTO dbo.sp_items VALUES (3, 'final');", raise_on_error=True)
    mssql_db.commit()

    res = mssql_db.execute_query("SELECT id FROM dbo.sp_items ORDER BY id ASC;")
    assert [r["id"] for r in res.rows] == [1, 3]


def test_schema_introspection_and_fingerprint(mssql_db: MSSQLEngineAdapter) -> None:
    """Schema introspection discovers tables, columns, constraints, and produces SHA-256."""
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_cust_orders', 'U') IS NOT NULL DROP TABLE dbo.test_cust_orders;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.test_customers', 'U') IS NOT NULL DROP TABLE dbo.test_customers;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        """
        CREATE TABLE dbo.test_customers (
            cust_id INT PRIMARY KEY,
            email NVARCHAR(255) NOT NULL UNIQUE,
            created_at DATETIME2 DEFAULT SYSDATETIME()
        );
        """,
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "CREATE INDEX idx_cust_created ON dbo.test_customers (created_at);",
        raise_on_error=True,
    )
    mssql_db.commit()

    snap = mssql_db.introspect()
    assert snap.connection_id == mssql_db.context.connection_id
    assert snap.schema_fingerprint

    t_cust = next((t for t in snap.tables if t.name == "test_customers"), None)
    assert t_cust is not None
    assert len(t_cust.columns) == 3
    col_names = [c.name for c in t_cust.columns]
    assert "cust_id" in col_names
    assert "email" in col_names
    assert "created_at" in col_names

    # Check constraints
    assert any(c.type == "primary_key" for c in t_cust.constraints)
    assert any(c.type == "unique" for c in t_cust.constraints)

    # Check indexes
    assert any(i.name == "idx_cust_created" for i in t_cust.indexes)


def test_statement_timeout(mssql_db: MSSQLEngineAdapter) -> None:
    """Statement exceeding timeout_ms raises EngineError with ENGINE_TIMEOUT."""
    with pytest.raises(EngineError) as exc_info:
        mssql_db.execute_unit(
            "WAITFOR DELAY '00:00:03';",
            timeout_ms=1000,
            raise_on_error=True,
        )
    assert exc_info.value.error_code == ErrorCode.ENGINE_TIMEOUT


def test_statement_cancellation(mssql_db: MSSQLEngineAdapter) -> None:
    """cancel() terminates in-flight query cleanly, raising ENGINE_CANCELLED."""

    def _cancel_later() -> None:
        time.sleep(0.2)
        mssql_db.cancel()

    t = threading.Thread(target=_cancel_later, daemon=True)
    t.start()

    try:
        with pytest.raises(EngineError) as exc_info:
            mssql_db.execute_unit("WAITFOR DELAY '00:00:03';", raise_on_error=True)
        assert exc_info.value.error_code in (
            ErrorCode.ENGINE_CANCELLED,
            ErrorCode.ENGINE_TIMEOUT,
        )
    finally:
        t.join(timeout=1.0)


def test_error_mapping_conformance(mssql_db: MSSQLEngineAdapter) -> None:
    """Driver errors map deterministically to UNSQL ErrorCode taxonomy."""
    # 1. Syntax error
    with pytest.raises(EngineError) as exc_syn:
        mssql_db.execute_unit("SELCT * FROM invalid_syntax;", raise_on_error=True)
    assert exc_syn.value.error_code == ErrorCode.ANALYSIS_UNPARSEABLE

    # 2. Missing object
    with pytest.raises(EngineError) as exc_tgt:
        mssql_db.execute_unit("SELECT * FROM non_existent_table_987;", raise_on_error=True)
    assert exc_tgt.value.error_code == ErrorCode.ANALYSIS_AMBIGUOUS_TARGET

    # 3. Duplicate key constraint
    mssql_db.execute_unit(
        "IF OBJECT_ID('dbo.pk_conflict_test', 'U') IS NOT NULL DROP TABLE dbo.pk_conflict_test;",
        raise_on_error=True,
    )
    mssql_db.execute_unit(
        "CREATE TABLE dbo.pk_conflict_test (id INT PRIMARY KEY);",
        raise_on_error=True,
    )
    mssql_db.execute_unit("INSERT INTO dbo.pk_conflict_test VALUES (1);", raise_on_error=True)
    with pytest.raises(EngineError) as exc_pk:
        mssql_db.execute_unit("INSERT INTO dbo.pk_conflict_test VALUES (1);", raise_on_error=True)
    assert exc_pk.value.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION
