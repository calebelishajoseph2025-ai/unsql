"""Capability truth and concurrency tests for DuckDB (Packet 24.6, D-165, D-167)."""

# ruff: noqa: S603

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.capabilities import DUCKDB_CAPABILITIES
from unsql.engines.duckdb import DuckDBConnectionConfig, DuckDBEngineAdapter


def test_duckdb_capability_declaration_truth() -> None:
    assert DUCKDB_CAPABILITIES.engine_type == "duckdb"
    assert DUCKDB_CAPABILITIES.transactions is True
    # Honest capability truth per D-165: DuckDB does not support savepoints
    assert DUCKDB_CAPABILITIES.savepoints is False
    # DuckDB natively supports transactional DDL rollback
    assert DUCKDB_CAPABILITIES.ddl_transactions is True
    assert DUCKDB_CAPABILITIES.preview_rollback_safe is True
    assert DUCKDB_CAPABILITIES.cancellation is True
    assert DUCKDB_CAPABILITIES.write_observation is True
    assert DUCKDB_CAPABILITIES.read_only_transactions is True
    assert DUCKDB_CAPABILITIES.server_side_cursors is False
    assert DUCKDB_CAPABILITIES.default_schema == "main"


def test_duckdb_transactional_ddl_rollback_empirical() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "ddl_test.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        adapter = DuckDBEngineAdapter(cfg.to_connection_context(), cfg)
        adapter.connect()

        # DDL inside transaction
        adapter.begin()
        adapter.execute_unit("CREATE TABLE tbl_ddl (col1 INT);")
        adapter.execute_unit("INSERT INTO tbl_ddl VALUES (99);")
        adapter.rollback()

        # Confirm tbl_ddl does not exist
        res = adapter.execute_unit(
            "SELECT table_name FROM duckdb_tables() WHERE table_name = 'tbl_ddl';"
        )
        assert len(res.rows) == 0
        adapter.disconnect()


def test_duckdb_savepoint_refusal_empirical() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "sp_test.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        adapter = DuckDBEngineAdapter(cfg.to_connection_context(), cfg)
        adapter.connect()

        adapter.begin()
        # Savepoint methods must fail closed
        with pytest.raises(PolicyError) as exc_info:
            adapter.create_savepoint("sp1")
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "savepoints" in str(exc_info.value).lower()

        adapter.rollback()
        adapter.disconnect()


def test_duckdb_single_writer_concurrency_lock() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "locked.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        adapter = DuckDBEngineAdapter(cfg.to_connection_context(), cfg)
        adapter.connect()

        # Primary connection holds the write lock
        # Spawn secondary process attempting to open the same file for writing
        code = f"""
import duckdb
try:
    c = duckdb.connect(r'{db_path}')
    print('OPEN_SUCCESS')
except Exception as exc:
    print('OPEN_FAILED:', exc)
"""
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        assert "OPEN_FAILED" in proc.stdout or "cannot access" in proc.stdout.lower()

        adapter.disconnect()


def test_duckdb_cancellation_support() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "cancel_test.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        adapter = DuckDBEngineAdapter(cfg.to_connection_context(), cfg)
        adapter.connect()

        # conn.interrupt() is supported on raw connection
        assert hasattr(adapter.raw_connection, "interrupt")
        adapter.disconnect()
