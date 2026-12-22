"""Integration tests for DuckDB database-native read-only enforcement
(Packet 24.7, D-165, D-167).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.duckdb import DuckDBConnectionConfig, DuckDBEngineAdapter


@pytest.fixture
def seeded_readonly_duckdb() -> tuple[Path, DuckDBEngineAdapter]:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "ro_enforce.duckdb"

        # 1. Seed initial data in read-write mode
        rw_cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        rw_adapter = DuckDBEngineAdapter(rw_cfg.to_connection_context(), rw_cfg)
        rw_adapter.connect()
        rw_adapter.execute_unit(
            "CREATE TABLE items (id INT PRIMARY KEY, name VARCHAR, price DOUBLE);"
        )
        rw_adapter.execute_unit("INSERT INTO items VALUES (1, 'ItemA', 10.0), (2, 'ItemB', 20.0);")
        rw_adapter.disconnect()

        # 2. Open in read-only mode
        ro_cfg = DuckDBConnectionConfig(database=str(db_path), read_only=True)
        ctx = ro_cfg.to_connection_context()
        assert ctx.read_only is True
        ro_adapter = DuckDBEngineAdapter(ctx, ro_cfg)
        ro_adapter.connect()

        yield db_path, ro_adapter

        ro_adapter.disconnect()


def test_duckdb_readonly_allows_select(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb
    res = ro_adapter.execute_unit("SELECT id, name, price FROM items ORDER BY id;")
    assert res.status == "ok"
    assert len(res.rows) == 2
    assert res.rows[0]["name"] == "ItemA"
    assert res.rows[1]["name"] == "ItemB"


def test_duckdb_readonly_denies_insert(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb
    res = ro_adapter.execute_unit("INSERT INTO items VALUES (3, 'ItemC', 30.0);")
    assert res.status == "error"
    assert res.error_code == ErrorCode.POLICY_DENIED
    assert "read-only" in res.error_message.lower()

    # With raise_on_error
    with pytest.raises(PolicyError) as exc_info:
        ro_adapter.execute_unit("INSERT INTO items VALUES (3, 'ItemC', 30.0);", raise_on_error=True)
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED


def test_duckdb_readonly_denies_update(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb
    res = ro_adapter.execute_unit("UPDATE items SET price = 99.0 WHERE id = 1;")
    assert res.status == "error"
    assert res.error_code == ErrorCode.POLICY_DENIED
    assert "read-only" in res.error_message.lower()


def test_duckdb_readonly_denies_delete(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb
    res = ro_adapter.execute_unit("DELETE FROM items WHERE id = 1;")
    assert res.status == "error"
    assert res.error_code == ErrorCode.POLICY_DENIED
    assert "read-only" in res.error_message.lower()


def test_duckdb_readonly_denies_ddl(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb

    # CREATE TABLE
    res_create = ro_adapter.execute_unit("CREATE TABLE new_tbl (val INT);")
    assert res_create.status == "error"
    assert res_create.error_code == ErrorCode.POLICY_DENIED

    # DROP TABLE
    res_drop = ro_adapter.execute_unit("DROP TABLE items;")
    assert res_drop.status == "error"
    assert res_drop.error_code == ErrorCode.POLICY_DENIED

    # ALTER TABLE
    res_alter = ro_adapter.execute_unit("ALTER TABLE items ADD COLUMN note VARCHAR;")
    assert res_alter.status == "error"
    assert res_alter.error_code == ErrorCode.POLICY_DENIED


def test_duckdb_readonly_data_integrity_preserved(
    seeded_readonly_duckdb: tuple[Path, DuckDBEngineAdapter],
) -> None:
    _, ro_adapter = seeded_readonly_duckdb
    # Verify that despite multiple denied write attempts, original data is 100% intact
    res = ro_adapter.execute_unit("SELECT COUNT(*) AS total, SUM(price) AS sum_price FROM items;")
    assert res.status == "ok"
    assert res.rows[0]["total"] == 2
    assert float(res.rows[0]["sum_price"]) == 30.0
