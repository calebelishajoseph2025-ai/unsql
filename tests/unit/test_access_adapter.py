"""Unit tests for Microsoft Access (ACE/Jet SQL) engine adapter (D-165, D-167)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from unsql.domain.errors import ConfigurationError, EngineError, ErrorCode, ValidationError
from unsql.engines.access import (
    AccessConnectionConfig,
    AccessEngineAdapter,
    parse_access_dsn,
)

FIXTURES_DIR = Path(".unsql-local/access")
WORKING_DB = FIXTURES_DIR / "unsql_working.accdb"
SEED_DB = FIXTURES_DIR / "unsql_seed.accdb"
READONLY_DB = FIXTURES_DIR / "unsql_readonly.accdb"
CORRUPTED_DB = FIXTURES_DIR / "unsql_corrupted.accdb"


@pytest.fixture(autouse=True)
def ensure_fixtures() -> None:
    """Ensure working database fixture is cleanly copied from seed."""
    if SEED_DB.exists():
        shutil.copy2(SEED_DB, WORKING_DB)


def test_parse_access_dsn() -> None:
    """Test DSN parsing across URI schemes and direct paths."""
    cfg1 = parse_access_dsn("access:///C:/db/test.accdb")
    assert "test.accdb" in cfg1.database_path
    assert not cfg1.read_only

    cfg2 = parse_access_dsn("access://C:/db/test.accdb?read_only=true")
    assert cfg2.read_only

    cfg3 = parse_access_dsn("C:\\db\\test.accdb", read_only=True)
    assert cfg3.read_only
    assert "test.accdb" in cfg3.database_path

    odbc_str = cfg1.to_odbc_connection_string()
    assert "DRIVER={Microsoft Access Driver (*.mdb, *.accdb)}" in odbc_str
    assert "DBQ=" in odbc_str


def test_access_adapter_connect_and_ping() -> None:
    """Verify connection and health check against live working Access database."""
    if not WORKING_DB.exists():
        pytest.skip("Access working fixture not found")

    cfg = parse_access_dsn(str(WORKING_DB))
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    adapter.connect()
    assert adapter.is_connected() is True
    health = adapter.health_check()
    assert health.ok is True
    assert health.latency_ms >= 0
    adapter.disconnect()


def test_access_adapter_introspection() -> None:
    """Verify schema introspection captures seed tables and deterministic fingerprint."""
    if not WORKING_DB.exists():
        pytest.skip("Access working fixture not found")

    cfg = parse_access_dsn(str(WORKING_DB))
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    schema = adapter.introspect()
    assert len(schema.tables) >= 5
    table_names = {t.name.lower() for t in schema.tables}
    assert "customers" in table_names
    assert "orders" in table_names
    assert "order_items" in table_names
    assert "products" in table_names
    assert "employees" in table_names

    # Check fingerprint stability
    assert len(schema.schema_fingerprint) == 64  # SHA-256


def test_access_adapter_execute_query() -> None:
    """Verify query execution, row fetching, and column metadata."""
    if not WORKING_DB.exists():
        pytest.skip("Access working fixture not found")

    cfg = parse_access_dsn(str(WORKING_DB))
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    res = adapter.execute_unit("SELECT COUNT(*) AS total_count FROM customers;", _ticket_verified=True)
    assert len(res.rows) == 1
    assert res.rows[0]["total_count"] >= 100


def test_access_adapter_crosstab() -> None:
    """Verify Access native TRANSFORM ... PIVOT crosstab execution."""
    if not WORKING_DB.exists():
        pytest.skip("Access working fixture not found")

    cfg = parse_access_dsn(str(WORKING_DB))
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    sql = (
        "TRANSFORM Sum(order_items.qty * order_items.unit_price) "
        "SELECT Year(orders.order_date) AS [Year], Sum(order_items.qty * order_items.unit_price) AS [Total] "
        "FROM ((orders INNER JOIN order_items ON orders.order_id = order_items.order_id) "
        "INNER JOIN products ON order_items.prod_id = products.prod_id) "
        "GROUP BY Year(orders.order_date) "
        "PIVOT products.category"
    )
    res = adapter.execute_unit(sql, _ticket_verified=True)
    assert len(res.rows) > 0
    assert "Year" in res.columns
    assert "Total" in res.columns


def test_access_adapter_corrupted_file_error() -> None:
    """Verify corrupted .accdb raises clean EngineError without unhandled crash (M13)."""
    if not CORRUPTED_DB.exists():
        pytest.skip("Corrupted Access fixture not found")

    cfg = parse_access_dsn(str(CORRUPTED_DB))
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    with pytest.raises(EngineError) as exc_info:
        adapter.connect()
    assert exc_info.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED


def test_access_adapter_readonly_enforcement() -> None:
    """Verify read-only connection rejects mutations cleanly (M14)."""
    if not READONLY_DB.exists():
        pytest.skip("Readonly Access fixture not found")

    cfg = parse_access_dsn(str(READONLY_DB), read_only=True)
    ctx = cfg.to_connection_context()
    adapter = AccessEngineAdapter(ctx, cfg)

    # Reading works
    res = adapter.execute_unit("SELECT COUNT(*) AS cnt FROM customers;", _ticket_verified=True)
    assert res.rows[0]["cnt"] >= 100

    # Writing is rejected by database engine
    with pytest.raises(EngineError):
        adapter.execute_unit(
            "UPDATE customers SET country = 'Antarctica' WHERE cust_id = 1;",
            _ticket_verified=True,
            raise_on_error=True,
        )
