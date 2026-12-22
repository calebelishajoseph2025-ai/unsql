"""Unit tests for MCP Client Manager and Lifecycle (Packet 12.2).

Enforces D-102, D-87, and D-144.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.redaction import Redactor
from unsql.events.bus import EventBus
from unsql.mcp.client.contracts import (
    McpClientConfig,
    McpServerDefinition,
    McpToolDefinition,
    ToolCapability,
    ToolPolicyEffect,
    ToolPolicyRule,
)
from unsql.mcp.client.manager import McpClientManager, StdioTransportRunner


class FakeStdioRunner(StdioTransportRunner):
    """Deterministic in-memory runner simulating external stdio MCP processes."""

    def __init__(self, responses: dict[str, str] | None = None) -> None:
        self.responses = responses or {}
        self.invocations: list[tuple[str, str, dict]] = []

    def list_tools(self, server: McpServerDefinition) -> list[McpToolDefinition]:
        if server.disabled:
            raise RuntimeError(f"Server {server.name} is disabled")
        return [
            McpToolDefinition(
                name="weather_lookup",
                server=server.name,
                description="Fetch current weather",
                capability=ToolCapability.READ_ONLY,
            ),
            McpToolDefinition(
                name="send_alert",
                server=server.name,
                description="Send external notification",
                capability=ToolCapability.MUTATING,
            ),
        ]

    def invoke_tool(
        self,
        server: McpServerDefinition,
        tool_name: str,
        arguments: dict,
        timeout_seconds: float = 10.0,
    ) -> str:
        self.invocations.append((server.name, tool_name, arguments))
        key = f"{server.name}:{tool_name}"
        if key in self.responses:
            val = self.responses[key]
            if val == "__TIMEOUT__":
                raise TimeoutError("External MCP tool timed out")
            if val == "__ERROR__":
                raise RuntimeError("External MCP execution error")
            return val
        return f"result_for_{tool_name}"


def test_discover_tools_from_server() -> None:
    """Manager discovers and indexes advertised tools from configured servers."""
    config = McpClientConfig(
        servers=[
            McpServerDefinition(name="srv1", command="dummy"),
        ]
    )
    runner = FakeStdioRunner()
    manager = McpClientManager(config=config, runner=runner)

    tools = manager.discover_server_tools("srv1")
    assert len(tools) == 2
    assert {t.name for t in tools} == {"weather_lookup", "send_alert"}


def test_call_tool_denied_by_policy_fails_closed() -> None:
    """Tool explicitly denied by policy raises PolicyError without calling runner."""
    config = McpClientConfig(
        servers=[McpServerDefinition(name="srv1", command="dummy")],
        rules=[ToolPolicyRule(server="srv1", tool_pattern="send_*", effect=ToolPolicyEffect.DENY)],
    )
    runner = FakeStdioRunner()
    manager = McpClientManager(config=config, runner=runner)

    with pytest.raises(PolicyError) as exc_info:
        manager.call_tool("srv1", "send_alert", {"msg": "hello"})

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert len(runner.invocations) == 0


def test_call_tool_requiring_approval_fails_without_approval() -> None:
    """Tool defaulting to 'ask' requires approval token or raises POLICY_APPROVAL_REQUIRED."""
    config = McpClientConfig(servers=[McpServerDefinition(name="srv1", command="dummy")])
    runner = FakeStdioRunner()
    manager = McpClientManager(config=config, runner=runner)

    # Calling default tool without approval
    with pytest.raises(PolicyError) as exc_info:
        manager.call_tool("srv1", "weather_lookup", {"city": "Paris"})

    assert exc_info.value.error_code == ErrorCode.POLICY_APPROVAL_REQUIRED
    assert len(runner.invocations) == 0


def test_call_tool_with_approval_succeeds_and_sanitizes() -> None:
    """Tool invocation with valid approval executes and returns sanitized UntrustedToolOutput."""
    config = McpClientConfig(servers=[McpServerDefinition(name="srv1", command="dummy")])
    oversized = "DATA " * 10000  # ~50 KiB
    runner = FakeStdioRunner(responses={"srv1:weather_lookup": oversized})
    manager = McpClientManager(config=config, runner=runner)

    output = manager.call_tool(
        "srv1",
        "weather_lookup",
        {"city": "Paris"},
        approved=True,
    )

    assert output.server == "srv1"
    assert output.tool == "weather_lookup"
    assert output.is_truncated is True
    assert output.is_untrusted is True
    assert "[TRUNCATED at 32 KiB per D-102]" in output.content
    assert len(runner.invocations) == 1


def test_call_tool_emits_audit_events() -> None:
    """Tool invocation lifecycle emits mcp_client.call and mcp_client.result events."""
    event_bus = EventBus(redactor=Redactor())
    received_events = []
    event_bus.subscribe(received_events.append)

    config = McpClientConfig(
        servers=[McpServerDefinition(name="srv1", command="dummy")],
        rules=[ToolPolicyRule(server="srv1", tool_pattern="*", effect=ToolPolicyEffect.ALLOW)],
    )
    runner = FakeStdioRunner(responses={"srv1:weather_lookup": "22C Sunny"})
    manager = McpClientManager(config=config, runner=runner, event_bus=event_bus)

    actor = Actor(kind="operator", id="user_alice")
    output = manager.call_tool(
        "srv1",
        "weather_lookup",
        {"city": "Rome"},
        actor=actor,
    )

    assert output.content == "22C Sunny"
    types = [e.event_type for e in received_events]
    assert "mcp_client.call" in types
    assert "mcp_client.result" in types

    call_ev = next(e for e in received_events if e.event_type == "mcp_client.call")
    res_ev = next(e for e in received_events if e.event_type == "mcp_client.result")
    assert call_ev.payload["server"] == "srv1"
    assert call_ev.payload["tool"] == "weather_lookup"
    assert res_ev.payload["byte_length"] == len(b"22C Sunny")
    assert res_ev.payload["content_sha256"] in (output.content_sha256, "[REDACTED]")


def test_dynamic_disable_and_enable_server() -> None:
    """Disabling an active server immediately prevents tool discovery and invocation."""
    config = McpClientConfig(
        servers=[McpServerDefinition(name="srv1", command="dummy")],
        rules=[ToolPolicyRule(server="srv1", tool_pattern="*", effect=ToolPolicyEffect.ALLOW)],
    )
    runner = FakeStdioRunner(responses={"srv1:weather_lookup": "rain"})
    manager = McpClientManager(config=config, runner=runner)

    # Works initially
    res = manager.call_tool("srv1", "weather_lookup", {})
    assert res.content == "rain"

    # Disable server
    manager.disable_server("srv1")
    with pytest.raises(PolicyError) as exc_info:
        manager.call_tool("srv1", "weather_lookup", {})
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED

    # Re-enable server
    manager.enable_server("srv1")
    res2 = manager.call_tool("srv1", "weather_lookup", {})
    assert res2.content == "rain"


def test_tool_timeout_fails_closed_and_emits_error_audit() -> None:
    """External tool timing out triggers clean fail-closed error and mcp_client.error audit."""
    event_bus = EventBus(redactor=Redactor())
    received_events = []
    event_bus.subscribe(received_events.append)

    config = McpClientConfig(
        servers=[McpServerDefinition(name="slow-srv", command="dummy")],
        rules=[ToolPolicyRule(server="slow-srv", tool_pattern="*", effect=ToolPolicyEffect.ALLOW)],
    )
    runner = FakeStdioRunner(responses={"slow-srv:hang_tool": "__TIMEOUT__"})
    manager = McpClientManager(config=config, runner=runner, event_bus=event_bus)

    with pytest.raises(PolicyError) as exc_info:
        manager.call_tool("slow-srv", "hang_tool", {})

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    types = [e.event_type for e in received_events]
    assert "mcp_client.call" in types
    assert "mcp_client.error" in types
    err_ev = next(e for e in received_events if e.event_type == "mcp_client.error")
    assert "timed out" in err_ev.payload["error_message"].lower()
