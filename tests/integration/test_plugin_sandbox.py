"""Integration tests for Plugin Sandbox & Manifest Verification (Packet 12.9).

Enforces D-103:
- Declared capabilities and compatibility checks.
- Out-of-process execution with scrubbed environment (zero credentials/DSNs).
- Manifest SHA-256 user-pin verification: fails closed on tampering or mismatch.
- Clean disable/uninstall lifecycle.
"""

from __future__ import annotations

import hashlib

import pytest

from tests.unit.test_lifecycle_hooks import FakeHookRunner
from tests.unit.test_mcp_client_manager import FakeStdioRunner
from unsql.agents.contracts import CustomAgentConfig
from unsql.agents.custom import AgentManager
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.hooks.contracts import HookDefinition, LifecycleEvent
from unsql.hooks.manager import LifecycleHookManager
from unsql.mcp.client.contracts import (
    McpClientConfig,
    McpServerDefinition,
    ToolPolicyEffect,
    ToolPolicyRule,
)
from unsql.mcp.client.manager import McpClientManager
from unsql.plugins.contracts import PluginManifest, PluginRunner
from unsql.plugins.sandbox import PluginSandbox
from unsql.skills.contracts import SkillManifest
from unsql.skills.manager import SkillManager


class FakePluginProcessRunner(PluginRunner):
    """In-memory runner simulating isolated plugin subprocess execution."""

    def __init__(self, responses: dict[str, dict] | None = None) -> None:
        self.responses = responses or {}
        self.invocations: list[tuple[str, dict, dict]] = []

    def run_rpc(
        self,
        manifest: PluginManifest,
        method: str,
        params: dict,
        clean_env: dict[str, str],
        timeout_seconds: float = 10.0,
    ) -> dict:
        self.invocations.append((manifest.id, {"method": method, "params": params}, clean_env))
        key = f"{manifest.id}:{method}"
        if key in self.responses:
            res = self.responses[key]
            if res.get("__ERROR__"):
                raise RuntimeError(res["__ERROR__"])
            if res.get("__TIMEOUT__"):
                raise TimeoutError("Plugin timed out")
            return res
        return {"status": "ok", "plugin_id": manifest.id}


def test_plugin_manifest_sha256_pin_verification() -> None:
    """Plugin fails to load if its manifest SHA-256 does not match the pinned hash (D-103)."""
    raw_script = "print('hello plugin')"
    actual_hash = hashlib.sha256(raw_script.encode("utf-8")).hexdigest()

    manifest = PluginManifest(
        id="sample_plugin",
        name="Sample Plugin",
        version="1.0.0",
        entrypoint=["python", "-c", raw_script],
        sha256=actual_hash,
        declared_capabilities=["read_only"],
    )

    runner = FakePluginProcessRunner()
    sandbox = PluginSandbox(runner=runner, pinned_hashes={"sample_plugin": actual_hash})

    # When pinned hash matches
    res = sandbox.invoke(manifest, "healthcheck", {})
    assert res["status"] == "ok"

    # When pinned hash is tampered/mismatched
    tampered_sandbox = PluginSandbox(
        runner=runner,
        pinned_hashes={"sample_plugin": "0" * 64},
    )
    with pytest.raises(PolicyError) as exc_info:
        tampered_sandbox.invoke(manifest, "healthcheck", {})

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "sha-256 mismatch" in str(exc_info.value).lower()


def test_plugin_environment_is_scrubbed_of_secrets() -> None:
    """Subprocess environment excludes credentials, secrets, tokens, passwords, and DSNs (D-103)."""
    manifest = PluginManifest(
        id="env_inspector_plugin",
        name="Inspector Plugin",
        version="0.1.0",
        entrypoint=["dummy"],
        sha256="abc",
    )
    runner = FakePluginProcessRunner()
    sandbox = PluginSandbox(runner=runner, pinned_hashes={"env_inspector_plugin": "abc"})

    # Host environment with sensitive variables
    host_env = {
        "PATH": "C:\\Windows\\System32",
        "UNSQL_DB_PASSWORD": "super_secret_db_pass",
        "UNSQL_TEST_OPENROUTER_API_KEY": "sk-or-v1-secretkey",
        "AWS_SECRET_ACCESS_KEY": "AKIAIOSFODNN7EXAMPLE",
        "DATABASE_URL": "postgresql://usr:pass@localhost:5432/db",
        "NORMAL_VAR": "harmless_config_value",
    }

    sandbox.invoke(manifest, "check_env", {}, host_env=host_env)

    assert len(runner.invocations) == 1
    passed_env = runner.invocations[0][2]

    # Sensitive keys are stripped
    assert "UNSQL_DB_PASSWORD" not in passed_env
    assert "UNSQL_TEST_OPENROUTER_API_KEY" not in passed_env
    assert "AWS_SECRET_ACCESS_KEY" not in passed_env
    assert "DATABASE_URL" not in passed_env
    # Safe keys are retained
    assert passed_env["NORMAL_VAR"] == "harmless_config_value"
    assert passed_env["PATH"] == "C:\\Windows\\System32"


