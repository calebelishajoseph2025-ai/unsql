"""Tests for managed policy file loading and fail-closed enforcement (D-140).

Enforces:
- System-wide policy at %PROGRAMDATA%\\unsql\\policy.toml (Windows),
  /etc/unsql/policy.toml (Linux), /Library/Application Support/unsql/policy.toml (macOS)
- Sits at level 2 (directly below hard invariants)
- Restrict-only: allows ONLY 'deny' and 'ask' rules and a 'min_mode' floor
- Any 'allow' rule or unknown key makes the file invalid
- If file exists but is invalid or unparseable, fail closed into ReadOnly mode
- Cannot be loosened by user, project, or session layers
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import AnalyzedStatement, ResolvedTarget
from unsql.domain.errors import PolicyError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.evaluator import PolicyRule, evaluate_policy
from unsql.policy.managed import (
    ManagedPolicyStatus,
    clamp_mode_to_floor,
    get_default_managed_policy_path,
    load_managed_policy,
)
from unsql.runtime.gateway import ExecutionGateway


def _make_statement(
    risk_class: str = "bounded_write",
    table: str = "accounts",
) -> AnalyzedStatement:
    return AnalyzedStatement(
        step_id="stp_01HZX000000000000000000001",
        parsed_kind="UPDATE",
        statement_fingerprint="0" * 64,
        parameter_digest="1" * 64,
        action_fingerprint="2" * 64,
        resolved_targets=[ResolvedTarget(name=table, kind="table")],
        read_resources=[table],
        write_resources=[table],
        risk_class=risk_class,  # type: ignore[arg-type]
        analysis_confidence="full",
        effect_observability="observed",
        preview_rollback_safe=True,
        validation_findings=[],
    )


class TestManagedPolicyPaths:
    """Tests for platform-specific default path resolution and override."""

    def test_default_paths_per_platform(self) -> None:
        with (
            patch("sys.platform", "win32"),
            patch.dict(os.environ, {"PROGRAMDATA": r"C:\ProgramData"}),
        ):
            path = get_default_managed_policy_path()
            assert PureWindowsPath(path.as_posix()) == PureWindowsPath(
                r"C:\ProgramData\unsql\policy.toml"
            )

        with patch("sys.platform", "linux"):
            path = get_default_managed_policy_path()
            assert path == Path("/etc/unsql/policy.toml")

        with patch("sys.platform", "darwin"):
            path = get_default_managed_policy_path()
            assert path == Path("/Library/Application Support/unsql/policy.toml")

    def test_override_via_env_var(self, tmp_path: Path) -> None:
        custom = tmp_path / "custom_policy.toml"
        with patch.dict(os.environ, {"UNSQL_MANAGED_POLICY_PATH": str(custom)}):
            path = get_default_managed_policy_path()
            assert path == custom


class TestManagedPolicyLoading:
    """Tests for restrict-only parsing and validation."""

    def test_missing_file_returns_clean_inactive_policy(self, tmp_path: Path) -> None:
        missing = tmp_path / "nonexistent.toml"
        policy = load_managed_policy(missing)
        assert policy.status == ManagedPolicyStatus.INACTIVE
        assert policy.is_active is False
        assert policy.rules == []
        assert policy.min_mode is None
        assert policy.fail_closed_reason is None

    def test_valid_restrict_only_policy_with_deny_and_ask(self, tmp_path: Path) -> None:
        toml_content = """
min_mode = "ask-on-mutation"

[[rules]]
id = "managed.deny_production_drop"
effect = "deny"
reason = "Production drops are forbidden by administrator policy"
risk_class = "destructive_structural"
environment_tag = "production"

[[rules]]
id = "managed.ask_customer_data"
effect = "ask"
reason = "Customer table access requires confirmation"
object = "customers"
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")

        policy = load_managed_policy(policy_file)
        assert policy.status == ManagedPolicyStatus.VALID
        assert policy.is_active is True
        assert policy.min_mode == "ask-on-mutation"
        assert len(policy.rules) == 2

        # Both rules MUST be at Level 2 (managed policy level)
        for r in policy.rules:
            assert r.level == 2

        rule_drop = policy.rules[0]
        assert rule_drop.id == "managed.deny_production_drop"
        assert rule_drop.effect == "deny"
        assert rule_drop.risk_class == "destructive_structural"

        rule_cust = policy.rules[1]
        assert rule_cust.id == "managed.ask_customer_data"
        assert rule_cust.effect == "ask"
        assert rule_cust.object == "customers"

    def test_rejects_allow_rule_and_fails_closed(self, tmp_path: Path) -> None:
        toml_content = """
[[rules]]
id = "managed.illegal_allow"
effect = "allow"
reason = "Illegal allow rule in managed policy"
object = "orders"
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")

        policy = load_managed_policy(policy_file)
        assert policy.status == ManagedPolicyStatus.INVALID
        assert policy.is_active is True
        assert policy.min_mode == "read-only"
        assert "allow" in (policy.fail_closed_reason or "").lower()

    def test_rejects_unknown_top_level_key_and_fails_closed(self, tmp_path: Path) -> None:
        toml_content = """
