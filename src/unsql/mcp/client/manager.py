"""MCP Client lifecycle, stdio transport management, and tool execution.

Enforces D-102, D-87, and D-144.
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
from abc import ABC, abstractmethod
from typing import Any

from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import EventID, SessionID, StepID, TurnID
from unsql.events.audit import AuditWriter
from unsql.events.bus import Event, EventBus
from unsql.mcp.client.contracts import (
    McpClientConfig,
    McpServerDefinition,
    McpToolDefinition,
    ToolCapability,
    ToolPolicyEffect,
    UntrustedToolOutput,
)
from unsql.mcp.client.policy import McpClientPolicyEngine

logger = logging.getLogger(__name__)


class StdioTransportRunner(ABC):
    """Abstract interface for communicating with external MCP processes over stdio."""

    @abstractmethod
    def list_tools(self, server: McpServerDefinition) -> list[McpToolDefinition]:
        """Query tools advertised by the external server."""
        raise NotImplementedError

    @abstractmethod
    def invoke_tool(
        self,
        server: McpServerDefinition,
        tool_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 10.0,
    ) -> str:
        """Invoke a tool and return the raw text result."""
        raise NotImplementedError


class SubprocessStdioTransportRunner(StdioTransportRunner):
    """Production implementation spawning child processes and speaking JSON-RPC over stdio."""

    def list_tools(self, server: McpServerDefinition) -> list[McpToolDefinition]:
        """Spawn process, send tools/list JSON-RPC request, and parse response."""
        req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {},
        }
        raw_resp = self._exec_jsonrpc(server, req, timeout=10.0)
        tools_list: list[McpToolDefinition] = []
        result = raw_resp.get("result", {})
        for t in result.get("tools", []):
            cap = ToolCapability.UNKNOWN
            desc = t.get("description", "")
            if "read" in t.get("name", "").lower() or "get" in t.get("name", "").lower():
                cap = ToolCapability.READ_ONLY
            tools_list.append(
                McpToolDefinition(
                    name=t.get("name", ""),
                    server=server.name,
                    description=desc,
                    parameters_schema=t.get("inputSchema", {}),
                    capability=cap,
                )
            )
        return tools_list

    def invoke_tool(
        self,
        server: McpServerDefinition,
        tool_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 10.0,
    ) -> str:
        """Send tools/call JSON-RPC request to subprocess and extract content text."""
        req = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }
        raw_resp = self._exec_jsonrpc(server, req, timeout=timeout_seconds)
        if "error" in raw_resp:
            err = raw_resp["error"]
            raise RuntimeError(f"MCP server error ({err.get('code')}): {err.get('message')}")
        result = raw_resp.get("result", {})
        content_items = result.get("content", [])
        text_parts = [item.get("text", "") for item in content_items if item.get("type") == "text"]
        return "\n".join(text_parts) if text_parts else json.dumps(result)

    def _exec_jsonrpc(
        self,
        server: McpServerDefinition,
        req: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        cmd = [server.command, *server.args]
        env = dict(server.environment_variables)
        try:
            proc = subprocess.Popen(  # noqa: S603
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            stdout, stderr = proc.communicate(input=json.dumps(req) + "\n", timeout=timeout)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Process '{server.name}' exited with code {proc.returncode}: {stderr}"
                )
            return json.loads(stdout.strip())
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            raise TimeoutError(f"Process '{server.name}' timed out after {timeout}s") from exc
        except Exception as exc:
            logger.error("Failed executing stdio JSON-RPC on '%s': %s", server.name, exc)
            raise


class McpClientManager:
    """Coordinates external MCP server lifecycle, policy gating, and auditing."""

    def __init__(
        self,
        config: McpClientConfig | None = None,
        policy_engine: McpClientPolicyEngine | None = None,
        runner: StdioTransportRunner | None = None,
        event_bus: EventBus | None = None,
        audit_writer: AuditWriter | None = None,
    ) -> None:
        self.config = config or McpClientConfig()
        self.policy_engine = policy_engine or McpClientPolicyEngine(self.config)
        self.runner = runner or SubprocessStdioTransportRunner()
        self.event_bus = event_bus
        self.audit_writer = audit_writer
        self._cached_tools: dict[str, list[McpToolDefinition]] = {}

    def discover_server_tools(self, server_name: str) -> list[McpToolDefinition]:
        """Discover tools advertised by an enabled MCP server."""
        srv = self.config.get_server(server_name)
        if srv is None:
            raise PolicyError(
                message=f"MCP server '{server_name}' is not configured",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if srv.disabled:
            raise PolicyError(
                message=f"MCP server '{server_name}' is disabled",
                error_code=ErrorCode.POLICY_DENIED,
            )
        tools = self.runner.list_tools(srv)
        self._cached_tools[server_name] = tools
        return tools

    def disable_server(self, server_name: str) -> None:
        """Mark an external MCP server disabled."""
        srv = self.config.get_server(server_name)
        if srv is not None:
            srv.disabled = True

    def enable_server(self, server_name: str) -> None:
        """Mark an external MCP server enabled."""
        srv = self.config.get_server(server_name)
        if srv is not None:
            srv.disabled = False

    def call_tool(  # noqa: PLR0913
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        actor: Actor | None = None,
        step_id: str | None = None,
        turn_id: str | None = None,
        timeout_seconds: float = 10.0,
    ) -> UntrustedToolOutput:
        """Execute an external MCP tool under strict policy checks and sanitization."""
        args = arguments or {}
        act = actor or Actor(kind="operator", id="system_unsql")
        sid = step_id or StepID.generate().value
        tid = turn_id or TurnID.generate().value

        # 1. Server validation
        srv = self.config.get_server(server_name)
        if srv is None:
            msg = f"Unknown MCP server '{server_name}'"
            self._record_audit(
                "mcp_client.error",
                {"server": server_name, "tool": tool_name, "error_message": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        if srv.disabled:
            msg = f"MCP server '{server_name}' is disabled"
            self._record_audit(
                "mcp_client.error",
                {"server": server_name, "tool": tool_name, "error_message": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        tool = McpToolDefinition(name=tool_name, server=server_name)

        # 2. Policy evaluation
        decision = self.policy_engine.evaluate_tool_invocation(tool)
        if decision.effect == ToolPolicyEffect.DENY:
            msg = f"External tool '{server_name}:{tool_name}' denied by policy: {decision.reason}"
            self._record_audit(
                "mcp_client.error",
                {"server": server_name, "tool": tool_name, "error_message": msg},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED)

        if decision.effect == ToolPolicyEffect.ASK and not approved:
            msg = (
                f"External tool '{server_name}:{tool_name}' requires explicit operator approval "
                f"(D-102: {decision.reason})"
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_APPROVAL_REQUIRED)

        # 3. Audit Precedes Side Effects: mcp_client.call
        self._record_audit(
            "mcp_client.call",
            {
                "server": server_name,
                "tool": tool_name,
                "arguments": args,
                "policy_effect": decision.effect.value,
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        start_time = time.perf_counter()
        try:
            raw_output = self.runner.invoke_tool(
                srv,
                tool_name,
                args,
                timeout_seconds=timeout_seconds,
            )
        except TimeoutError as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            msg = f"Tool '{server_name}:{tool_name}' timed out after {timeout_seconds}s"
            self._record_audit(
                "mcp_client.error",
                {
                    "server": server_name,
                    "tool": tool_name,
                    "error_message": str(exc),
                    "duration_ms": duration_ms,
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED) from exc
        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            msg = f"Tool '{server_name}:{tool_name}' failed during execution: {exc}"
            self._record_audit(
                "mcp_client.error",
                {
                    "server": server_name,
                    "tool": tool_name,
                    "error_message": str(exc),
                    "duration_ms": duration_ms,
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise PolicyError(message=msg, error_code=ErrorCode.POLICY_DENIED) from exc

        duration_ms = (time.perf_counter() - start_time) * 1000.0

        # 4. Sanitize and Encapsulate Output (D-102: 32 KiB cap, D-87: untrusted wrapping)
        sanitized = self.policy_engine.sanitize_tool_output(server_name, tool_name, raw_output)

        # 5. Audit Outcome: mcp_client.result
        self._record_audit(
            "mcp_client.result",
            {
                "server": server_name,
                "tool": tool_name,
                "duration_ms": duration_ms,
                "byte_length": sanitized.byte_length,
                "is_truncated": sanitized.is_truncated,
                "content_sha256": sanitized.content_sha256,
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        return sanitized

    def _record_audit(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        step_id: str | None = None,
        turn_id: str | None = None,
        actor: Actor | None = None,
    ) -> None:
        act = actor or Actor(kind="system", id="system_unsql")
        corr = step_id or "corr_mcp_client"

        if self.audit_writer is not None:
            self.audit_writer.append(
                event_type=event_type,
                payload=payload,
                correlation_id=corr,
                actor=act,
                turn_id=turn_id,
                step_id=step_id,
            )

        if self.event_bus is not None:
            self.event_bus.publish(
                Event(
                    event_id=EventID.generate().value,
                    event_type=event_type,
                    payload=payload,
                    correlation_id=corr,
                    session_id=SessionID.generate().value,
                    actor=act,
                    turn_id=turn_id,
                    step_id=step_id,
                )
            )