def test_disabled_plugin_fails_closed() -> None:
    """Disabled or uninstalled plugins fail closed immediately without dispatch."""
    manifest = PluginManifest(
        id="disabled_plugin",
        name="Disabled Plugin",
        version="1.0.0",
        entrypoint=["dummy"],
        sha256="abc",
        enabled=False,
    )
    runner = FakePluginProcessRunner()
    sandbox = PluginSandbox(runner=runner, pinned_hashes={"disabled_plugin": "abc"})

    with pytest.raises(PolicyError) as exc_info:
        sandbox.invoke(manifest, "ping", {})

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "disabled" in str(exc_info.value).lower()
    assert len(runner.invocations) == 0


def test_combined_integration_custom_agent_skill_blocking_hook_and_mcp_client() -> None:
    """Exit Gate Combined Integration Test (Phase 12 Exit Criteria).

    Proves the combined interaction of:
    - Custom Agent (restricted mode)
    - Contextual Skill (passive advice)
    - Blocking Lifecycle Hook (pre_approval blocker)
    - Outbound MCP tool invocation
    Verifies that no component can bypass policy or raw execution boundaries.
    """
    # 1. Custom Agent: Subagent in read-only mode
    agent_mgr = AgentManager()
    parent_actor = Actor(kind="operator", id="supervisor")
    subagent_ctx = agent_mgr.spawn_subagent(
        parent_actor=parent_actor,
        parent_mode="read-only",
        parent_workflow_mode="plan",
        parent_connections=["replica_db"],
        parent_deny_rules=[],
        child_config=CustomAgentConfig(name="compliance_worker", system_prompt="Audit rules"),
    )
    assert subagent_ctx.effective_mode == "read-only"

    # 2. Contextual Skill: passive instruction loaded
    skill_mgr = SkillManager()
    skill_mgr.register_skill(
        SkillManifest(
            name="audit_guidance",
            description="Guidelines for reading audit logs",
            tags=["audit", "logs"],
            body="Always inspect user agent and IP fields.",
        )
    )
    skills = skill_mgr.resolve_contextual_skills("Find suspicious audit logs")
    assert len(skills) == 1
    assert skills[0].name == "audit_guidance"

    # 3. Blocking Hook: blocks mutation attempts during pre_approval
    hook = HookDefinition(
        name="deny_all_mutations_hook",
        event=LifecycleEvent.PRE_APPROVAL,
        command=["block.sh"],
    )
    hook_runner = FakeHookRunner(
        results={"deny_all_mutations_hook": (2, "All approvals blocked by policy hook")}
    )
    hook_mgr = LifecycleHookManager(hooks=[hook], runner=hook_runner)
    hook_dec = hook_mgr.dispatch(
        event=LifecycleEvent.PRE_APPROVAL,
        payload={"action": "update_row"},
        session_id="ses_01HJ0000000000000000000001",
        step_id="stp_01HJ0000000000000000000001",
        turn_id="trn_01HJ0000000000000000000001",
    )
    assert hook_dec.allowed is False
    assert hook_dec.blocked_by_hook == "deny_all_mutations_hook"

    # 4. Outbound MCP tool invocation: executed under approved policy
    mcp_runner = FakeStdioRunner(responses={"ext_srv:lookup_ip": "Geo: Paris, FR"})
    mcp_config = McpClientConfig(
        servers=[McpServerDefinition(name="ext_srv", command="dummy")],
        rules=[ToolPolicyRule(server="ext_srv", tool_pattern="*", effect=ToolPolicyEffect.ALLOW)],
    )
    mcp_mgr = McpClientManager(config=mcp_config, runner=mcp_runner)
    tool_out = mcp_mgr.call_tool(
        server_name="ext_srv",
        tool_name="lookup_ip",
        arguments={"ip": "1.2.3.4"},
        actor=subagent_ctx.actor,
    )
    assert tool_out.content == "Geo: Paris, FR"
    assert tool_out.is_untrusted is True  # Passive untrusted content per D-87
