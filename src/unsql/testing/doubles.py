"""Deterministic test doubles, fake adapters, and harness primitives (D-72, D-153).

Provides:
- FrozenClock (deterministic time control)
- SequentialIdSource (deterministic monotonic Crockford Base32 IDs)
- RecordingEventBus (transparent event recording with assertions)
- MemoryAuditStore (in-memory cryptographically verified audit sink)
- FakeEngineAdapter (simulated database engine with fault injection)
- ScriptedProvider (simulated model provider with canned responses and prompt capture)
- FakeApprovalBroker (simulated operator approval workflow)
- FakeClarificationBroker (simulated operator clarification dialog)
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.ids import generate_id
from unsql.domain.redaction import Redactor, RedactorProtocol
from unsql.events.audit import compute_event_hash
from unsql.events.bus import Event, EventBus


class Clock(Protocol):
    """Protocol for injected time sources (D-11, D-72)."""

    def time(self) -> float: ...

    def now(self) -> datetime: ...


class FrozenClock:
    """Deterministic, controllable clock double (D-72)."""

    def __init__(self, initial_time: float | datetime | None = None) -> None:
        if initial_time is None:
            self._current = datetime(2026, 11, 6, 12, 0, 0, tzinfo=UTC)
        elif isinstance(initial_time, (int, float)):
            self._current = datetime.fromtimestamp(initial_time, tz=UTC)
        else:
            self._current = initial_time

    def time(self) -> float:
        """Return current Unix timestamp in seconds."""
        return self._current.timestamp()

    def now(self) -> datetime:
        """Return current datetime."""
        return self._current

    def advance(self, seconds: float) -> None:
        """Advance time forward by specified seconds."""
        self._current += timedelta(seconds=seconds)

    def set(self, target: float | datetime) -> None:
        """Explicitly set current time."""
        if isinstance(target, (int, float)):
            self._current = datetime.fromtimestamp(target, tz=UTC)
        else:
            self._current = target


class IdSource(Protocol):
    """Protocol for deterministic ID generation (D-11, D-72)."""

    def generate(self, prefix: str) -> str: ...


class SequentialIdSource:
    """Deterministic ID generator producing monotonic Crockford Base32 ULIDs (D-72)."""

    def __init__(self, seed: int = 1) -> None:
        self._counter = seed

    def generate(self, prefix: str) -> str:
        """Generate next deterministic ULID with the given prefix."""
        fixed_timestamp_ms = 1_700_000_000_000
        rand_bytes = self._counter.to_bytes(10, byteorder="big")
        self._counter += 1
        return generate_id(prefix, timestamp_ms=fixed_timestamp_ms, random_bytes=rand_bytes)


class RecordingEventBus:
    """EventBus double that records all published events for assertion verification."""

    def __init__(self, redactor: RedactorProtocol | None = None) -> None:
        self.redactor = redactor or Redactor()
        self.bus = EventBus(redactor=self.redactor)
        self.recorded_events: list[Event | AuditEvent] = []
        self.bus.subscribe(self.recorded_events.append, event_type="*")

    def publish(self, event: Event | AuditEvent) -> None:
        """Publish event through the bus."""
        self.bus.publish(event)

    def subscribe(
        self,
        handler: Callable[[Event | AuditEvent], None],
        *,
        event_type: str = "*",
        critical: bool = False,
    ) -> Callable[[], None]:
        """Subscribe external handler."""
        return self.bus.subscribe(handler, event_type=event_type, critical=critical)

    def events_of_type(self, event_type: str) -> list[Event | AuditEvent]:
        """Return recorded events matching the given event_type."""
        return [e for e in self.recorded_events if e.event_type == event_type]

    def assert_emitted(self, event_type: str, count: int | None = None) -> None:
        """Assert that an event type was emitted a specified number of times."""
        matches = self.events_of_type(event_type)
        if count is not None and len(matches) != count:
            msg = f"Expected {count} events of type '{event_type}', but recorded {len(matches)}"
            raise AssertionError(msg)
        if count is None and not matches:
            msg = f"Expected at least one event of type '{event_type}', but found none"
            raise AssertionError(msg)


class MemoryAuditStore:
    """In-memory append-only audit sink with cryptographic hash verification (D-72)."""

    def __init__(self, session_id: str, redactor: RedactorProtocol | None = None) -> None:
        self.session_id = session_id
        self.redactor = redactor or Redactor()
        self.events: list[AuditEvent] = []
        self._prev_hash: str | None = None
        self._seq = 0

    def append(  # noqa: PLR0913, PLR0917
        self,
        event_type: str,
        payload: dict[str, Any],
        correlation_id: str,
        actor: Actor,
        turn_id: str | None = None,
        plan_id: str | None = None,
        step_id: str | None = None,
        timestamp: str | None = None,
    ) -> AuditEvent:
        """Record an audited event in-memory with full cryptographic chaining."""
        clean_payload = self.redactor.redact(payload)
        event_id = generate_id("evt_")
        if timestamp is None:
            timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        seq = self._seq
        prev_hash = self._prev_hash

        event_dict: dict[str, Any] = {
            "schema_version": "1.0",
            "event_id": event_id,
            "correlation_id": correlation_id,
            "session_id": self.session_id,
            "turn_id": turn_id,
            "plan_id": plan_id,
            "step_id": step_id,
            "timestamp": timestamp,
            "actor": actor.model_dump(),
            "event_type": event_type,
            "payload": clean_payload,
            "seq": seq,
            "prev_hash": prev_hash,
        }

        event_hash = compute_event_hash(event_dict)
        event_dict["event_hash"] = event_hash

        audit_event = AuditEvent.model_validate(event_dict)
        self.events.append(audit_event)

        self._prev_hash = event_hash
        self._seq += 1

        return audit_event

    def read_all(self) -> list[AuditEvent]:
        """Return all recorded events."""
        return list(self.events)


class FakeEngineAdapter:
    """Simulated database adapter supporting transactions, results, and fault injection."""

    def __init__(self) -> None:
        self.connected = False
        self.in_transaction = False
        self.executed_statements: list[tuple[str, dict[str, Any] | None]] = []
        self.canned_results: dict[str, list[dict[str, Any]]] = {}
        self.error_to_raise: Exception | None = None

    def connect(self) -> None:
        if self.error_to_raise:
            raise self.error_to_raise
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def begin(self) -> None:
        self.in_transaction = True

    def commit(self) -> None:
        self.in_transaction = False

    def rollback(self) -> None:
        self.in_transaction = False

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if self.error_to_raise:
            raise self.error_to_raise
        self.executed_statements.append((sql, params))
        return self.canned_results.get(sql, [])


class ScriptedProvider:
    """Simulated AI provider returning deterministic scripted payloads and logging prompts."""

    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.responses: list[dict[str, Any]] = list(responses) if responses else []
        self.recorded_prompts: list[Any] = []
        self.error_to_raise: Exception | None = None

    def generate(self, prompt: Any) -> dict[str, Any]:
        """Return next scripted response or raise configured fault."""
        if self.error_to_raise:
            raise self.error_to_raise
        self.recorded_prompts.append(prompt)
        if not self.responses:
            return {"statement": "SELECT 1", "intent": "fallback"}
        return self.responses.pop(0)


class FakeApprovalBroker:
    """Simulated operator approval broker."""

    def __init__(self, default_decision: str = "approved") -> None:
        self.default_decision = default_decision
        self.rules: dict[str, str] = {}
        self.recorded_requests: list[dict[str, Any]] = []

    def request_approval(self, request_payload: dict[str, Any]) -> str:
        """Return configured decision for step or fallback to default."""
        self.recorded_requests.append(request_payload)
        step_id = str(request_payload.get("step_id", ""))
        return self.rules.get(step_id, self.default_decision)


class FakeClarificationBroker:
    """Simulated operator clarification dialog double."""

    def __init__(self, answers: dict[str, str] | None = None) -> None:
        self.answers = dict(answers) if answers else {}
        self.recorded_questions: list[str] = []

    def ask(self, question: str) -> str:
        """Return scripted answer or default 'yes'."""
        self.recorded_questions.append(question)
        return self.answers.get(question, "yes")
