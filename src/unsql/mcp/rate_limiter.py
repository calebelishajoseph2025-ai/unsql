"""Rate limiting for Model Context Protocol callers (D-87).

Enforces call limits (default 60 requests per minute) to prevent token exhaustion,
denial of service, and runaway automated loops.
"""

from __future__ import annotations

import time
from collections import deque
from threading import Lock


class RateLimitExceeded(Exception):
    """Raised when an MCP client exceeds its allocated request rate."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        super().__init__(f"Rate limit exceeded: maximum {limit} requests per {window_seconds:.0f}s")
        self.limit = limit
        self.window_seconds = window_seconds


class RateLimiter:
    """Sliding-window rate limiter per client identifier."""

    def __init__(self, max_requests: int = 60, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._history: dict[str, deque[float]] = {}
        self._lock = Lock()

    def check_and_record(self, client_id: str = "default") -> None:
        """Check rate limit for client_id; raises RateLimitExceeded if exceeded."""
        now = time.monotonic()
        with self._lock:
            if client_id not in self._history:
                self._history[client_id] = deque()

            queue = self._history[client_id]
            cutoff = now - self.window_seconds
            while queue and queue[0] < cutoff:
                queue.popleft()

            if len(queue) >= self.max_requests:
                raise RateLimitExceeded(self.max_requests, self.window_seconds)

            queue.append(now)

    def reset(self, client_id: str | None = None) -> None:
        """Reset rate limiter state (useful in testing)."""
        with self._lock:
            if client_id is not None:
                self._history.pop(client_id, None)
            else:
                self._history.clear()
