"""Provider-neutral LLM message, response, and capability contracts (D-85, D-87, D-143).

Strict constraints:
- Must not import unsql.engines or execute SQL (D-85).
- Distinguishes reported usage from character-based estimates (D-87, D-143).
- Supports JSON schema, tool calls, and streaming event protocols.
"""

from __future__ import annotations

import os
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MessageRole(StrEnum):
    """Canonical chat message roles."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolCall(BaseModel):
    """Invocation request for an external tool / function."""

    id: str
    name: str
    arguments: dict[str, Any] | str = Field(default_factory=dict)


class ChatMessage(BaseModel):
    """Normalized chat message exchange unit."""

    role: MessageRole
    content: str = ""
    name: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None


class TokenUsage(BaseModel):
    """Token consumption accounting for a prompt turn (D-87, D-143)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated: bool = False  # Deliberate distinction between reported vs estimated (D-143)


class FinishReason(StrEnum):
    """Reason generation ceased."""

    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    ERROR = "error"
    CANCELLED = "cancelled"


class ProviderResponse(BaseModel):
    """Normalized structured response from an AI model provider."""

    content: str = ""
    role: MessageRole = MessageRole.ASSISTANT
    finish_reason: FinishReason = FinishReason.STOP
    usage: TokenUsage | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    model: str = ""
    raw_response: dict[str, Any] | None = None
    latency_ms: float | None = None
    http_status: int | None = None


class StreamEventType(StrEnum):
    """Granular streaming response events."""

    TEXT_DELTA = "text_delta"
    TOOL_CALL_DELTA = "tool_call_delta"
    USAGE = "usage"
    FINISH = "finish"
    ERROR = "error"


class StreamEvent(BaseModel):
    """A single streaming chunk or notification emitted during generation."""

    event_type: StreamEventType
    delta: str = ""
    tool_call: ToolCall | None = None
    usage: TokenUsage | None = None
    finish_reason: FinishReason | None = None
    error: str | None = None


class ProviderCapabilities(BaseModel):
    """Feature support matrix for an AI provider or model endpoint (D-87, D-88)."""

    supports_structured_output: bool = False  # Native JSON schema / tool call constraints
    supports_json_mode: bool = False  # JSON-only prompt conditioning
    supports_tools: bool = False  # Function calling
    supports_streaming: bool = False  # Server-sent events / streaming deltas
    max_context_tokens: int = 4096
    max_output_tokens: int = 2048


class GenerationRequest(BaseModel):
    """Normalized request dispatched to a provider adapter."""

    messages: list[ChatMessage]
    temperature: float = 0.0
    max_tokens: int | None = None
    response_schema: dict[str, Any] | None = None
    tools: list[dict[str, Any]] | None = None
    stream: bool = False
    timeout_seconds: float = Field(
        default_factory=lambda: float(os.getenv("UNSQL_PROVIDER_TIMEOUT", "300.0"))
    )  # D-86 read timeout
