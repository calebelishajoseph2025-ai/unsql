"""Unit tests for Phase 4 Packet 4.8: Test Separation (D-40, D-88, D-166).

Tests:
- ScriptedProvider deterministic response generation and request recording.
- ScriptedProvider streaming delta emission.
- LocalHTTPFailureServer dynamic fault injection (429 with Retry-After, 503, 401).
- Live provider test harness skipping cleanly when environment keys are unset.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unsql.domain.errors import ErrorCode
from unsql.providers.adapters import OpenAICompatibleAdapter
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    StreamEventType,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from unsql.providers.testing import (
    LiveCallLedger,
    LocalHTTPFailureServer,
    ScriptedProvider,
)

# ==============================================================================
# 1. ScriptedProvider Tests
# ==============================================================================


def test_scripted_provider_canned_responses_and_recording() -> None:
    """ScriptedProvider yields pre-programmed responses and records call history."""
    provider = ScriptedProvider()
    provider.queue_response('{"proposal": "SELECT 1"}')
    provider.queue_response('{"proposal": "SELECT 2"}')

    req1 = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="Query 1")],
    )
    req2 = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="Query 2")],
    )

    resp1 = provider.generate(req1)
    assert resp1.content == '{"proposal": "SELECT 1"}'
    assert resp1.finish_reason == FinishReason.STOP

    resp2 = provider.generate(req2)
    assert resp2.content == '{"proposal": "SELECT 2"}'

    assert len(provider.requests) == 2
    assert provider.requests[0].messages[0].content == "Query 1"
    assert provider.requests[1].messages[0].content == "Query 2"


def test_scripted_provider_canned_errors() -> None:
    """ScriptedProvider raises injected provider errors."""
    provider = ScriptedProvider()
    provider.queue_error(ProviderRateLimitError("Rate limited", retry_after=2.0))

    req = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="trigger rate limit")],
    )

    with pytest.raises(ProviderRateLimitError) as exc_info:
        provider.generate(req)

    assert exc_info.value.retry_after == 2.0
    assert exc_info.value.error_code == ErrorCode.PROVIDER_RATE_LIMIT


def test_scripted_provider_streaming() -> None:
    """ScriptedProvider emits canned streaming tokens."""
    provider = ScriptedProvider()
    provider.queue_stream_chunks(["SELECT ", "COUNT(*) ", "FROM t"])

    req = GenerationRequest(
        messages=[ChatMessage(role=MessageRole.USER, content="count rows")],
        stream=True,
    )

    events = list(provider.stream(req))
    text_deltas = [e.delta for e in events if e.event_type == StreamEventType.TEXT_DELTA]
    assert "".join(text_deltas) == "SELECT COUNT(*) FROM t"

    finish_events = [e for e in events if e.event_type == StreamEventType.FINISH]
    assert len(finish_events) == 1
    assert finish_events[0].finish_reason == FinishReason.STOP


# ==============================================================================
# 2. LocalHTTPFailureServer Tests
# ==============================================================================


def test_local_failure_server_injects_http_errors() -> None:
    """LocalHTTPFailureServer simulates real HTTP 429, 503, and 401 over loopback socket."""
    server = LocalHTTPFailureServer()
    # The machine name need not resolve to the interface the server is bound to.
    server.server_name = "fixture.invalid"
    with server:
        adapter = OpenAICompatibleAdapter(
            provider_name="test-fault-server",
            model_name="test-model",
            api_key="sk-test-key",
            base_url=server.base_url,
        )

        # 1. Test 429 with Retry-After header
        server.set_response(
            status_code=429,
            body={"error": {"message": "Rate limited by fault server"}},
            headers={"Retry-After": "3"},
        )
        with pytest.raises(ProviderRateLimitError) as exc_429:
            adapter.generate(
                GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="hi")])
            )
        assert exc_429.value.retry_after == 3.0

        # 2. Test 503 Service Unavailable
        server.set_response(
            status_code=503,
            body={"error": {"message": "Service unavailable"}},
        )
        with pytest.raises(ProviderUnavailableError) as exc_503:
            adapter.generate(
                GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="hi")])
            )
        assert exc_503.value.retryable is True

        # 3. Test 401 Unauthorized
        server.set_response(
            status_code=401,
            body={"error": {"message": "Invalid API key"}},
        )
        with pytest.raises(ProviderAuthError) as exc_401:
            adapter.generate(
                GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="hi")])
            )
        assert exc_401.value.retryable is False


# ==============================================================================
# 3. Live Provider Skip and Call Ledger Tests
# ==============================================================================


def test_live_call_ledger_budgeting(tmp_path: Path) -> None:
    """LiveCallLedger tracks provider calls and prevents exceeding daily caps (D-166)."""
    ledger_file = tmp_path / "ledger" / "live-calls.json"
    ledger = LiveCallLedger(ledger_path=ledger_file, max_openrouter_daily=45)

    assert ledger.can_call("openrouter") is True
    assert ledger.get_call_count("openrouter") == 0

    ledger.record_call("openrouter", model="dots-studio/dots-3-note-preview:free")
    assert ledger.get_call_count("openrouter") == 1

    # Simulate cap depletion
    ledger._state["openrouter"]["count"] = 45
    assert ledger.can_call("openrouter") is False


@pytest.mark.live_provider
def test_live_provider_skips_when_key_unset() -> None:
    """Opt-in live provider test skips cleanly when environment variable is unset."""
    nvidia_key = os.getenv("UNSQL_TEST_NVIDIA_API_KEY")
    if not nvidia_key:
        pytest.skip("UNSQL_TEST_NVIDIA_API_KEY is not set; skipping live check (D-166).")

    # If key is set, we ensure it's not empty
    assert len(nvidia_key) >= 8
