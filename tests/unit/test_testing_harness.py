"""Unit tests for deterministic test doubles and harness primitives (D-72, D-153)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from unsql.domain.contracts import Actor
from unsql.domain.redaction import REDACTED
from unsql.events.bus import Event
from unsql.testing import (
    FakeApprovalBroker,
    FakeClarificationBroker,
    FakeEngineAdapter,
    FrozenClock,
    MemoryAuditStore,
    RecordingEventBus,
    ScriptedProvider,
    SequentialIdSource,
)


def test_frozen_clock_deterministic_advancement() -> None:
    t0 = datetime(2026, 11, 6, 10, 0, 0, tzinfo=UTC)
    clock = FrozenClock(t0)

    assert clock.now() == t0
    assert clock.time() == t0.timestamp()

    clock.advance(15.5)
    assert clock.time() == t0.timestamp() + 15.5

    t1 = datetime(2026, 11, 7, 0, 0, 0, tzinfo=UTC)
    clock.set(t1)
    assert clock.now() == t1


def test_sequential_id_source_monotonicity() -> None:
    source = SequentialIdSource(seed=1)
    id1 = source.generate("stp_")
    id2 = source.generate("stp_")

    assert id1.startswith("stp_")
    assert id2.startswith("stp_")
    assert id1 != id2
    # Monotonic generation guarantees string comparison ordering
    assert id2 > id1


def test_recording_event_bus_and_assertions() -> None:
    bus = RecordingEventBus()
    event = Event(
        event_type="test.action",
        correlation_id="trn_1",
        session_id="ses_1",
        payload={"secret_key": "secret12345", "step": 1},
    )
    bus.publish(event)

    bus.assert_emitted("test.action")
    bus.assert_emitted("test.action", count=1)

    # Redaction verified
    recorded = bus.events_of_type("test.action")[0]
    assert recorded.payload["secret_key"] == REDACTED

    with pytest.raises(AssertionError, match="Expected 2 events"):
        bus.assert_emitted("test.action", count=2)

    with pytest.raises(AssertionError, match="found none"):
        bus.assert_emitted("nonexistent.event")


def test_memory_audit_store_chaining_and_redaction() -> None:
    actor = Actor(kind="system", id="test")
    store = MemoryAuditStore(session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV")

    e0 = store.append(
        event_type="session.started",
        payload={"password": "password123"},
        correlation_id="trn_1",
        actor=actor,
    )
    assert e0.seq == 0
    assert e0.prev_hash is None
    assert e0.payload["password"] == REDACTED

    e1 = store.append(
        event_type="exec.intent",
        payload={"sql": "SELECT 1"},
        correlation_id="trn_1",
        actor=actor,
    )
    assert e1.seq == 1
    assert e1.prev_hash == e0.event_hash
    assert len(store.read_all()) == 2


def test_fake_engine_adapter_execution_and_fault_injection() -> None:
    engine = FakeEngineAdapter()
    engine.connect()
    assert engine.connected

    engine.begin()
    assert engine.in_transaction

    engine.canned_results["SELECT 1"] = [{"1": 1}]
    results = engine.execute("SELECT 1")
    assert results == [{"1": 1}]
    assert len(engine.executed_statements) == 1

    engine.commit()
    assert not engine.in_transaction

    # Fault injection
    engine.error_to_raise = OSError("Database connection dropped")
    with pytest.raises(OSError, match="connection dropped"):
        engine.execute("SELECT 2")


def test_scripted_provider_responses_and_faults() -> None:
    provider = ScriptedProvider(
        responses=[
            {"sql": "SELECT name FROM users", "risk": "read"},
            {"sql": "UPDATE users SET active = 1", "risk": "write"},
        ]
    )

    r1 = provider.generate("first user prompt")
    assert r1["sql"] == "SELECT name FROM users"

    r2 = provider.generate("second user prompt")
    assert r2["sql"] == "UPDATE users SET active = 1"

    # Fallback response when queue empty
    r3 = provider.generate("third prompt")
    assert r3["statement"] == "SELECT 1"

    assert len(provider.recorded_prompts) == 3

    # Fault injection
    provider.error_to_raise = TimeoutError("Model API timeout")
    with pytest.raises(TimeoutError, match="timeout"):
        provider.generate("fourth prompt")


def test_fake_approval_and_clarification_brokers() -> None:
    approval = FakeApprovalBroker(default_decision="approved")
    approval.rules["stp_dangerous"] = "denied"

    assert approval.request_approval({"step_id": "stp_safe"}) == "approved"
    assert approval.request_approval({"step_id": "stp_dangerous"}) == "denied"
    assert len(approval.recorded_requests) == 2

    clarification = FakeClarificationBroker(answers={"Which database?": "sqlite"})
    assert clarification.ask("Which database?") == "sqlite"
    assert clarification.ask("Proceed?") == "yes"  # default fallback
    assert len(clarification.recorded_questions) == 2


def test_cohesive_harness_integration() -> None:
    """Test full harness behaving as a unified system (D-72, D-153)."""
    clock = FrozenClock()
    id_source = SequentialIdSource(seed=10)
    bus = RecordingEventBus()
    actor = Actor(kind="system", id="agent")
    audit = MemoryAuditStore(session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    engine = FakeEngineAdapter()
    provider = ScriptedProvider(responses=[{"sql": "SELECT count(*) FROM orders"}])
    approval = FakeApprovalBroker()

    # Step 1: Advance clock and generate step ID
    clock.advance(1.0)
    step_id = id_source.generate("stp_")

    # Step 2: Query provider
    proposal = provider.generate("count orders")
    assert proposal["sql"] == "SELECT count(*) FROM orders"

    # Step 3: Publish event and audit
    event = Event(
        event_type="sql.proposed",
        correlation_id=step_id,
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        step_id=step_id,
        payload={"sql": proposal["sql"]},
    )
    bus.publish(event)
    audit.append(
        event_type="sql.proposed",
        payload={"sql": proposal["sql"]},
        correlation_id=step_id,
        step_id=step_id,
        actor=actor,
    )

    # Step 4: Request approval
    dec = approval.request_approval({"step_id": step_id})
    assert dec == "approved"

    # Step 5: Execute on engine
    engine.execute(proposal["sql"])
    assert len(engine.executed_statements) == 1

    # Verify bus assertions
    bus.assert_emitted("sql.proposed", count=1)
    assert len(audit.read_all()) == 1
