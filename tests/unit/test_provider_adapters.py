"""Unit tests for Phase 4 Packet 4.6: Provider Adapters (D-40, D-85, D-86, D-87, D-161).

Tests:
- OpenAI-compatible adapter request/response mapping and headers (D-85)
- OpenAI-compatible adapter structured output / JSON mode formatting (D-87)
- OpenAI-compatible adapter streaming via SSE (D-85)
- OpenAI-compatible adapter HTTP error mapping and retryable flags (D-86)
- Anthropic adapter Messages API formatting (system message extraction, headers) (D-85)
- Anthropic adapter streaming via SSE (D-85)
- Anthropic adapter error mapping (including 529 overloaded) (D-86)
- Credential scrubbing in adapter errors and logged details (D-161)
- Architectural isolation: adapters never import unsql.engines (D-85)
"""

from __future__ import annotations

import ast
import inspect
import json
import sys
from typing import Any

import httpx
import pytest

from unsql.domain.errors import ProviderError
from unsql.domain.redaction import REDACTED
from unsql.providers import adapters
from unsql.providers.adapters import AnthropicAdapter, OpenAICompatibleAdapter
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    StreamEventType,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)

# ==============================================================================
# 1. OpenAI-Compatible Adapter Tests
# ==============================================================================


def test_openai_compatible_successful_generation() -> None:
    """OpenAICompatibleAdapter generates completions with correct headers and payload."""
    recorded_requests: list[httpx.Request] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        return httpx.Response(
            status_code=200,
            json={
                "id": "chatcmpl-test-123",
                "object": "chat.completion",
                "model": "nvidia/nemotron-3-ultra-550b-a55b",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"proposal": "SELECT * FROM users"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 42,
                    "completion_tokens": 18,
                    "total_tokens": 60,
                },
            },
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = OpenAICompatibleAdapter(
        provider_name="nvidia",
        model_name="nvidia/nemotron-3-ultra-550b-a55b",
        api_key="nvapi-test-key-123",
        base_url="https://integrate.api.nvidia.com/v1",
        transport=transport,
    )

    request = GenerationRequest(
        messages=[
            ChatMessage(role=MessageRole.SYSTEM, content="You are a SQL planner."),
            ChatMessage(role=MessageRole.USER, content="Show users"),
        ],
        temperature=0.0,
        max_tokens=256,
    )

    response = adapter.generate(request)

    assert len(recorded_requests) == 1
    req = recorded_requests[0]
    assert str(req.url) == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer nvapi-test-key-123"
    assert req.headers["Content-Type"] == "application/json"

    payload = json.loads(req.content.decode("utf-8"))
    assert payload["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert payload["temperature"] == 0.0
    assert payload["max_tokens"] == 256
    assert len(payload["messages"]) == 2
    assert payload["messages"][0]["role"] == "system"
    assert payload["messages"][1]["role"] == "user"

    assert response.content == '{"proposal": "SELECT * FROM users"}'
    assert response.finish_reason == FinishReason.STOP
    assert response.usage is not None
    assert response.usage.prompt_tokens == 42
    assert response.usage.completion_tokens == 18
    assert response.usage.estimated is False


def test_openai_compatible_structured_outputs_response_format() -> None:
    """OpenAICompatibleAdapter passes response_format for structured outputs."""
    recorded_requests: list[httpx.Request] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        return httpx.Response(
            status_code=200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"sql": "SELECT 1"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = OpenAICompatibleAdapter(
        provider_name="openrouter",
        model_name="dots-studio/dots-3-note-preview:free",
        api_key="sk-or-test-key",
        base_url="https://openrouter.ai/api/v1",
        transport=transport,
    )

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"sql": {"type": "string"}},
        "required": ["sql"],
    }
    request = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="Generate 1")],
        response_schema=schema,
    )

    response = adapter.generate(request)
    assert response.content == '{"sql": "SELECT 1"}'

    payload = json.loads(recorded_requests[0].content.decode("utf-8"))
    assert "response_format" in payload
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["schema"] == schema


def test_openai_compatible_streaming() -> None:
    """OpenAICompatibleAdapter stream() yields delta events from SSE stream."""
    sse_body = (
        'data: {"choices": [{"delta": {"content": "SELECT "}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "1"}}]}\n\n'
        'data: {"choices": [{"delta": {}, "finish_reason": "stop"}], '
        '"usage": {"prompt_tokens": 5, "completion_tokens": 2}}\n\n'
        "data: [DONE]\n\n"
    )

    def mock_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            content=sse_body.encode("utf-8"),
            headers={"Content-Type": "text/event-stream"},
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = OpenAICompatibleAdapter(
        provider_name="nvidia",
        model_name="nvidia/nemotron-3-ultra-550b-a55b",
        api_key="nvapi-key",
        transport=transport,
    )

    request = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="hi")],
        stream=True,
    )

    events = list(adapter.stream(request))
    text_deltas = [e.delta for e in events if e.event_type == StreamEventType.TEXT_DELTA]
    assert "".join(text_deltas) == "SELECT 1"

    finish_events = [e for e in events if e.event_type == StreamEventType.FINISH]
    assert len(finish_events) == 1
    assert finish_events[0].finish_reason == FinishReason.STOP


