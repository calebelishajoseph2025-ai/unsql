"""Additive configuration schema migration harness (D-33, D-69).

Rules:
- Versions are major.minor strings (e.g. '1.0', '1.1').
- Migrations are pure registered functions.
- Before migrating, the old file is copied to config.toml.bak-<old version>.
- Failed migrations leave the original untouched and report recovery instructions.
"""

from __future__ import annotations

import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import tomli_w

from unsql.domain.errors import ConfigurationError, ErrorCode

MigrationFunc = Callable[[dict[str, Any]], dict[str, Any]]

_MIGRATIONS: dict[tuple[str, str], MigrationFunc] = {}


def register_migration(from_version: str, to_version: str, func: MigrationFunc) -> None:
    """Register a pure migration function from one version to another."""
    _MIGRATIONS[(from_version, to_version)] = func


def get_migration_path(current: str, target: str) -> list[tuple[str, str]]:
    """Determine step-by-step migration sequence."""
    if current == target:
        return []

    # Direct migration
    if (current, target) in _MIGRATIONS:
        return [(current, target)]

    # Search paths (for multi-step)
    queue: list[list[str]] = [[current]]
    visited: set[str] = {current}

    while queue:
        path = queue.pop(0)
        node = path[-1]
        if node == target:
            return [(path[i], path[i + 1]) for i in range(len(path) - 1)]

        for u, v in _MIGRATIONS:
            if u == node and v not in visited:
                visited.add(v)
                queue.append([*path, v])

    raise ConfigurationError(
        f"No migration path registered from schema version '{current}' to '{target}'",
        error_code=ErrorCode.CONFIG_MIGRATION_FAILED,
    )


def migrate_config_data(
    data: dict[str, Any],
    target_version: str = "1.0",
) -> dict[str, Any]:
    """Apply registered migrations in-memory to config data dictionary."""
    current_version = str(data.get("schema_version", "1.0"))
    if current_version == target_version:
        return dict(data)

    steps = get_migration_path(current_version, target_version)
    result = dict(data)

    for from_v, to_v in steps:
        func = _MIGRATIONS[(from_v, to_v)]
        try:
            result = func(result)
            result["schema_version"] = to_v
        except Exception as exc:
            msg = (
                f"Failed executing configuration migration step from '{from_v}' to '{to_v}': {exc}"
            )
            raise ConfigurationError(
                msg,
                error_code=ErrorCode.CONFIG_MIGRATION_FAILED,
            ) from exc

    return result


def migrate_config_file(
    file_path: Path,
    target_version: str = "1.0",
) -> dict[str, Any]:
    """Migrate an on-disk TOML configuration file with backup protection (D-69)."""
    if not file_path.exists():
        raise ConfigurationError(
            f"Config file not found: {file_path}",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    with open(file_path, "rb") as f:
        data = tomllib.load(f)

    current_version = str(data.get("schema_version", "1.0"))
    if current_version == target_version:
        return data

    backup_path = file_path.with_name(f"{file_path.name}.bak-{current_version}")

    # Copy to backup before any migration attempt
    shutil.copy2(file_path, backup_path)

    try:
        migrated_data = migrate_config_data(data, target_version=target_version)
        # Write back migrated TOML atomically
        tmp_path = file_path.with_suffix(".tmp")
        with open(tmp_path, "wb") as f:
            tomli_w.dump(migrated_data, f)
        tmp_path.replace(file_path)
        return migrated_data
    except Exception as exc:
        recovery_msg = (
            f"Configuration migration from '{current_version}' to '{target_version}' failed: "
            f"{exc}. Original configuration was preserved intact at '{file_path}'. "
            f"Backup copy saved at '{backup_path}'. "
            f"Recovery instructions: verify syntax and key compatibility in '{file_path}' "
            f"or restore from backup '{backup_path}'."
        )
        raise ConfigurationError(
            recovery_msg,
            error_code=ErrorCode.CONFIG_MIGRATION_FAILED,
        ) from exc