min_mode = "ask-on-mutation"
unknown_setting = true

[[rules]]
id = "managed.deny_all"
effect = "deny"
reason = "Block"
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")

        policy = load_managed_policy(policy_file)
        assert policy.status == ManagedPolicyStatus.INVALID
        assert policy.min_mode == "read-only"
        assert "unknown_setting" in (policy.fail_closed_reason or "")

    def test_rejects_unknown_rule_key_and_fails_closed(self, tmp_path: Path) -> None:
        toml_content = """
[[rules]]
id = "managed.deny_all"
effect = "deny"
reason = "Block"
bypass_security = true
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")

        policy = load_managed_policy(policy_file)
        assert policy.status == ManagedPolicyStatus.INVALID
        assert policy.min_mode == "read-only"
        assert "bypass_security" in (policy.fail_closed_reason or "")

    def test_malformed_syntax_fails_closed_to_readonly(self, tmp_path: Path) -> None:
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text("this is not valid toml [[", encoding="utf-8")

        policy = load_managed_policy(policy_file)
        assert policy.status == ManagedPolicyStatus.INVALID
        assert policy.min_mode == "read-only"
        assert policy.fail_closed_reason is not None


class TestManagedPolicyEnforcement:
    """Tests proving that managed policy overrides lower layers and enforces min_mode."""

    def test_managed_deny_at_level_2_overrides_project_and_user_allow(self, tmp_path: Path) -> None:
        toml_content = """
[[rules]]
id = "managed.deny_customers_update"
effect = "deny"
reason = "Managed policy forbids updates to customers"
object = "customers"
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")
        managed = load_managed_policy(policy_file)

        # Lower-level user rule attempting to allow updates to customers
        user_allow_rule = PolicyRule(
            id="user.allow_customers",
            effect="allow",
            reason="User wants to allow customer updates",
            level=7,  # User-global level
            object="customers",
        )

        all_rules = [*managed.rules, user_allow_rule]
        stmt = _make_statement(table="customers")

        decision = evaluate_policy(stmt, custom_rules=all_rules)
        assert decision.effect == "deny"
        assert decision.winning_rule_id == "managed.deny_customers_update"

    def test_managed_min_mode_clamps_requested_mode(self) -> None:
        # Clamping to ask-on-mutation
        assert (
            clamp_mode_to_floor("ask-on-elevated-risk", floor="ask-on-mutation")
            == "ask-on-mutation"
        )
        assert clamp_mode_to_floor("ask-on-mutation", floor="ask-on-mutation") == "ask-on-mutation"
        assert clamp_mode_to_floor("read-only", floor="ask-on-mutation") == "read-only"

        # Clamping to read-only
        assert clamp_mode_to_floor("ask-on-elevated-risk", floor="read-only") == "read-only"
        assert clamp_mode_to_floor("ask-on-mutation", floor="read-only") == "read-only"
        assert clamp_mode_to_floor("read-only", floor="read-only") == "read-only"

        # None floor leaves mode intact
        assert clamp_mode_to_floor("ask-on-elevated-risk", floor=None) == "ask-on-elevated-risk"

    def test_gateway_enforces_managed_deny_and_fail_closed_mode(self, tmp_path: Path) -> None:
        db_path = tmp_path / "test.db"
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT);")
            conn.execute("INSERT INTO items VALUES (1, 'apple');")

        ctx = make_context(str(db_path))
        adapter = SqliteEngineAdapter(ctx)
        adapter.connect()

        # 1. Managed policy with deny rule
        toml_content = """
[[rules]]
id = "managed.deny_items_write"
effect = "deny"
reason = "Items table is protected by administrator"
object = "items"
"""
        policy_file = tmp_path / "policy.toml"
        policy_file.write_text(toml_content, encoding="utf-8")
        managed = load_managed_policy(policy_file)

        gateway = ExecutionGateway(adapter, managed_policy=managed)
        with pytest.raises(PolicyError) as exc_info:
            gateway.execute("UPDATE items SET name = 'banana' WHERE id = 1;")
        assert "Items table is protected by administrator" in str(exc_info.value)

        # 2. Invalid managed policy forces ReadOnly mode
        bad_policy_file = tmp_path / "bad_policy.toml"
        bad_policy_file.write_text("[[rules]]\neffect = 'allow'\n", encoding="utf-8")
        bad_managed = load_managed_policy(bad_policy_file)
        assert bad_managed.status == ManagedPolicyStatus.INVALID

        gateway_bad = ExecutionGateway(adapter, mode="ask-on-mutation", managed_policy=bad_managed)
        with pytest.raises(PolicyError) as exc_info2:
            gateway_bad.execute("UPDATE items SET name = 'orange' WHERE id = 1;")
        assert "read-only" in str(exc_info2.value).lower()
        adapter.disconnect()
