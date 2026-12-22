"""Domain contracts and models for the MCP Client subsystem.

Enforces D-102, D-87, and D-144.
"""

from __future__ import annotations

import fnmatch
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ToolCapability(StrEnum):
    """Classification of external MCP tool capabilities."""

    READ_ONLY = "read_only"
    MUTATING = "mutating"
    SENSITIVE = "sensitive"
    UNKNOWN = "unknown"


class ToolPolicyEffect(StrEnum):
    """Enforceable policy decisions on external MCP tool calls."""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class ToolPolicyRule(BaseModel):
    """Configurable rule governing client-side execution of external tools."""

    model_config = ConfigDict(extra="forbid")

    server: str
    tool_pattern: str = "*"
    effect: ToolPolicyEffect = ToolPolicyEffect.ASK
    reason: str = ""

    def matches(self, server_name: str, tool_name: str) -> bool:
        """Check whether rule applies to a specific server and tool name."""
        server_match = self.server == "*" or self.server.lower() == server_name.lower()
        tool_match = fnmatch.fnmatch(tool_name.lower(), self.tool_pattern.lower())
        return server_match and tool_match


class McpServerDefinition(BaseModel):
    """Specification of an external MCP server accessed via stdio transport."""

    model_config = ConfigDict(extra="forbid")

    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    environment_variables: dict[str, str] = Field(default_factory=dict)
    disabled: bool = False
    description: str = ""


class McpToolDefinition(BaseModel):
    """Metadata describing an external tool advertised by an MCP server."""

    model_config = ConfigDict(extra="forbid")

    name: str
    server: str
    description: str = ""
    parameters_schema: dict[str, Any] = Field(default_factory=dict)
    capability: ToolCapability = ToolCapability.UNKNOWN


class ToolPolicyDecision(BaseModel):
    """Result of policy evaluation on an external tool invocation."""

    model_config = ConfigDict(extra="forbid")

    server: str
    tool: str
    effect: ToolPolicyEffect
    reason: str
    rule_matched: str | None = None


class UntrustedToolOutput(BaseModel):
    """Sanitized and encapsulated result of an external MCP tool execution.

    Enforces D-102 (32 KiB cap, passive data only) and D-87 (untrusted data fence).
    """

    model_config = ConfigDict(extra="forbid")

    server: str
    tool: str
    content: str
    is_untrusted: bool = True
    is_truncated: bool = False
    byte_length: int
    content_sha256: str
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    def render_for_prompt(self) -> str:
        """Format encapsulated untrusted data for LLM context, neutralizing breakout attacks."""
        # Escape any attempt inside the content to close the fence early
        escaped_content = self.content.replace(
            "</untrusted_external_content>",
            r"<\/untrusted_external_content>",
        )
        return (
            f'<untrusted_external_content source="{self.server}:{self.tool}" '
            f'sha256="{self.content_sha256}" truncated="{str(self.is_truncated).lower()}">\n'
            f"{escaped_content}\n"
            "</untrusted_external_content>"
        )


class McpClientConfig(BaseModel):
    """Configuration root for external MCP servers and client policies."""

    model_config = ConfigDict(extra="forbid")

    servers: list[McpServerDefinition] = Field(default_factory=list)
    rules: list[ToolPolicyRule] = Field(default_factory=list)

    def get_server(self, name: str) -> McpServerDefinition | None:
        """Find server definition by case-insensitive name."""
        low = name.lower()
        for s in self.servers:
            if s.name.lower() == low:
                return s
        return None
