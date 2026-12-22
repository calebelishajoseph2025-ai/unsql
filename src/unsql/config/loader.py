"""Configuration loader, layering, secret indirection, and project trust (D-33, D-69).

Layering precedence (lowest to highest):
1. Default configuration
2. User configuration (<user config dir>/config.toml)
3. Project configuration (unsql.toml, if trusted)
4. Environment variables (UNSQL_ prefix, double-underscore for nesting)
5. Explicit keyword overrides
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platformdirs

from unsql.domain.errors import ConfigurationError, ErrorCode
from unsql.domain.redaction import SENSITIVE_KEY_PATTERNS, is_credential_shaped

try:
    import keyring
except ImportError:
    keyring = None  # type: ignore[assignment]

KEYRING_TARGET_PARTS = 2

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": "1.0",
    "runtime": {
        "busy_timeout_ms": 5000,
        "result_row_limit": 1000,
        "result_cell_limit_bytes": 65536,
    },
    "provider": {
        "active": "fake",
        "temperature": 0.0,
    },
    "safety": {
        "safe_mode": True,
        "require_typed_approval": True,
    },
    "privileged": {
        "enabled": False,
    },
    "audit": {
        "enabled": True,
    },
    "privacy": {
        "exclude_objects": [],
        "sensitive_columns": [],
    },
}


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of file contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def get_default_user_config_dir() -> Path:
    """Return default user configuration directory."""
    return Path(platformdirs.user_config_dir("unsql", appauthor=False))


def get_default_user_data_dir() -> Path:
    """Return default user data directory (D-135, D-137, D-138)."""
    if override := os.getenv("UNSQL_DATA_DIR"):
        return Path(override).expanduser().resolve()
    return Path(platformdirs.user_data_dir("unsql", appauthor=False))


def is_project_trusted(project_dir: Path, user_config_dir: Path | None = None) -> bool:
    """Check if project's unsql.toml is trusted via SHA-256 matching (D-69)."""
    cfg_dir = user_config_dir or get_default_user_config_dir()
    trust_file = cfg_dir / "trusted_projects.json"
    project_cfg = project_dir / "unsql.toml"

    if not project_cfg.exists() or not trust_file.exists():
        return False

    current_hash = compute_file_sha256(project_cfg)
    try:
        with open(trust_file, encoding="utf-8") as f:
            trusted = json.load(f)
        resolved_path = str(project_cfg.resolve())
        return bool(trusted.get(resolved_path) == current_hash)
    except Exception:
        return False


def trust_project(project_dir: Path, user_config_dir: Path | None = None) -> str:
    """Record current unsql.toml SHA-256 in trusted_projects.json (D-69)."""
    cfg_dir = user_config_dir or get_default_user_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    trust_file = cfg_dir / "trusted_projects.json"
    project_cfg = project_dir / "unsql.toml"

    if not project_cfg.exists():
        raise ConfigurationError(
            f"Cannot trust project: {project_cfg} does not exist",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    file_hash = compute_file_sha256(project_cfg)
    trusted: dict[str, str] = {}
    if trust_file.exists():
        try:
            with open(trust_file, encoding="utf-8") as f:
                trusted = json.load(f)
        except Exception:
            trusted = {}

    trusted[str(project_cfg.resolve())] = file_hash
    with open(trust_file, "w", encoding="utf-8") as f:
        json.dump(trusted, f, indent=2)

    return file_hash


def is_secret_reference(value: str) -> bool:
    """Return True if string is a valid secret indirection reference (D-33)."""
    val = value.strip()
    return (
        val.startswith("env:")
        or (val.startswith("${") and val.endswith("}"))
        or val.startswith("keyring:")
    )


def resolve_secret_reference(reference: str) -> str:
    """Resolve an indirect secret reference to its plaintext value (D-33)."""
    ref = reference.strip()
    if ref.startswith("env:"):
        var_name = ref[4:].strip()
        if var_name not in os.environ:
            raise ConfigurationError(
                f"Secret environment variable '{var_name}' is not set",
                error_code=ErrorCode.CONFIG_INVALID,
            )
        return os.environ[var_name]

    if ref.startswith("${") and ref.endswith("}"):
        var_name = ref[2:-1].strip()
        if var_name not in os.environ:
            raise ConfigurationError(
                f"Secret environment variable '{var_name}' is not set",
                error_code=ErrorCode.CONFIG_INVALID,
            )
        return os.environ[var_name]

    if ref.startswith("keyring:"):
        target = ref[8:].strip()
        parts = target.split("/", 1)
        if len(parts) != KEYRING_TARGET_PARTS:
            raise ConfigurationError(
                f"Invalid keyring reference format '{ref}'; expected 'keyring:service/user'",
                error_code=ErrorCode.CONFIG_INVALID,
            )
        service, username = parts
        if keyring is None:
            raise ConfigurationError(
                "keyring package is not installed; cannot resolve keyring secret reference",
                error_code=ErrorCode.CONFIG_INVALID,
            )

        val = keyring.get_password(service, username)
        if val is None:
            raise ConfigurationError(
                f"No secret found in keyring for service '{service}' user '{username}'",
                error_code=ErrorCode.CONFIG_INVALID,
            )
        return str(val)

    raise ConfigurationError(
        f"Invalid secret reference '{reference}'; expected 'env:NAME' or 'keyring:service/user'",
        error_code=ErrorCode.CONFIG_INVALID,
    )


def validate_no_plaintext_secrets(data: Any, path: str = "$") -> None:
    """Scan configuration tree and reject plaintext credentials (D-33)."""
    if isinstance(data, dict):
        for k, v in data.items():
            key_str = str(k).lower()
            subpath = f"{path}.{k}"
            is_sensitive_name = any(p in key_str for p in SENSITIVE_KEY_PATTERNS)
            if is_sensitive_name:
                if isinstance(v, str):
                    if not is_secret_reference(v):
                        msg = (
                            f"Plaintext secret at '{subpath}' is prohibited (D-33); "
                            "use 'env:VAR_NAME' or 'keyring:service/user'"
                        )
                        raise ConfigurationError(
                            msg,
                            error_code=ErrorCode.CONFIG_PLAINTEXT_SECRET,
                        )
                else:
                    msg = f"Sensitive key '{subpath}' must be a secret reference string"
                    raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_PLAINTEXT_SECRET)
            elif isinstance(v, str) and is_credential_shaped(v):
                msg = (
                    f"Credential-shaped string at '{subpath}' is prohibited in plaintext (D-33); "
                    "use 'env:VAR_NAME' or 'keyring:service/user'"
                )
                raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_PLAINTEXT_SECRET)
            else:
                validate_no_plaintext_secrets(v, subpath)

    elif isinstance(data, list):
        for i, item in enumerate(data):
            if isinstance(item, str) and is_credential_shaped(item):
                msg = (
                    f"Credential-shaped string in '{path}[{i}]' is prohibited in plaintext; "
                    "use an indirect reference"
                )
                raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_PLAINTEXT_SECRET)
            validate_no_plaintext_secrets(item, f"{path}[{i}]")


