"""Typed and ordered event bus with correlation IDs and failure isolation (D-31, D-65, D-156).

Rules:
- EventBus(None) raises RedactorRequired (D-156).
- Every event is redacted before any subscriber receives it (D-31).
- Critical subscribers (audit) run synchronously and propagate exceptions (INV-10).
- Non-critical subscribers are failure-isolated.
- Subscription patterns support exact match, namespace wildcard, and global '*'.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.errors import RedactorRequired
from unsql.domain.ids import generate_id
from unsql.domain.redaction import RedactorProtocol


@dataclass(frozen=True)
class Event:
    """Canonical domain event published onto the EventBus (D-31, D-65)."""

    event_type: str
    payload: dict[str, Any]
    correlation_id: str
    session_id: str
    actor: Actor | dict[str, str] = field(
        default_factory=lambda: Actor(kind="system", id="system_unsql")
    )
    event_id: str = field(default_factory=lambda: generate_id("evt_"))
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    turn_id: str | None = None
    plan_id: str | None = None
    step_id: str | None = None
    seq: int | None = None


SubscriberHandler = Callable[[Event | AuditEvent], None]


@dataclass(frozen=True)
class SubscriberRegistration:
    handler: SubscriberHandler
    pattern: str
    critical: bool


def _matches_pattern(pattern: str, event_type: str) -> bool:
    """Match exact event type, namespace prefix ('namespace.*'), or global ('*')."""
    if pattern in ("*", event_type):
        return True
    if pattern.endswith(".*"):
        prefix = pattern[:-2]
        return event_type.startswith(prefix + ".") or event_type == prefix
    return False


class EventBus:
    """In-memory typed and ordered event bus (D-31, D-156)."""

    def __init__(self, redactor: RedactorProtocol | None = None) -> None:
        if redactor is None:
            raise RedactorRequired("EventBus requires a redactor to be supplied (D-156)")
        self._redactor = redactor
        self._subscribers: list[SubscriberRegistration] = []
        self._event_counter: int = 0
        self._isolated_errors: list[tuple[SubscriberRegistration, Exception]] = []

    @property
    def redactor(self) -> RedactorProtocol:
        return self._redactor

    @property
    def event_counter(self) -> int:
        return self._event_counter

    @property
    def isolated_errors(self) -> list[tuple[SubscriberRegistration, Exception]]:
        return list(self._isolated_errors)

    def subscribe(
        self,
        handler: SubscriberHandler,
        *,
        event_type: str = "*",
        critical: bool = False,
    ) -> Callable[[], None]:
        """Register a subscriber handler.

        - critical=True: exceptions halt dispatch and propagate immediately (audit sink).
        - critical=False: exceptions are caught and isolated (telemetry, UI, notifications).
        """
        reg = SubscriberRegistration(handler=handler, pattern=event_type, critical=critical)
        self._subscribers.append(reg)

        def unsubscribe() -> None:
            if reg in self._subscribers:
                self._subscribers.remove(reg)

        return unsubscribe

    def publish(self, event: Event | AuditEvent) -> None:
        """Publish an event synchronously across subscribers in registration order."""
        self._event_counter += 1

        # Redact the event before any subscriber sees it (D-31, D-156)
        redacted_payload = self._redactor.redact(event.payload)

        redacted_event: Event | AuditEvent
        if isinstance(event, AuditEvent):
            redacted_event = event.model_copy(update={"payload": redacted_payload})
        elif isinstance(event, Event):
            redacted_event = replace(event, payload=redacted_payload)
        else:
            raise TypeError(f"Unsupported event type: {type(event)}")

        event_type = redacted_event.event_type

        # Dispatch synchronously
        for sub in list(self._subscribers):
            if _matches_pattern(sub.pattern, event_type):
                if sub.critical:
                    # Critical subscribers (audit sink) must not fail silently (INV-10)
                    sub.handler(redacted_event)
                else:
                    # Non-critical subscribers are failure-isolated
                    try:
                        sub.handler(redacted_event)
                    except Exception as exc:
                        self._isolated_errors.append((sub, exc))
