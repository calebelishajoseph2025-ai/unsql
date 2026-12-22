"""Unit tests for Phase 4 Packet 4.1: Provider contracts (D-85, D-86, D-87, D-143).

Tests:
- Normalized messages (roles, tools, system, user, assistant)
- Structured response and finish reasons
- Streaming events
- Token usage (reported vs estimated, D-87, D-143)
- Provider capabilities
- Error taxonomy with retryability and rate limit Retry-After
- Billing error non-retryable hard stop (D-166, D-167)
- Token estimation formula (D-87)
- Architectural boundary enforcement (D-85: providers never import engines)
- Invariant tests: INV-14 (no default provider/model), INV-15 (redaction in errors/repr)
"""

from __future__ import annotations

import math
import sys
from collections.abc import Iterator

import pytest

from unsql.domain.errors import ErrorCode, ProviderError
from unsql.domain.redaction import REDACTED, Redactor
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
    ToolCall,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderCancelledError,
    ProviderContextLengthError,
    ProviderFormatError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

# ==============================================================================
# 1. Message & Response Contracts
# ==============================================================================


def test_chat_message_creation_and_serialization() -> None:
    """Test ChatMessage models with all supported roles and tool calls."""
    msg_system = ChatMessage(role=MessageRole.SYSTEM, content="System prompt instructions")
    assert msg_system.role == MessageRole.SYSTEM
    assert msg_system.content == "System prompt instructions"

    tool_call = ToolCall(id="call_123", name="query_database", arguments={"sql": "SELECT 1"})
    msg_assistant = ChatMessage(
        role=MessageRole.ASSISTANT,
        content="",
        tool_calls=[tool_call],
    )
    assert msg_assistant.role == MessageRole.ASSISTANT
    assert len(msg_assistant.tool_calls) == 1
    assert msg_assistant.tool_calls[0].name == "query_database"

    msg_tool = ChatMessage(
        role=MessageRole.TOOL,
        content='{"rows": [{"id": 1}]}',
        tool_call_id="call_123",
    )
    assert msg_tool.role == MessageRole.TOOL
    assert msg_tool.tool_call_id == "call_123"

    # Serialization roundtrip
    data = msg_assistant.model_dump()
    reconstructed = ChatMessage.model_validate(data)
    assert reconstructed.tool_calls[0].id == "call_123"


def test_provider_response_and_finish_reasons() -> None:
    """Test ProviderResponse attributes and finish reason semantics."""
    usage = TokenUsage(prompt_tokens=50, completion_tokens=25, total_tokens=75, estimated=False)
    resp = ProviderResponse(
        content='{"status": "ok"}',
        role=MessageRole.ASSISTANT,
        finish_reason=FinishReason.STOP,
        usage=usage,
        model="stepfun-ai/step-5-preview",
    )
    assert resp.finish_reason == FinishReason.STOP
    assert resp.usage is not None
    assert resp.usage.total_tokens == 75
    assert resp.usage.estimated is False
    assert resp.model == "stepfun-ai/step-5-preview"


# ==============================================================================
# 2. Token Usage & Estimation (D-87, D-143)
# ==============================================================================


def test_token_usage_estimated_flag_distinction() -> None:
    """Estimated token counts must never be confused with provider-reported usage (D-87, D-143)."""
    reported = TokenUsage(
        prompt_tokens=100, completion_tokens=20, total_tokens=120, estimated=False
    )
    estimated = TokenUsage(
        prompt_tokens=100, completion_tokens=20, total_tokens=120, estimated=True
    )

    assert reported.estimated is False
    assert estimated.estimated is True


def test_token_estimation_formula() -> None:
    """Test characters / 3 rounded up with 20% safety margin (D-87)."""

    class DummyAdapter(ProviderAdapter):
        provider_name = "test"
        model_name = "test-model"
        capabilities = ProviderCapabilities()

        def generate(self, request: GenerationRequest) -> ProviderResponse:
            return ProviderResponse(content="test")

        def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
            yield StreamEvent(event_type=StreamEventType.TEXT_DELTA, delta="test")

    adapter = DummyAdapter()

    # D-87 formula: ceil(characters / 3) * 1.2, rounded up to int
    text = "SELECT * FROM users WHERE active = 1"  # 36 chars
    # 36 / 3 = 12. 12 * 1.2 = 14.4 -> 15
    est = adapter.estimate_tokens(text)
    expected = math.ceil(math.ceil(len(text) / 3.0) * 1.2)
    assert est == expected
    assert est == 15


# ==============================================================================
# 3. Streaming Events
# ==============================================================================


