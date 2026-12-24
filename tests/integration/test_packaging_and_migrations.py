"""Integration tests for Phase 15 packaging and migrations (D-54, D-147, D-167)."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from unsql.config.migrations import (
    get_migration_path,
    migrate_config_file,
    register_migration,
)
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ConfigurationError, EngineError
from unsql.domain.ids import ConnectionID
from unsql.engines.mssql import MSSQLConnectionConfig, MSSQLEngineAdapter
from unsql.engines.mysql import MySQLEngineAdapter
from unsql.engines.postgres import PostgresEngineAdapter


def test_missing_driver_actionable_errors() -> None:
    """When an engine driver is missing, connect() raises a clear, actionable install command."""
    ctx_pg = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="postgres",
        server_version="16.0",
        database_name="postgresql://user@localhost/db",
        schema_name="public",
        role_name="user",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )

    with patch("unsql.engines.postgres.psycopg", None):
        adapter_pg = PostgresEngineAdapter(ctx_pg)
        with pytest.raises(EngineError) as exc_pg:
            adapter_pg.connect()
        assert "pip install 'unsql[postgres]'" in str(exc_pg.value)

    with patch("unsql.engines.mysql.pymysql", None):
        adapter_mysql = MySQLEngineAdapter(ctx_pg)
        with pytest.raises(EngineError) as exc_mysql:
            adapter_mysql.connect()
        assert "pip install 'unsql[mysql]'" in str(exc_mysql.value)

    with patch("unsql.engines.mssql.pyodbc", None):
        adapter_mssql = MSSQLEngineAdapter(ctx_pg, MSSQLConnectionConfig(user="unsql_app"))
        with pytest.raises(EngineError) as exc_mssql:
            adapter_mssql.connect()
        assert "pip install 'unsql[mssql]'" in str(exc_mssql.value)


def test_config_migrations_additive_backup_and_rollback(tmp_path: Path) -> None:
    """Config file migration creates backup .bak copy and preserves original on failure."""
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        'schema_version = "1.0"\n[runtime]\nbusy_timeout_ms = 5000\n',
        encoding="utf-8",
    )

    # Register an additive migration from 1.0 to 1.1
    def add_audit_defaults(data: dict) -> dict:
        new_data = dict(data)
        new_data["audit"] = {"retention": "unlimited", "tombstones_enabled": True}
        return new_data

    register_migration("1.0", "1.1", add_audit_defaults)
    assert get_migration_path("1.0", "1.1") == [("1.0", "1.1")]

    migrated = migrate_config_file(config_file, target_version="1.1")
    assert migrated["schema_version"] == "1.1"
    assert migrated["audit"]["retention"] == "unlimited"

    # Backup was created
    bak_file = tmp_path / "config.toml.bak-1.0"
    assert bak_file.exists()
    assert 'schema_version = "1.0"' in bak_file.read_text(encoding="utf-8")

    # Register a failing migration to 1.2
    def bad_migration(_data: dict) -> dict:
        msg = "Intentional migration failure for rollback test"
        raise ValueError(msg)

    register_migration("1.1", "1.2", bad_migration)
    with pytest.raises(ConfigurationError) as exc_err:
        migrate_config_file(config_file, target_version="1.2")

    assert "Original configuration was preserved intact" in str(exc_err.value)
    assert 'schema_version = "1.1"' in config_file.read_text(encoding="utf-8")


@pytest.mark.release_artifacts
def test_release_artifacts_integrity_and_sha256() -> None:
    """Release directory contains wheel, sdist, Go binaries and matching SHA256SUMS.txt."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    dist_dir = repo_root / "dist"
    manifest_path = dist_dir / "SHA256SUMS.txt"

    assert manifest_path.exists(), "SHA256SUMS.txt missing in dist/"
    lines = manifest_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 6

    for line in lines:
        parts = line.split(maxsplit=1)
        assert len(parts) == 2
        expected_sha256, filename = parts[0], parts[1].strip()
        target_file = dist_dir / filename
        assert target_file.exists(), f"Artifact {filename} listed in manifest but missing on disk"
        actual_sha256 = hashlib.sha256(target_file.read_bytes()).hexdigest()
        assert actual_sha256 == expected_sha256, f"Hash mismatch for {filename}"


def test_license_compliance_all_free_software() -> None:
    """Dependencies in pyproject.toml are free software with zero proprietary runtimes (D-167)."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    pyproject_path = repo_root / "pyproject.toml"
    with open(pyproject_path, "rb") as f:
        data = tomllib.load(f)

    # Core dependencies
    core_deps = [
        d.split(">=")[0].split("==")[0].split("[")[0].strip()
        for d in data["project"]["dependencies"]
    ]
    for dep in core_deps:
        assert dep in ("pydantic", "sqlglot", "httpx", "platformdirs", "tomli-w")

    # Optional engine extras
    extras = data["project"]["optional-dependencies"]
    assert "postgres" in extras
    assert "mysql" in extras
    assert "oracle" in extras
    assert "mssql" in extras
    assert "db2" in extras
    assert "clickhouse" in extras
    assert "duckdb" in extras
    assert "mcp" in extras
    assert "keyring" in extras