@pytest.mark.parametrize(
    ("status_code", "error_type", "expected_retryable"),
    [
        (401, ProviderAuthError, False),
        (403, ProviderAuthError, False),
        (402, ProviderBillingError, False),
        (429, ProviderRateLimitError, True),
        (500, ProviderUnavailableError, True),
        (503, ProviderUnavailableError, True),
    ],
)
def test_openai_compatible_error_mapping(
    status_code: int,
    error_type: type[ProviderError],
    expected_retryable: bool,
) -> None:
    """HTTP errors map to exact taxonomy with correct retryability."""

    def mock_handler(_request: httpx.Request) -> httpx.Response:
        headers = {}
        if status_code == 429:
            headers["Retry-After"] = "5"
        return httpx.Response(
            status_code=status_code,
            json={"error": {"message": f"Simulated error {status_code}"}},
            headers=headers,
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = OpenAICompatibleAdapter(
        provider_name="test",
        model_name="test-model",
        api_key="secret-api-key",
        transport=transport,
    )

    request = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="test")],
    )

    with pytest.raises(error_type) as exc_info:
        adapter.generate(request)

    assert exc_info.value.retryable == expected_retryable
    if status_code == 429:
        assert isinstance(exc_info.value, ProviderRateLimitError)
        assert exc_info.value.retry_after == 5.0


def test_openai_compatible_credential_scrubbing_in_errors() -> None:
    """Secret API keys must be scrubbed from error representations (D-161)."""
    api_key = "nvapi-very-secret-token-abc"

    def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=401,
            json={"error": f"Invalid key provided: {request.headers.get('Authorization')}"},
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = OpenAICompatibleAdapter(
        provider_name="nvidia",
        model_name="test-model",
        api_key=api_key,
        transport=transport,
    )

    with pytest.raises(ProviderAuthError) as exc_info:
        adapter.generate(
            GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="hi")])
        )

    err_str = str(exc_info.value)
    assert api_key not in err_str
    assert REDACTED in err_str


# ==============================================================================
# 2. Anthropic Adapter Tests
# ==============================================================================


def test_anthropic_successful_generation() -> None:
    """AnthropicAdapter formats Messages API request with top-level system prompt."""
    recorded_requests: list[httpx.Request] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        return httpx.Response(
            status_code=200,
            json={
                "id": "msg_01XyZ",
                "type": "message",
                "role": "assistant",
                "model": "claude-3-5-sonnet-20241022",
                "content": [{"type": "text", "text": '{"proposal": "SELECT count(*) FROM t"}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 25, "output_tokens": 15},
            },
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = AnthropicAdapter(
        api_key="sk-ant-test-key-456",
        model_name="claude-3-5-sonnet-20241022",
        transport=transport,
    )

    request = GenerationRequest(
        messages=[
            ChatMessage(role=MessageRole.SYSTEM, content="System prompt instructions."),
            ChatMessage(role=MessageRole.USER, content="Count rows"),
        ],
        temperature=0.0,
        max_tokens=500,
    )

    response = adapter.generate(request)

    assert len(recorded_requests) == 1
    req = recorded_requests[0]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == "sk-ant-test-key-456"
    assert req.headers["anthropic-version"] == "2023-06-01"

    payload = json.loads(req.content.decode("utf-8"))
    assert payload["model"] == "claude-3-5-sonnet-20241022"
    assert payload["system"] == "System prompt instructions."
    assert payload["max_tokens"] == 500
    assert len(payload["messages"]) == 1
    assert payload["messages"][0]["role"] == "user"
    assert payload["messages"][0]["content"] == "Count rows"

    assert response.content == '{"proposal": "SELECT count(*) FROM t"}'
    assert response.finish_reason == FinishReason.STOP
    assert response.usage is not None
    assert response.usage.prompt_tokens == 25
    assert response.usage.completion_tokens == 15


def test_anthropic_streaming() -> None:
    """AnthropicAdapter stream() processes SSE event blocks."""
    sse_body = (
        "event: content_block_delta\n"
        'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "SELECT '
        '2"}}\n\n'
        "event: message_delta\n"
        'data: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": '
        '{"output_tokens": 5}}\n\n'
        "event: message_stop\n"
        'data: {"type": "message_stop"}\n\n'
    )

    def mock_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            content=sse_body.encode("utf-8"),
            headers={"Content-Type": "text/event-stream"},
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = AnthropicAdapter(
        api_key="sk-ant-test-key-789",
        model_name="claude-3-haiku-20240307",
        transport=transport,
    )

    request = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="ping")],
        stream=True,
    )

    events = list(adapter.stream(request))
    text_deltas = [e.delta for e in events if e.event_type == StreamEventType.TEXT_DELTA]
    assert "".join(text_deltas) == "SELECT 2"

    finish_events = [e for e in events if e.event_type == StreamEventType.FINISH]
    assert len(finish_events) == 1
    assert finish_events[0].finish_reason == FinishReason.STOP


def test_anthropic_error_mapping_including_529_overloaded() -> None:
    """Anthropic HTTP 529 (overloaded) maps to ProviderUnavailableError (retryable)."""

    def mock_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=529,
            json={"error": {"type": "overloaded_error", "message": "Anthropic API is overloaded"}},
        )

    transport = httpx.MockTransport(mock_handler)
    adapter = AnthropicAdapter(
        api_key="sk-ant-test-key",
        transport=transport,
    )

    with pytest.raises(ProviderUnavailableError) as exc_info:
        adapter.generate(
            GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="test")])
        )

    assert exc_info.value.retryable is True


# ==============================================================================
# 3. Architectural Boundary Verification (D-85)
# ==============================================================================


def test_adapters_never_import_engines() -> None:
    """Provider adapters must strictly never import or depend on engines (D-85)."""
    source = inspect.getsource(adapters)
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("unsql.engines"), f"Illegal import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("unsql.engines"), f"Illegal from-import: {mod}"

    # Check imported modules under adapters
    for mod_name in sys.modules:
        if mod_name.startswith("unsql.providers.adapters"):
            module = sys.modules[mod_name]
            for attr in dir(module):
                val = getattr(module, attr)
                if hasattr(val, "__module__") and str(val.__module__).startswith("unsql.engines"):
                    pytest.fail(f"Illegal engine import {val} found in adapters!")
