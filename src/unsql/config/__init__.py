"""Versioned configuration, layering, secret references, and migration harness (Rank 1)."""

from __future__ import annotations

from unsql.config.loader import (
    DEFAULT_CONFIG,
    Config,
    compute_file_sha256,
    get_default_user_config_dir,
    get_default_user_data_dir,
    is_project_trusted,
    is_secret_reference,
    load_config,
    resolve_secret_reference,
    trust_project,
    validate_no_plaintext_secrets,
)
from unsql.config.migrations import (
    get_migration_path,
    migrate_config_data,
    migrate_config_file,
    register_migration,
)

__all__ = [
    "DEFAULT_CONFIG",
    "Config",
    "compute_file_sha256",
    "get_default_user_config_dir",
    "get_default_user_data_dir",
    "get_migration_path",
    "is_project_trusted",
    "is_secret_reference",
    "load_config",
    "migrate_config_data",
    "migrate_config_file",
    "register_migration",
    "resolve_secret_reference",
    "trust_project",
    "validate_no_plaintext_secrets",
]
