"""Managed policy file loader, restrict-only validation, and fail-closed enforcement (D-140).

Enforces:
- System-wide policy controlled by an administrator:
  - Windows: %PROGRAMDATA%\\unsql\\policy.toml
  - Linux: /etc/unsql/policy.toml
  - macOS: /Library/Application Support/unsql/policy.toml
- Precedence: Level 2 in PROMPT.md §8.2 (directly below hard invariants).
- Restrict-only: allows ONLY 'deny' and 'ask' rules and a 'min_mode' floor.
- Rejection: any 'allow' rule or unknown key makes the file invalid.
- Fail closed: if the file exists but cannot be parsed or validated, UNSQL starts
  in ReadOnly mode and discloses why.
- Immutable floor: no user, project, or session setting can loosen it.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from unsql.policy.evaluator import PolicyRule
from unsql.policy.modes import ExecutionMode

DEFAULT_MANAGED_POLICY_PATHS: dict[str, Path] = {
    "win32": Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "unsql" / "policy.toml",
    "linux": Path("/etc/unsql/policy.toml"),
    "darwin": Path("/Library/Application Support/unsql/policy.toml"),
}

ALLOWED_TOP_LEVEL_KEYS: frozenset[str] = frozenset({"min_mode", "rules"})

ALLOWED_RULE_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "effect",
        "reason",
        "actor",
        "interface",
        "engine",
        "connection",
        "database",
        "schema",
        "object",
        "statement_kind",
        "risk_class",
        "environment_tag",
    }
)

VALID_MODES: frozenset[str] = frozenset({"read-only", "ask-on-mutation", "ask-on-elevated-risk"})

MODE_RESTRICTIVENESS: dict[ExecutionMode, int] = {
    "read-only": 3,
    "ask-on-mutation": 2,
    "ask-on-elevated-risk": 1,
}


class ManagedPolicyStatus(StrEnum):
    """Lifecycle and validation state of the managed policy file."""

    INACTIVE = "inactive"  # File does not exist
    VALID = "valid"  # Valid restrict-only policy loaded
    INVALID = "invalid"  # Malformed, unknown key, or contains allow (fail-closed to ReadOnly)


@dataclass(frozen=True)
class ManagedPolicy:
    """Loaded system-wide managed policy definition."""

    status: ManagedPolicyStatus
    path: Path | None = None
    rules: list[PolicyRule] = field(default_factory=list)
    min_mode: ExecutionMode | None = None
    fail_closed_reason: str | None = None

    @property
    def is_active(self) -> bool:
        return self.status != ManagedPolicyStatus.INACTIVE


def get_default_managed_policy_path() -> Path:
    """Resolve the platform-specific default path or test override."""
    env_override = os.environ.get("UNSQL_MANAGED_POLICY_PATH")
    if env_override:
        return Path(env_override)

    if sys.platform == "win32":
        program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        return Path(program_data) / "unsql" / "policy.toml"
    if sys.platform == "darwin":
        return DEFAULT_MANAGED_POLICY_PATHS["darwin"]
    return DEFAULT_MANAGED_POLICY_PATHS["linux"]


def clamp_mode_to_floor(
    requested_mode: ExecutionMode,
    floor: ExecutionMode | None,
) -> ExecutionMode:
    """Enforce the min_mode restriction floor from managed policy.

    Modes cannot be loosened past the floor. Higher restrictiveness values are safer.
    """
    if floor is None:
        return requested_mode

    requested_level = MODE_RESTRICTIVENESS.get(requested_mode, 3)
    floor_level = MODE_RESTRICTIVENESS.get(floor, 3)

    if requested_level < floor_level:
        return floor
    return requested_mode


def _normalize_mode(raw_mode: str) -> ExecutionMode | None:
    norm = raw_mode.strip().lower().replace("_", "-")
    if norm in VALID_MODES:
        return norm  # type: ignore[return-value]
    return None


def load_managed_policy(path: Path | None = None) -> ManagedPolicy:  # noqa: PLR0911, PLR0912
    """Load and validate the managed policy file per D-140.

    Fails closed into ReadOnly mode on any syntax error, unknown key, or allow rule.
    """
    target_path = path or get_default_managed_policy_path()

    if not target_path.exists():
        return ManagedPolicy(
            status=ManagedPolicyStatus.INACTIVE,
            path=target_path,
            rules=[],
            min_mode=None,
        )

    try:
        with open(target_path, "rb") as f:
            data = tomllib.load(f)
    except Exception as exc:
        return ManagedPolicy(
            status=ManagedPolicyStatus.INVALID,
            path=target_path,
            rules=[],
            min_mode="read-only",
            fail_closed_reason=(
                f"Managed policy file at '{target_path}' contains syntax errors: {exc}; "
                "starting in ReadOnly mode (fail closed per D-140)"
            ),
        )

    if not isinstance(data, dict):
        return ManagedPolicy(
            status=ManagedPolicyStatus.INVALID,
            path=target_path,
            rules=[],
            min_mode="read-only",
            fail_closed_reason=(
                f"Managed policy file at '{target_path}' root must be a table; "
                "starting in ReadOnly mode (fail closed per D-140)"
            ),
        )

    # Validate top-level keys
    unknown_top_keys = set(data.keys()) - ALLOWED_TOP_LEVEL_KEYS
    if unknown_top_keys:
        return ManagedPolicy(
            status=ManagedPolicyStatus.INVALID,
            path=target_path,
            rules=[],
            min_mode="read-only",
            fail_closed_reason=(
                f"Managed policy file at '{target_path}' contains unknown top-level keys: "
                f"{sorted(unknown_top_keys)}; starting in ReadOnly mode (fail closed per D-140)"
            ),
        )

    # Validate min_mode
    min_mode: ExecutionMode | None = None
    if "min_mode" in data:
        raw_min_mode = data["min_mode"]
        if not isinstance(raw_min_mode, str):
            return ManagedPolicy(
                status=ManagedPolicyStatus.INVALID,
                path=target_path,
                rules=[],
                min_mode="read-only",
                fail_closed_reason=(
                    f"Managed policy file at '{target_path}' has non-string 'min_mode'; "
                    "starting in ReadOnly mode (fail closed per D-140)"
                ),
            )
        min_mode = _normalize_mode(raw_min_mode)
        if min_mode is None:
            return ManagedPolicy(
                status=ManagedPolicyStatus.INVALID,
                path=target_path,
                rules=[],
                min_mode="read-only",
                fail_closed_reason=(
                    f"Managed policy file at '{target_path}' has invalid min_mode "
                    f"'{raw_min_mode}'; starting in ReadOnly mode (fail closed per D-140)"
                ),
            )

    # Validate rules
    rules_list: list[PolicyRule] = []
    if "rules" in data:
        raw_rules = data["rules"]
        if not isinstance(raw_rules, list):
            return ManagedPolicy(
                status=ManagedPolicyStatus.INVALID,
                path=target_path,
                rules=[],
                min_mode="read-only",
                fail_closed_reason=(
                    f"Managed policy file at '{target_path}' 'rules' must be a list; "
                    "starting in ReadOnly mode (fail closed per D-140)"
                ),
            )

        for idx, item in enumerate(raw_rules):
            if not isinstance(item, dict):
                return ManagedPolicy(
                    status=ManagedPolicyStatus.INVALID,
                    path=target_path,
                    rules=[],
                    min_mode="read-only",
                    fail_closed_reason=(
                        f"Managed policy file at '{target_path}' rule #{idx} must be a table; "
                        "starting in ReadOnly mode (fail closed per D-140)"
                    ),
                )

            unknown_rule_keys = set(item.keys()) - ALLOWED_RULE_KEYS
            if unknown_rule_keys:
                return ManagedPolicy(
                    status=ManagedPolicyStatus.INVALID,
                    path=target_path,
                    rules=[],
                    min_mode="read-only",
                    fail_closed_reason=(
                        f"Managed policy file at '{target_path}' rule #{idx} contains "
                        f"unknown keys: {sorted(unknown_rule_keys)}; "
                        "starting in ReadOnly mode (fail closed per D-140)"
                    ),
                )

            rule_id = str(item.get("id", f"managed.rule_{idx}"))
            effect = str(item.get("effect", "")).strip().lower()
            reason = str(item.get("reason", "Administrator managed policy"))

            if effect not in ("deny", "ask"):
                return ManagedPolicy(
                    status=ManagedPolicyStatus.INVALID,
                    path=target_path,
                    rules=[],
                    min_mode="read-only",
                    fail_closed_reason=(
                        f"Managed policy file at '{target_path}' rule '{rule_id}' has illegal "
                        f"effect '{effect}' (only 'deny' and 'ask' allowed, 'allow' is forbidden); "
                        "starting in ReadOnly mode (fail closed per D-140)"
                    ),
                )

            rule = PolicyRule(
                id=rule_id,
                effect=effect,  # type: ignore[arg-type]
                reason=reason,
                level=2,  # Level 2 in PROMPT.md §8.2
                actor=item.get("actor"),
                interface=item.get("interface"),
                engine=item.get("engine"),
                connection=item.get("connection"),
                database=item.get("database"),
                schema=item.get("schema"),
                object=item.get("object"),
                statement_kind=item.get("statement_kind"),
                risk_class=item.get("risk_class"),
                environment_tag=item.get("environment_tag"),
            )
            rules_list.append(rule)

    return ManagedPolicy(
        status=ManagedPolicyStatus.VALID,
        path=target_path,
        rules=rules_list,
        min_mode=min_mode,
        fail_closed_reason=None,
    )