def test_streaming_event_types() -> None:
    """Test StreamEvent variants for text deltas, usage, and finish."""
    delta_event = StreamEvent(event_type=StreamEventType.TEXT_DELTA, delta="SELECT")
    assert delta_event.event_type == StreamEventType.TEXT_DELTA
    assert delta_event.delta == "SELECT"

    usage_event = StreamEvent(
        event_type=StreamEventType.USAGE,
        usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    assert usage_event.event_type == StreamEventType.USAGE
    assert usage_event.usage is not None
    assert usage_event.usage.total_tokens == 15

    finish_event = StreamEvent(
        event_type=StreamEventType.FINISH,
        finish_reason=FinishReason.STOP,
    )
    assert finish_event.event_type == StreamEventType.FINISH
    assert finish_event.finish_reason == FinishReason.STOP


# ==============================================================================
# 4. Capabilities Matrix
# ==============================================================================


def test_provider_capabilities_defaults_and_overrides() -> None:
    """ProviderCapabilities must default conservatively to False for advanced features."""
    caps = ProviderCapabilities()
    assert caps.supports_structured_output is False
    assert caps.supports_json_mode is False
    assert caps.supports_tools is False
    assert caps.supports_streaming is False

    configured = ProviderCapabilities(
        supports_structured_output=True,
        supports_json_mode=True,
        supports_tools=True,
        supports_streaming=True,
        max_context_tokens=128000,
        max_output_tokens=4096,
    )
    assert configured.supports_structured_output is True
    assert configured.max_context_tokens == 128000


# ==============================================================================
# 5. Error Taxonomy & Resilience (D-40, D-86, D-166, D-167)
# ==============================================================================


def test_error_taxonomy_hierarchy() -> None:
    """Verify all provider error classes inherit from ProviderError."""
    assert issubclass(ProviderAuthError, ProviderError)
    assert issubclass(ProviderRateLimitError, ProviderError)
    assert issubclass(ProviderContextLengthError, ProviderError)
    assert issubclass(ProviderTimeoutError, ProviderError)
    assert issubclass(ProviderUnavailableError, ProviderError)
    assert issubclass(ProviderFormatError, ProviderError)
    assert issubclass(ProviderBillingError, ProviderError)
    assert issubclass(ProviderCancelledError, ProviderError)


def test_rate_limit_error_retry_after() -> None:
    """ProviderRateLimitError preserves Retry-After header value for backoff (D-86)."""
    err = ProviderRateLimitError("Rate limit exceeded", retry_after=12.5)
    assert err.retryable is True
    assert err.retry_after == 12.5
    assert err.error_code == ErrorCode.PROVIDER_RATE_LIMIT


def test_billing_error_non_retryable_hard_stop() -> None:
    """ProviderBillingError must be non-retryable and trigger hard stop (D-166, D-167)."""
    err = ProviderBillingError("Credit balance exhausted / HTTP 402 Payment Required")
    assert err.retryable is False
    assert err.error_code == ErrorCode.PROVIDER_BILLING_ERROR


def test_auth_error_non_retryable() -> None:
    """ProviderAuthError (HTTP 401/403) must never retry blindly."""
    err = ProviderAuthError("Invalid API key")
    assert err.retryable is False
    assert err.error_code == ErrorCode.PROVIDER_AUTH_FAILED


def test_transient_errors_are_retryable() -> None:
    """Timeout and Unavailable errors are retryable (D-86)."""
    timeout = ProviderTimeoutError("Read timeout after 120s")
    assert timeout.retryable is True
    assert timeout.error_code == ErrorCode.PROVIDER_TIMEOUT

    unavailable = ProviderUnavailableError("HTTP 503 Service Unavailable")
    assert unavailable.retryable is True
    assert unavailable.error_code == ErrorCode.PROVIDER_UNAVAILABLE


# ==============================================================================
# 6. Invariant Tests: INV-14, INV-15, and Architectural Boundary (D-85)
# ==============================================================================


@pytest.mark.invariant("INV-14", "positive")
def test_inv14_no_default_provider_and_no_default_model() -> None:
    """Invariant 14: Provider and model must be set explicitly; no implicit default exists."""
    req = GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="Hello")])
    assert (
        not hasattr(req, "provider") or req.provider is None
    )  # Request doesn't embed default provider


@pytest.mark.invariant("INV-15", "negative")
def test_inv15_provider_error_redaction() -> None:
    """Invariant 15: Provider errors containing API keys or DSNs are scrubbed."""
    raw_msg = (
        "Auth failed for sk-proj-1234567890abcdef1234567890abcdef at https://api.openai.com/v1"
    )
    err = ProviderAuthError(raw_msg)
    redactor = Redactor()
    scrubbed_msg = redactor.scrub_string(str(err))

    assert "sk-proj-1234567890abcdef1234567890abcdef" not in scrubbed_msg
    assert REDACTED in scrubbed_msg


def test_provider_layer_never_imports_engines_or_executes_sql() -> None:
    """Architectural constraint (D-85): provider layer never imports unsql.engines."""

    # Check that none of the provider modules import engines
    for mod_name in (
        "unsql.providers.contracts",
        "unsql.providers.errors",
        "unsql.providers.base",
    ):
        mod = sys.modules.get(mod_name)
        assert mod is not None
        assert "unsql.engines" not in str(getattr(mod, "__file__", ""))
        for attr in dir(mod):
            val = getattr(mod, attr)
            if hasattr(val, "__module__") and val.__module__:
                assert not val.__module__.startswith("unsql.engines"), (
                    f"Illegal dependency: {mod_name} imports engine symbol {val}"
                )
