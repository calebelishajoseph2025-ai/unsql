"""MCP Client subsystem package."""

from __future__ import annotations

from unsql.mcp.client.contracts import (
    McpClientConfig,
    McpServerDefinition,
    McpToolDefinition,
    ToolCapability,
    ToolPolicyDecision,
    ToolPolicyEffect,
    ToolPolicyRule,
    UntrustedToolOutput,
)
from unsql.mcp.client.manager import (
    McpClientManager,
    StdioTransportRunner,
    SubprocessStdioTransportRunner,
)
from unsql.mcp.client.policy import McpClientPolicyEngine

__all__ = [
    "McpClientConfig",
    "McpClientManager",
    "McpClientPolicyEngine",
    "McpServerDefinition",
    "McpToolDefinition",
    "StdioTransportRunner",
    "SubprocessStdioTransportRunner",
    "ToolCapability",
    "ToolPolicyDecision",
    "ToolPolicyEffect",
    "ToolPolicyRule",
    "UntrustedToolOutput",
]