def _deep_merge(target: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge source dictionary into target dictionary."""
    result = dict(target)
    for k, v in source.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def _parse_env_overlays() -> dict[str, Any]:
    """Parse UNSQL_ environment variables with __ denoting nesting."""
    prefix = "UNSQL_"
    env_cfg: dict[str, Any] = {}
    for key, val in os.environ.items():
        if not key.startswith(prefix) or key.startswith("UNSQL_TEST_"):
            continue
        trimmed = key[len(prefix) :].lower()
        parts = trimmed.split("__")
        curr = env_cfg
        for p in parts[:-1]:
            curr = curr.setdefault(p, {})
        val_lower = val.lower()
        parsed_val: Any = val
        if val_lower in ("true", "1", "yes"):
            parsed_val = True
        elif val_lower in ("false", "0", "no"):
            parsed_val = False
        else:
            with contextlib.suppress(ValueError):
                parsed_val = int(val)
        curr[parts[-1]] = parsed_val
    return env_cfg


@dataclass(frozen=True)
class Config:
    """Immutable resolved configuration view."""

    data: dict[str, Any] = field(default_factory=dict)

    def get(self, path: str, default: Any = None) -> Any:
        """Access dotted path e.g. 'runtime.busy_timeout_ms'."""
        parts = path.split(".")
        curr: Any = self.data
        for p in parts:
            if not isinstance(curr, dict) or p not in curr:
                return default
            curr = curr[p]
        return curr

    def __getitem__(self, item: str) -> Any:
        return self.data[item]


def load_config(
    user_config_dir: Path | None = None,
    project_dir: Path | None = None,
    overrides: dict[str, Any] | None = None,
) -> Config:
    """Load and merge layered configuration (D-33, D-69)."""
    u_dir = user_config_dir or get_default_user_config_dir()
    p_dir = project_dir or Path.cwd()

    # Layer 1: Defaults
    merged = dict(DEFAULT_CONFIG)

    # Layer 2: User configuration file
    user_file = u_dir / "config.toml"
    if user_file.exists():
        with open(user_file, "rb") as f:
            user_data = tomllib.load(f)
        validate_no_plaintext_secrets(user_data, path="user_config")
        merged = _deep_merge(merged, user_data)

    # Layer 3: Project configuration file (only if trusted per D-69)
    project_file = p_dir / "unsql.toml"
    if project_file.exists() and is_project_trusted(p_dir, user_config_dir=u_dir):
        with open(project_file, "rb") as f:
            proj_data = tomllib.load(f)
        validate_no_plaintext_secrets(proj_data, path="project_config")
        # Invariant: privileged settings cannot be set by project config (D-110)
        if "privileged" in proj_data:
            del proj_data["privileged"]
        # Invariant: Project config cannot pin functions (D-124)
        if "trusted_functions" in proj_data:
            del proj_data["trusted_functions"]
        if "pinned_functions" in proj_data:
            del proj_data["pinned_functions"]
        # Invariant: Project config cannot enable dynamic SQL (D-120)
        if "allow_dynamic_sql" in proj_data:
            del proj_data["allow_dynamic_sql"]
        if "programmable" in proj_data and isinstance(proj_data["programmable"], dict):
            proj_data["programmable"].pop("allow_dynamic_sql", None)
        # Invariant: Project config cannot shrink privacy.exclude_objects (D-142)
        if "privacy" in proj_data and isinstance(proj_data["privacy"], dict):
            proj_ex = proj_data["privacy"].get("exclude_objects")
            if proj_ex is not None:
                user_ex = merged.get("privacy", {}).get("exclude_objects", [])
                unioned = list(dict.fromkeys(list(user_ex) + list(proj_ex)))
                proj_data["privacy"]["exclude_objects"] = unioned
        merged = _deep_merge(merged, proj_data)

    # Layer 4: Environment overlays
    env_data = _parse_env_overlays()
    validate_no_plaintext_secrets(env_data, path="env_config")
    merged = _deep_merge(merged, env_data)

    # Layer 5: Explicit overrides
    if overrides:
        validate_no_plaintext_secrets(overrides, path="overrides")
        merged = _deep_merge(merged, overrides)

    return Config(data=merged)
