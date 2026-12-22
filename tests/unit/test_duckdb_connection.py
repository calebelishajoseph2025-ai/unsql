"""Unit tests for DuckDB connection parsing and configuration (Packet 24.2, D-165, D-167)."""

from __future__ import annotations

from unsql.engines.duckdb import (
    DuckDBConnectionConfig,
    diagnose_duckdb_driver,
    parse_duckdb_dsn,
)


def test_diagnose_duckdb_driver() -> None:
    diag = diagnose_duckdb_driver()
    assert diag.driver_available is True
    assert diag.driver_name == "duckdb"
    assert diag.healthy is True
    assert diag.driver_version is not None


def test_parse_duckdb_dsn_memory() -> None:
    config = parse_duckdb_dsn(":memory:")
    assert config.database == ":memory:"
    assert config.read_only is False
    assert config.config["enable_external_access"] is False
    assert config.config["lock_configuration"] is True

    config2 = parse_duckdb_dsn("duckdb:///:memory:")
    assert config2.database == ":memory:"
    assert config2.read_only is False
    assert config2.config["enable_external_access"] is False


def test_parse_duckdb_dsn_file() -> None:
    path = "C:/data/analytics.duckdb"
    config = parse_duckdb_dsn(f"duckdb:///{path}")
    assert config.database == path
    assert config.read_only is False
    assert config.config["enable_external_access"] is False
    assert config.config["lock_configuration"] is True


def test_parse_duckdb_dsn_readonly_flag() -> None:
    path = "C:/data/readonly.duckdb"
    config = parse_duckdb_dsn(f"duckdb:///{path}?read_only=true")
    assert config.database == path
    assert config.read_only is True

    config2 = parse_duckdb_dsn(path, read_only=True)
    assert config2.database == path
    assert config2.read_only is True


def test_duckdb_to_connection_context() -> None:
    config = DuckDBConnectionConfig(
        database=":memory:",
        read_only=False,
    )
    ctx = config.to_connection_context()
    assert ctx.engine == "duckdb"
    assert ctx.database_name == ":memory:"
    assert ctx.schema_name == "main"
    assert ctx.read_only is False
    assert ctx.capabilities.transactional_ddl is True
    assert ctx.capabilities.savepoints is False
    assert ctx.capabilities.cancellation is True
