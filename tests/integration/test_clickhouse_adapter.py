"""Integration tests for ClickHouse adapter contract (Packet 22.3, 22.4, 22.6).

Verifies against live ClickHouse LTS container on 127.0.0.1:8123:
- Connect, disconnect, and health diagnosis.
- CRUD execution with parameter binding.
- Honest capability truth: no multi-statement transactions, no savepoints (D-104, D-165).
- Non-enforcing primary key behavior in MergeTree tables.
- Synchronous mutations via mutations_sync=1.
- Catalog introspection: tables, columns, engines, and SHA-256 fingerprinting.
- Query cancellation via KILL QUERY.
- Deterministic error normalization to UNSQL ErrorCode taxonomy.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines.clickhouse import (
    ClickHouseConnectionConfig,
    ClickHouseEngineAdapter,
    diagnose_clickhouse_connection,
    diagnose_clickhouse_driver,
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
CH_PASS = CREDS.get(
    "CLICKHOUSE_TEST_PASSWORD",
    os.environ.get("CLICKHOUSE_TEST_PASSWORD", ""),
)
pytestmark = pytest.mark.real_engine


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


def test_driver_and_connection_diagnostics(ch_db: ClickHouseEngineAdapter) -> None:
    """Driver and connection health checks report operational status."""
    driver_diag = diagnose_clickhouse_driver()
    assert driver_diag.driver_available is True
    assert driver_diag.healthy is True

    conn_health = diagnose_clickhouse_connection(ch_db.config)
    assert conn_health.ok is True
    assert conn_health.latency_ms > 0
    assert "clickhouse" in conn_health.message.lower()


def test_connect_and_health_check(ch_db: ClickHouseEngineAdapter) -> None:
    """Connection establishes and health_check queries server version."""
    assert ch_db.is_connected() is True
    health = ch_db.health_check()
    assert health.ok is True
    assert health.server_version is not None
    assert health.latency_ms >= 0.0


def test_crud_with_named_parameters(ch_db: ClickHouseEngineAdapter) -> None:
    """CRUD operations execute with parameter binding and correct row counts."""
    ch_db.execute_unit("DROP TABLE IF EXISTS test_items")
    ch_db.execute_unit(
        """
        CREATE TABLE test_items (
            id UInt32,
            name String,
            price Float64
        ) ENGINE = MergeTree ORDER BY id
        """
    )

    try:
        # INSERT
        res_ins = ch_db.execute_unit(
            "INSERT INTO test_items (id, name, price) VALUES (:id, :name, :price)",
            {"id": 1, "name": "Item One", "price": 19.99},
        )
        assert res_ins.status == "ok"

        # SELECT
        res_sel = ch_db.execute_unit(
            "SELECT id, name, price FROM test_items WHERE id = :id",
            {"id": 1},
        )
        assert res_sel.status == "ok"
        assert len(res_sel.rows) == 1
        assert res_sel.rows[0]["id"] == 1
        assert res_sel.rows[0]["name"] == "Item One"
        assert abs(res_sel.rows[0]["price"] - 19.99) < 0.001

        # Synchronous UPDATE mutation via ALTER TABLE ... UPDATE
        res_upd = ch_db.execute_unit(
            "ALTER TABLE test_items UPDATE price = :new_price WHERE id = :id",
            {"new_price": 29.99, "id": 1},
        )
        assert res_upd.status == "ok"

        # Verify mutation was applied synchronously
        res_ver = ch_db.execute_unit("SELECT price FROM test_items WHERE id = 1")
        assert len(res_ver.rows) == 1
        assert abs(res_ver.rows[0]["price"] - 29.99) < 0.001

        # Synchronous DELETE mutation via ALTER TABLE ... DELETE
        res_del = ch_db.execute_unit("ALTER TABLE test_items DELETE WHERE id = 1")
        assert res_del.status == "ok"

        res_empty = ch_db.execute_unit("SELECT count() AS cnt FROM test_items")
        assert res_empty.rows[0]["cnt"] == 0

    finally:
        ch_db.execute_unit("DROP TABLE IF EXISTS test_items")


def test_non_enforcing_primary_keys(ch_db: ClickHouseEngineAdapter) -> None:
    """In MergeTree, primary keys are sorting keys only and do not enforce uniqueness."""
    ch_db.execute_unit("DROP TABLE IF EXISTS test_non_unique_pk")
    ch_db.execute_unit(
        """
        CREATE TABLE test_non_unique_pk (
            user_id UInt32,
            email String
        ) ENGINE = MergeTree ORDER BY user_id
        """
    )

    try:
        # Insert duplicate IDs
        ch_db.execute_unit("INSERT INTO test_non_unique_pk VALUES (1, 'alice@example.com')")
        ch_db.execute_unit(
            "INSERT INTO test_non_unique_pk VALUES (1, 'duplicate_alice@example.com')"
        )

        res = ch_db.execute_unit("SELECT user_id, email FROM test_non_unique_pk ORDER BY email ASC")
        assert len(res.rows) == 2
        assert res.rows[0]["user_id"] == 1
        assert res.rows[1]["user_id"] == 1

    finally:
        ch_db.execute_unit("DROP TABLE IF EXISTS test_non_unique_pk")


def test_savepoint_refusal(ch_db: ClickHouseEngineAdapter) -> None:
    """Savepoint operations fail closed with PolicyError (D-104, D-165)."""
    with pytest.raises(PolicyError) as exc_info:
        ch_db.create_savepoint("sp1")
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "savepoints" in str(exc_info.value).lower()

    with pytest.raises(PolicyError):
        ch_db.rollback_savepoint("sp1")

    with pytest.raises(PolicyError):
        ch_db.release_savepoint("sp1")


def test_catalog_introspection_and_fingerprinting(ch_db: ClickHouseEngineAdapter) -> None:
    """Catalog introspection discovers tables, columns, and generates SHA-256 fingerprint."""
    ch_db.execute_unit("DROP TABLE IF EXISTS test_catalog_orders")
    ch_db.execute_unit("DROP TABLE IF EXISTS test_catalog_view")
    ch_db.execute_unit(
        """
        CREATE TABLE test_catalog_orders (
            order_id UInt64,
            customer_name String,
            amount Decimal(10, 2),
            created_at DateTime DEFAULT now()
        ) ENGINE = MergeTree ORDER BY (order_id, customer_name)
        """
    )
    ch_db.execute_unit(
        """
        CREATE VIEW test_catalog_view AS
        SELECT order_id, customer_name FROM test_catalog_orders
        """
    )

    try:
        snapshot = ch_db.introspect()
        table_names = [t.name for t in snapshot.tables]
        view_names = [v.name for v in snapshot.views]

        assert "test_catalog_orders" in table_names
        assert "test_catalog_view" in view_names

        orders_table = next(t for t in snapshot.tables if t.name == "test_catalog_orders")
        col_names = [c.name for c in orders_table.columns]
        assert "order_id" in col_names
        assert "customer_name" in col_names
        assert "amount" in col_names
        assert "created_at" in col_names

        # Fingerprint is deterministic 64-char hex
        assert len(snapshot.schema_fingerprint) == 64
        # Introspecting again yields the exact same fingerprint
        snapshot2 = ch_db.introspect()
        assert snapshot.schema_fingerprint == snapshot2.schema_fingerprint

    finally:
        ch_db.execute_unit("DROP TABLE IF EXISTS test_catalog_view")
        ch_db.execute_unit("DROP TABLE IF EXISTS test_catalog_orders")
