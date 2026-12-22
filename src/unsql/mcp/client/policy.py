"""Policy evaluation and output sanitization engine for MCP client tools.

Enforces D-102, D-87, and D-144.
"""

from __future__ import annotations

import hashlib
import logging

from unsql.mcp.client.contracts import (
    McpClientConfig,
    McpToolDefinition,
    ToolPolicyDecision,
    ToolPolicyEffect,
    UntrustedToolOutput,
)

logger = logging.getLogger(__name__)

# Maximum permissible response size from an external MCP tool per D-102
_MAX_OUTPUT_BYTES: int = 32768  # 32 KiB
_TRUNCATION_MARKER: str = "\n[TRUNCATED at 32 KiB per D-102]"


class McpClientPolicyEngine:
    """Enforces client-side governance, permissions, and output sanitization for MCP tools."""

    def __init__(self, config: McpClientConfig | None = None) -> None:
        self.config = config or McpClientConfig()

    def evaluate_tool_invocation(self, tool: McpToolDefinition) -> ToolPolicyDecision:
        """Evaluate whether a tool invocation is allowed, denied, or requires operator approval."""
        # 1. Server-level checks
        srv = self.config.get_server(tool.server)
        if srv is not None and srv.disabled:
            return ToolPolicyDecision(
                server=tool.server,
                tool=tool.name,
                effect=ToolPolicyEffect.DENY,
                reason=f"MCP server '{tool.server}' is currently disabled in configuration",
            )

        # 2. Configured rules matching
        for rule in self.config.rules:
            if rule.matches(tool.server, tool.name):
                return ToolPolicyDecision(
                    server=tool.server,
                    tool=tool.name,
                    effect=rule.effect,
                    reason=rule.reason or f"Matched configured policy rule '{rule.tool_pattern}'",
                    rule_matched=f"{rule.server}:{rule.tool_pattern}",
                )

        # 3. Default to ASK per D-102 ("each tool defaults to ask")
        return ToolPolicyDecision(
            server=tool.server,
            tool=tool.name,
            effect=ToolPolicyEffect.ASK,
            reason="External tool requires explicit operator approval by default (D-102)",
        )

    def sanitize_tool_output(
        self,
        server: str,
        tool: str,
        raw_output: str,
    ) -> UntrustedToolOutput:
        """Cap output at 32 KiB, wrap as untrusted data, and attach cryptographic hash."""
        raw_bytes = raw_output.encode("utf-8")
        is_truncated = False

        if len(raw_bytes) > _MAX_OUTPUT_BYTES:
            is_truncated = True
            # Safely slice at 32 KiB boundary avoiding broken multi-byte UTF-8 sequences
            sliced_bytes = raw_bytes[:_MAX_OUTPUT_BYTES]
            content_str = sliced_bytes.decode("utf-8", errors="ignore") + _TRUNCATION_MARKER
            effective_len = _MAX_OUTPUT_BYTES
        else:
            content_str = raw_output
            effective_len = len(raw_bytes)

        content_sha256 = hashlib.sha256(content_str.encode("utf-8")).hexdigest()

        return UntrustedToolOutput(
            server=server,
            tool=tool,
            content=content_str,
            is_untrusted=True,
            is_truncated=is_truncated,
            byte_length=effective_len,
            content_sha256=content_sha256,
        )
