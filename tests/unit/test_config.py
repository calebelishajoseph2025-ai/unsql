"""Unit tests for versioned configuration, secret indirection, and migrations (D-33, D-69)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import tomli_w

from unsql.config import (
    compute_file_sha256,
    is_project_trusted,
    load_config,
    migrate_config_file,
    register_migration,
    resolve_secret_reference,
    trust_project,
)
from unsql.domain.errors import ConfigurationError, ErrorCode


def test_default_config_loading() -> None:
    cfg = load_config(user_config_dir=Path("/nonexistent"), project_dir=Path("/nonexistent"))
    assert cfg.get("schema_version") == "1.0"
    assert cfg.get("runtime.busy_timeout_ms") == 5000
    assert cfg.get("safety.safe_mode") is True
    assert cfg.get("privileged.enabled") is False


def test_user_config_layering(tmp_path: Path) -> None:
    user_dir = tmp_path / "user_cfg"
    user_dir.mkdir()
    user_file = user_dir / "config.toml"
    user_data = {
        "schema_version": "1.0",
        "runtime": {"busy_timeout_ms": 7500},
        "provider": {"active": "nvidia"},
    }
    with open(user_file, "wb") as f:
        tomli_w.dump(user_data, f)

    cfg = load_config(user_config_dir=user_dir, project_dir=Path("/nonexistent"))
    assert cfg.get("runtime.busy_timeout_ms") == 7500
    assert cfg.get("provider.active") == "nvidia"
    assert cfg.get("safety.safe_mode") is True  # preserved from default


def test_project_config_trust_lifecycle(tmp_path: Path) -> None:
    user_dir = tmp_path / "user_cfg"
    project_dir = tmp_path / "my_project"
    user_dir.mkdir()
    project_dir.mkdir()

    proj_file = project_dir / "unsql.toml"
    proj_data: dict[str, Any] = {
        "runtime": {"busy_timeout_ms": 12000},
        "privileged": {"enabled": True},  # Forbidden to be set by project config (D-110)
    }
    with open(proj_file, "wb") as f:
        tomli_w.dump(proj_data, f)

    # 1. Untrusted project is ignored
    assert not is_project_trusted(project_dir, user_config_dir=user_dir)
    cfg1 = load_config(user_config_dir=user_dir, project_dir=project_dir)
    assert cfg1.get("runtime.busy_timeout_ms") == 5000

    # 2. Trust project
    trust_project(project_dir, user_config_dir=user_dir)
    assert is_project_trusted(project_dir, user_config_dir=user_dir)

    cfg2 = load_config(user_config_dir=user_dir, project_dir=project_dir)
    assert cfg2.get("runtime.busy_timeout_ms") == 12000
    # Privileged must NOT be overridden by project config
    assert cfg2.get("privileged.enabled") is False

    # 3. Content modification automatically withdraws trust (D-69)
    proj_data["runtime"]["busy_timeout_ms"] = 15000
    with open(proj_file, "wb") as f:
        tomli_w.dump(proj_data, f)

    assert not is_project_trusted(project_dir, user_config_dir=user_dir)
    cfg3 = load_config(user_config_dir=user_dir, project_dir=project_dir)
    assert cfg3.get("runtime.busy_timeout_ms") == 5000


def test_env_var_overlay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UNSQL_RUNTIME__BUSY_TIMEOUT_MS", "8888")
    monkeypatch.setenv("UNSQL_PROVIDER__ACTIVE", "custom_endpoint")

    cfg = load_config(user_config_dir=tmp_path, project_dir=tmp_path)
    assert cfg.get("runtime.busy_timeout_ms") == 8888
    assert cfg.get("provider.active") == "custom_endpoint"


def test_explicit_overrides_have_highest_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("UNSQL_RUNTIME__BUSY_TIMEOUT_MS", "8888")
    cfg = load_config(
        user_config_dir=tmp_path,
        project_dir=tmp_path,
        overrides={"runtime": {"busy_timeout_ms": 3333}},
    )
    assert cfg.get("runtime.busy_timeout_ms") == 3333


def test_secret_reference_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_DB_PASS", "s3cur3p@ssw0rd")

    val1 = resolve_secret_reference("env:TEST_DB_PASS")
    assert val1 == "s3cur3p@ssw0rd"

    val2 = resolve_secret_reference("${TEST_DB_PASS}")
    assert val2 == "s3cur3p@ssw0rd"

    with pytest.raises(ConfigurationError, match="is not set"):
        resolve_secret_reference("env:NONEXISTENT_VAR_12345")


def test_plaintext_secret_rejection(tmp_path: Path) -> None:
    user_dir = tmp_path / "user_cfg"
    user_dir.mkdir()
    user_file = user_dir / "config.toml"

    # Raw plaintext password in sensitive key
    bad_data = {
        "auth": {"password": "raw_plaintext_password_123"},
    }
    with open(user_file, "wb") as f:
        tomli_w.dump(bad_data, f)

    with pytest.raises(ConfigurationError) as exc_info:
        load_config(user_config_dir=user_dir, project_dir=Path("/nonexistent"))

    assert exc_info.value.error_code == ErrorCode.CONFIG_PLAINTEXT_SECRET
    assert "Plaintext secret at" in str(exc_info.value)


def test_credential_shaped_value_rejection(tmp_path: Path) -> None:
    user_dir = tmp_path / "user_cfg"
    user_dir.mkdir()
    user_file = user_dir / "config.toml"

    # API key string in non-sensitive named key
    bad_data = {
        "endpoint": {"custom_param": "sk-1234567890abcdef1234567890"},
    }
    with open(user_file, "wb") as f:
        tomli_w.dump(bad_data, f)

    with pytest.raises(ConfigurationError) as exc_info:
        load_config(user_config_dir=user_dir, project_dir=Path("/nonexistent"))

    assert exc_info.value.error_code == ErrorCode.CONFIG_PLAINTEXT_SECRET
    assert "Credential-shaped string" in str(exc_info.value)


def test_migration_harness_happy_path(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    initial_data: dict[str, Any] = {
        "schema_version": "1.0",
        "runtime": {"busy_timeout_ms": 5000},
    }
    with open(config_file, "wb") as f:
        tomli_w.dump(initial_data, f)

    # Register migration 1.0 -> 1.1
    def migrate_1_0_to_1_1(data: dict[str, Any]) -> dict[str, Any]:
        data["runtime"]["query_timeout_ms"] = 30000
        return data

    register_migration("1.0", "1.1", migrate_1_0_to_1_1)

    migrated = migrate_config_file(config_file, target_version="1.1")
    assert migrated["schema_version"] == "1.1"
    assert migrated["runtime"]["query_timeout_ms"] == 30000

    # Verify backup exists
    backup_file = tmp_path / "config.toml.bak-1.0"
    assert backup_file.exists()


def test_migration_harness_failure_preserves_original(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    initial_data: dict[str, Any] = {
        "schema_version": "1.0",
        "runtime": {"busy_timeout_ms": 5000},
    }
    with open(config_file, "wb") as f:
        tomli_w.dump(initial_data, f)

    original_hash = compute_file_sha256(config_file)

    def failing_migration(_data: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("Migration script syntax error")

    register_migration("1.0", "1.2", failing_migration)

    with pytest.raises(ConfigurationError, match="Recovery instructions"):
        migrate_config_file(config_file, target_version="1.2")

    # Original file is preserved intact (D-69)
    assert compute_file_sha256(config_file) == original_hash
    # Backup was created
    assert (tmp_path / "config.toml.bak-1.0").exists()
