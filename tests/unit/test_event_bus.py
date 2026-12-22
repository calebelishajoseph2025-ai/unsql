"""Unit tests for typed and ordered EventBus (D-31, D-65, D-105, D-156)."""

from __future__ import annotations

import time
from typing import Any

import pytest

from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.errors import RedactorRequired
from unsql.domain.redaction import REDACTED, Redactor
from unsql.events.bus import Event, EventBus


class DummyPassThroughRedactor:
    """Negative control: dummy redactor that fails to scrub secrets (D-156)."""

    def redact(self, data: Any) -> Any:
        return data


def test_event_bus_requires_redactor() -> None:
    """EventBus(None) must raise RedactorRequired (D-156)."""
    with pytest.raises(RedactorRequired, match="EventBus requires a redactor"):
        EventBus(None)


def test_event_bus_redacts_payload_before_dispatch() -> None:
    """Real Redactor scrubs credentials before any subscriber receives the event."""
    redactor = Redactor()
    bus = EventBus(redactor=redactor)

    received_events: list[Event | AuditEvent] = []
    bus.subscribe(received_events.append, event_type="*")

    event = Event(
        event_type="test.credentials",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={
            "username": "admin",
            "password": "verysecretpassword123",
            "token": "sk-1234567890abcdef1234567890",
        },
    )

    bus.publish(event)

    assert len(received_events) == 1
    received = received_events[0]
    assert received.payload["username"] == "admin"
    assert received.payload["password"] == REDACTED
    assert received.payload["token"] == REDACTED


def test_negative_control_pass_through_redactor_leaks_secrets() -> None:
    """Negative control: dummy redactor proves that without real redaction, secrets leak."""
    bus = EventBus(redactor=DummyPassThroughRedactor())

    received_events: list[Event | AuditEvent] = []
    bus.subscribe(received_events.append, event_type="*")

    secret_val = "plaintext_secret_token_123"  # noqa: S105
    event = Event(
        event_type="test.leak",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"password": secret_val},
    )

    bus.publish(event)

    assert len(received_events) == 1
    # Negative control verifies the leak happens when redactor is a no-op
    assert received_events[0].payload["password"] == secret_val


def test_event_bus_ordered_synchronous_dispatch() -> None:
    """Subscribers receive events in publication sequence and registration order."""
    bus = EventBus(redactor=Redactor())
    log: list[str] = []

    bus.subscribe(lambda e: log.append(f"Sub1:{e.event_type}"), event_type="*")
    bus.subscribe(lambda e: log.append(f"Sub2:{e.event_type}"), event_type="*")

    e1 = Event(
        event_type="event.first",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"step": 1},
    )
    e2 = Event(
        event_type="event.second",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"step": 2},
    )

    bus.publish(e1)
    bus.publish(e2)

    assert log == [
        "Sub1:event.first",
        "Sub2:event.first",
        "Sub1:event.second",
        "Sub2:event.second",
    ]
    assert bus.event_counter == 2


def test_critical_subscriber_propagates_failure() -> None:
    """Critical subscriber failure (e.g. audit disk full) must halt and propagate (INV-10)."""
    bus = EventBus(redactor=Redactor())

    def failing_audit_sink(_event: Event | AuditEvent) -> None:
        raise OSError("Audit sink disk full")

    bus.subscribe(failing_audit_sink, critical=True)

    event = Event(
        event_type="exec.intent",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"sql": "DROP TABLE users"},
    )

    with pytest.raises(OSError, match="Audit sink disk full"):
        bus.publish(event)


def test_non_critical_subscriber_failure_isolation() -> None:
    """Non-critical subscriber failure is isolated and does not stop other subscribers."""
    bus = EventBus(redactor=Redactor())
    sub2_received: list[str] = []

    def flaky_telemetry(_event: Event | AuditEvent) -> None:
        raise RuntimeError("Telemetry network timeout")

    def stable_subscriber(event: Event | AuditEvent) -> None:
        sub2_received.append(event.event_type)

    bus.subscribe(flaky_telemetry, critical=False)
    bus.subscribe(stable_subscriber, critical=False)

    event = Event(
        event_type="telemetry.ping",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"status": "ok"},
    )

    # Must NOT raise
    bus.publish(event)

    assert len(sub2_received) == 1
    assert sub2_received[0] == "telemetry.ping"
    assert len(bus.isolated_errors) == 1
    assert isinstance(bus.isolated_errors[0][1], RuntimeError)


def test_pattern_matching_and_unsubscribe() -> None:
    """Test wildcard, prefix matching, and unsubscription."""
    bus = EventBus(redactor=Redactor())
    machine_events: list[str] = []

    unsub = bus.subscribe(
        lambda e: machine_events.append(e.event_type),
        event_type="machine.*",
    )

    bus.publish(
        Event(
            event_type="machine.state",
            correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            payload={"to": "ROUTED"},
        )
    )
    bus.publish(
        Event(
            event_type="policy.decision",
            correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            payload={"effect": "allow"},
        )
    )

    assert machine_events == ["machine.state"]

    # Now unsubscribe
    unsub()

    bus.publish(
        Event(
            event_type="machine.state",
            correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            payload={"to": "PLANNED"},
        )
    )

    assert machine_events == ["machine.state"]  # No change after unsub


def test_event_bus_audit_event_support() -> None:
    """AuditEvent models can be published and redacted directly."""
    bus = EventBus(redactor=Redactor())
    received: list[Event | AuditEvent] = []
    bus.subscribe(received.append, event_type="*")

    audit_ev = AuditEvent(
        event_id="evt_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        timestamp="2026-11-06T12:00:00Z",
        actor=Actor(kind="system", id="unsql_core"),
        event_type="exec.intent",
        payload={"secret_token": "secret12345", "query": "SELECT 1"},
        seq=0,
        prev_hash=None,
        event_hash="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )

    bus.publish(audit_ev)

    assert len(received) == 1
    assert received[0].payload["secret_token"] == REDACTED
    assert received[0].payload["query"] == "SELECT 1"


def test_event_bus_performance_budget() -> None:
    """Event bus handles >= 5000 events/second per D-105 budget."""
    bus = EventBus(redactor=Redactor())
    count = 0

    def counter(_e: Event | AuditEvent) -> None:
        nonlocal count
        count += 1

    bus.subscribe(counter, event_type="*")

    event = Event(
        event_type="perf.test",
        correlation_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        payload={"k": "v"},
    )

    start = time.perf_counter()
    for _ in range(5000):
        bus.publish(event)
    duration = time.perf_counter() - start

    assert count == 5000
    events_per_sec = 5000 / duration
    # Budget: at least 5000 events/sec -> duration must be <= 1.0 second
    assert duration < 1.0, f"Took {duration:.3f}s for 5000 events ({events_per_sec:.0f} ev/s)"
