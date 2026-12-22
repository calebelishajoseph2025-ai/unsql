"""Unit tests for Phase 4 Packet 4.3: Reliability and Circuit Breaker (D-40, D-86).

Tests:
- Exponential backoff with full jitter (base 0.5s, doubling, full jitter, D-86)
- Retry-After header honored up to 30s ceiling (D-86)
- Circuit breaker state transitions (D-86)
- Transient errors retry up to max attempts (D-40)
- Permanent errors fail fast on first attempt without retrying (D-40, D-166, D-167)
- Cancellation interrupts backoff wait within 250ms (D-86)
"""

from __future__ import annotations

import time
from threading import Thread

import pytest

from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderCancelledError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from unsql.providers.reliability import (
    BackoffPolicy,
    CancellationToken,
    CircuitBreaker,
    CircuitBreakerState,
    ReliableCaller,
)

# ==============================================================================
# 1. Backoff Policy & Retry-After (D-40, D-86)
# ==============================================================================


def test_backoff_delay_exponential_with_jitter() -> None:
    """Delays must be within [0, base * 2^attempt] with max ceiling of 30s (D-86)."""
    policy = BackoffPolicy(base_delay=0.5, max_delay=30.0)

    # Attempt 0: range [0.0, 0.5]
    delays_0 = [policy.compute_delay(0) for _ in range(50)]
    assert all(0.0 <= d <= 0.5 for d in delays_0)
    assert len(set(delays_0)) > 1  # Full jitter ensures variance

    # Attempt 1: range [0.0, 1.0]
    delays_1 = [policy.compute_delay(1) for _ in range(50)]
    assert all(0.0 <= d <= 1.0 for d in delays_1)

    # Attempt 5: range [0.0, 16.0]
    delays_5 = [policy.compute_delay(5) for _ in range(50)]
    assert all(0.0 <= d <= 16.0 for d in delays_5)

    # High attempt: capped at max_delay 30.0s
    delays_10 = [policy.compute_delay(10) for _ in range(50)]
    assert all(0.0 <= d <= 30.0 for d in delays_10)


def test_retry_after_honored_up_to_30s() -> None:
    """Retry-After is honored directly, capped at 30.0s ceiling (D-86)."""
    policy = BackoffPolicy(base_delay=0.5, max_delay=30.0)

    # 12.5s is below ceiling
    assert policy.compute_delay(attempt=0, retry_after=12.5) == 12.5

    # 45.0s exceeds ceiling, must be capped at 30.0s
    assert policy.compute_delay(attempt=0, retry_after=45.0) == 30.0

    # Negative or 0 value
    assert policy.compute_delay(attempt=0, retry_after=-5.0) == 0.0


# ==============================================================================
# 2. Circuit Breaker State Transitions (D-86)
# ==============================================================================


def test_circuit_breaker_transitions() -> None:
    """Breaker opens after 5 failures, half-opens after 30s, closes on probe success (D-86)."""
    cb = CircuitBreaker(failure_threshold=5, reset_timeout_seconds=30.0)
    assert cb.state == CircuitBreakerState.CLOSED

    # 1-4 failures: remains closed
    for _ in range(4):
        cb.record_failure()
        assert cb.state == CircuitBreakerState.CLOSED
        assert cb.can_attempt() is True

    # 5th failure: trips to OPEN
    cb.record_failure()
    assert cb.state == CircuitBreakerState.OPEN
    assert cb.can_attempt() is False

    # Immediate check raises ProviderUnavailableError
    with pytest.raises(ProviderUnavailableError, match="Circuit breaker is OPEN"):
        cb.check_available()

    # Fast forward time past 30s reset timeout
    cb.last_state_change = time.monotonic() - 31.0
    assert cb.can_attempt() is True
    assert cb.state == CircuitBreakerState.HALF_OPEN

    # Probe request succeeds -> transitions back to CLOSED
    cb.record_success()
    assert cb.state == CircuitBreakerState.CLOSED
    assert cb.consecutive_failures == 0


def test_circuit_breaker_half_open_failure_reopens() -> None:
    """A failed probe during HALF_OPEN immediately reopens the circuit breaker."""
    cb = CircuitBreaker(failure_threshold=5, reset_timeout_seconds=30.0)
    for _ in range(5):
        cb.record_failure()
    assert cb.state == CircuitBreakerState.OPEN

    # Advance time to half-open
    cb.last_state_change = time.monotonic() - 31.0
    assert cb.can_attempt() is True
    assert cb.state == CircuitBreakerState.HALF_OPEN

    # Probe fails -> back to OPEN
    cb.record_failure()
    assert cb.state == CircuitBreakerState.OPEN
    assert cb.can_attempt() is False


# ==============================================================================
# 3. Transient Retries vs Permanent Failures (D-40, D-86, D-166, D-167)
# ==============================================================================


def test_transient_error_retries_and_succeeds() -> None:
    """Transient errors (HTTP 429, timeout) retry and succeed if subsequent attempt passes."""
    call_count = 0

    def mock_api_call() -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ProviderRateLimitError("Rate limited", retry_after=0.01)
        if call_count == 2:
            raise ProviderTimeoutError("Read timeout")
        return "success"

    caller = ReliableCaller(
        backoff_policy=BackoffPolicy(base_delay=0.01, max_delay=0.1, max_retries=3),
    )
    result = caller.execute(mock_api_call)
    assert result == "success"
    assert call_count == 3


def test_permanent_error_fails_immediately_without_retry() -> None:
    """Permanent errors (Auth, Billing) fail on first attempt with zero retries."""
    call_count = 0

    def mock_auth_failure() -> str:
        nonlocal call_count
        call_count += 1
        raise ProviderAuthError("HTTP 401 Unauthorized")

    caller = ReliableCaller(
        backoff_policy=BackoffPolicy(base_delay=0.01, max_delay=0.1, max_retries=3),
    )
    with pytest.raises(ProviderAuthError):
        caller.execute(mock_auth_failure)
    assert call_count == 1

    # Billing error (D-166, D-167 hard stop)
    billing_calls = 0

    def mock_billing_failure() -> str:
        nonlocal billing_calls
        billing_calls += 1
        raise ProviderBillingError("HTTP 402 Payment Required")

    with pytest.raises(ProviderBillingError):
        caller.execute(mock_billing_failure)
    assert billing_calls == 1


# ==============================================================================
# 4. Cancellation Interrupts Backoff Within 250ms (D-86)
# ==============================================================================


def test_cancellation_interrupts_backoff_within_250ms() -> None:
    """Cancellation during backoff wait must interrupt execution within 250ms (D-86)."""
    token = CancellationToken()
    caller = ReliableCaller(
        backoff_policy=BackoffPolicy(base_delay=10.0, max_delay=30.0, max_retries=3),
    )

    def mock_failing_call() -> str:
        raise ProviderTimeoutError("Connection timed out")

    def cancel_after_delay() -> None:
        time.sleep(0.05)  # Wait 50ms then cancel
        token.cancel()

    t = Thread(target=cancel_after_delay)
    start_time = time.monotonic()
    t.start()

    with pytest.raises(ProviderCancelledError):
        caller.execute(mock_failing_call, cancellation_token=token)

    elapsed = time.monotonic() - start_time
    t.join()

    # Must be interrupted well within the 250ms contract bound (D-86)
    assert elapsed < 0.250, f"Cancellation took {elapsed * 1000:.1f}ms; must be < 250ms (D-86)"
