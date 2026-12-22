"""Provider reliability primitives: exponential backoff, circuit breaker, cancellation (D-40, D-86).

Key constants (D-86):
- Retries: base delay 0.5s, doubling, full jitter, Retry-After honored up to 30s.
- Circuit breaker: opens after 5 consecutive failures, half-opens after 30s with 1 probe.
- Timeouts: connect 10s, read 120s non-streaming, 60s idle streaming, 300s total per call.
- Cancellation: backoff waits are interruptible and cancel within 250ms.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from typing import TypeVar

from pydantic import BaseModel, Field

from unsql.domain.errors import ProviderError
from unsql.providers.errors import (
    ProviderCancelledError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)

T = TypeVar("T")

DEFAULT_BASE_DELAY = 0.5
DEFAULT_MAX_DELAY = 30.0
DEFAULT_MAX_RETRIES = 2
CIRCUIT_BREAKER_FAILURES = 5
CIRCUIT_BREAKER_RESET_SECONDS = 30.0


class CircuitBreakerState(StrEnum):
    """Operational states of a provider circuit breaker (D-86)."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker(BaseModel):
    """Tracks endpoint failures and fast-fails requests when unhealthy (D-86)."""

    failure_threshold: int = CIRCUIT_BREAKER_FAILURES
    reset_timeout_seconds: float = CIRCUIT_BREAKER_RESET_SECONDS
    consecutive_failures: int = 0
    state: CircuitBreakerState = CircuitBreakerState.CLOSED
    last_state_change: float = Field(default_factory=time.monotonic)

    def record_success(self) -> None:
        """Reset failures and transition back to CLOSED on successful request."""
        self.consecutive_failures = 0
        self.state = CircuitBreakerState.CLOSED
        self.last_state_change = time.monotonic()

    def record_failure(self) -> None:
        """Increment failure counter and trip breaker if threshold exceeded."""
        self.consecutive_failures += 1
        threshold_reached = self.consecutive_failures >= self.failure_threshold
        if self.state == CircuitBreakerState.HALF_OPEN or threshold_reached:
            self.state = CircuitBreakerState.OPEN
            self.last_state_change = time.monotonic()

    def can_attempt(self) -> bool:
        """Check whether a request is allowed to proceed."""
        if self.state == CircuitBreakerState.CLOSED:
            return True
        if self.state == CircuitBreakerState.OPEN:
            elapsed = time.monotonic() - self.last_state_change
            if elapsed >= self.reset_timeout_seconds:
                self.state = CircuitBreakerState.HALF_OPEN
                self.last_state_change = time.monotonic()
                return True
            return False
        return True  # HALF_OPEN permits probe request

    def check_available(self) -> None:
        """Raise ProviderUnavailableError immediately if breaker is OPEN."""
        if not self.can_attempt():
            msg = (
                f"Circuit breaker is OPEN after {self.consecutive_failures} consecutive failures. "
                f"Fast-failing request without network attempt (D-86)."
            )
            raise ProviderUnavailableError(msg)


class BackoffPolicy(BaseModel):
    """Computes exponential backoff delay with full jitter and Retry-After support (D-40, D-86)."""

    base_delay: float = DEFAULT_BASE_DELAY
    max_delay: float = DEFAULT_MAX_DELAY
    max_retries: int = DEFAULT_MAX_RETRIES

    def compute_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """Calculate wait delay for given retry attempt."""
        if retry_after is not None:
            return min(max(0.0, float(retry_after)), self.max_delay)

        temp = min(self.max_delay, self.base_delay * (2**attempt))
        return random.uniform(0.0, temp)  # noqa: S311 - non-cryptographic backoff jitter


class CancellationToken:
    """Thread-safe cancellation token supporting sub-250ms interruptible waits (D-86)."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        """Signal cancellation."""
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Return True if cancellation was requested."""
        return self._event.is_set()

    def wait(self, timeout: float) -> bool:
        """Wait up to timeout seconds. Return True if cancelled during wait, False if timed out."""
        return self._event.wait(timeout)


class ReliableCaller(BaseModel):
    """Executes provider calls with bounded retry, jittered backoff, and circuit breaker."""

    backoff_policy: BackoffPolicy = Field(default_factory=BackoffPolicy)
    circuit_breaker: CircuitBreaker | None = None

    def execute(
        self,
        func: Callable[[], T],
        cancellation_token: CancellationToken | None = None,
    ) -> T:
        """Execute callable with retries for transient errors."""
        if cancellation_token and cancellation_token.is_cancelled:
            raise ProviderCancelledError("Request cancelled before start")

        if self.circuit_breaker:
            self.circuit_breaker.check_available()

        max_attempts = self.backoff_policy.max_retries + 1
        for attempt in range(max_attempts):
            if cancellation_token and cancellation_token.is_cancelled:
                raise ProviderCancelledError("Request cancelled during retry sequence")

            try:
                res = func()
                if self.circuit_breaker:
                    self.circuit_breaker.record_success()
                return res
            except ProviderError as exc:
                is_last_attempt = attempt >= self.backoff_policy.max_retries
                if not exc.retryable or is_last_attempt:
                    if self.circuit_breaker:
                        self.circuit_breaker.record_failure()
                    raise

                retry_after = None
                if isinstance(exc, ProviderRateLimitError):
                    retry_after = exc.retry_after

                delay = self.backoff_policy.compute_delay(attempt, retry_after)
                if cancellation_token:
                    interrupted = cancellation_token.wait(delay)
                    if interrupted:
                        raise ProviderCancelledError(
                            "Request cancelled during backoff wait (D-86)"
                        ) from exc
                else:
                    time.sleep(delay)

        raise ProviderUnavailableError("Retry loop exhausted without result")
