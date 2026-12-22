"""Unit tests for Phase 5 Packet 5.5: Orchestration & Event Wiring (INV-02, INV-10, D-14).

Tests:
- End-to-end turn lifecycle driven by SessionOrchestrator across TurnStateMachine states.
- EventBus dispatch of typed domain events throughout turn progression.
- Policy-enforced execution gateway routing with audit logging.
- Handling of policy denials stopping turn in failed terminal state.
- Ambiguous user input short-circuiting before database grounding or model calls.
"""

from __future__ import annotations

import json
from collections.abc import Generator

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    TurnResult,
)
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import Event, EventBus
from unsql.providers.testing import ScriptedProvider
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.router import IntentRouter


def make_context(
    db_path: str = ":memory:",
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


@pytest.fixture
def sqlite_adapter() -> Generator[SqliteEngineAdapter, None, None]:
    ctx = make_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL, email TEXT);")
    raw.execute("INSERT INTO users (id, username, email) VALUES (1, 'alice', 'alice@example.com');")
    raw.execute("INSERT INTO users (id, username, email) VALUES (2, 'bob', 'bob@example.com');")
    try:
        yield adapter
    finally:
        adapter.disconnect()


def test_orchestrator_sql_read_turn_lifecycle(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Direct SQL read query transitions through full state machine emitting all events."""
    redactor = Redactor()
    event_bus = EventBus(redactor=redactor)
    captured_events: list[Event] = []
    event_bus.subscribe(
        lambda e: captured_events.append(e) if isinstance(e, Event) else None,
        event_type="*",
    )

    gateway = ExecutionGateway(sqlite_adapter, event_bus=event_bus)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
        event_bus=event_bus,
    )

    result = orchestrator.execute_turn("SELECT id, username FROM users ORDER BY id;")

    assert isinstance(result, TurnResult)
    assert result.outcome == "Success"
    assert len(result.step_results) == 1
    step_res = result.step_results[0]
    assert step_res["status"] == "ok"
    assert len(step_res["rows"]) == 2
    assert step_res["rows"][0]["username"] == "alice"
    assert step_res["rows"][1]["username"] == "bob"

    # Verify event types published on event bus
    event_types = [e.event_type for e in captured_events]
    assert "turn.received" in event_types
    assert "turn.routed" in event_types
    assert "turn.grounded" in event_types
    assert "plan.proposed" in event_types
    assert "plan.validated" in event_types
    assert "turn.completed" in event_types


def test_orchestrator_natural_language_read_turn(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Natural language query plans through provider and executes successfully."""
    provider = ScriptedProvider()
    plan_payload = {
        "purpose": "Query users",
        "category": "read",
        "targets": [{"name": "users", "kind": "table"}],
        "preconditions": [],
        "postconditions": [{"type": "result_shape", "parameters": {}}],
        "assumptions": [],
    }
    stmt_payload = {
        "sql": "SELECT id, username FROM users WHERE id = :user_id;",
        "parameters": {"user_id": 1},
        "expected_kind": "select",
        "intended_resources": [{"name": "users", "kind": "table"}],
        "explanation": "Query user 1",
    }
    provider.queue_response(json.dumps(plan_payload))
    provider.queue_response(json.dumps(stmt_payload))

    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
        default_provider=provider,
    )

    result = orchestrator.execute_turn("Get user Alice")

    assert result.outcome == "Success"
    assert len(result.step_results) == 1
    assert result.step_results[0]["status"] == "ok"
    assert result.step_results[0]["rows"][0]["username"] == "alice"


@pytest.mark.parametrize("expected_column", ["username", "email"])
def test_model_read_checks_columns_even_when_empty(
    sqlite_adapter: SqliteEngineAdapter, expected_column: str
) -> None:
    provider = ScriptedProvider()
    provider.queue_response(
        json.dumps(
            {
                "purpose": "List users with ID 999",
                "category": "read",
                "targets": [{"name": "users", "kind": "table"}],
                "postconditions": [
                    {
                        "type": "result_shape",
                        "parameters": {"expected_columns": [expected_column], "min_rows": 1},
                    }
                ],
            }
        )
    )
    provider.queue_response(
        json.dumps(
            {
                "sql": "SELECT username FROM users WHERE id = :user_id;",
                "parameters": {"user_id": 999},
                "expected_kind": "select",
                "intended_resources": [{"name": "users", "kind": "table"}],
                "explanation": "Find the requested username.",
            }
        )
    )
    orchestrator = SessionOrchestrator(
        gateway=ExecutionGateway(sqlite_adapter),
        default_provider=provider,
    )

    result = orchestrator.execute_turn("Which username belongs to user 999?")

    if expected_column == "email":
        assert result.outcome == "Failed"
        assert "Expected columns" in result.summary
    else:
        assert result.outcome == "Success"
        assert result.step_results[0]["rows"] == []
        assert result.step_results[0]["columns"] == ["username"]


def test_orchestrator_policy_denial_halts_turn(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Policy denial halts turn in failed state without execution."""
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-mutation")
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    # In ask-on-mutation mode without an interactive approval broker, mutations are denied
    result = orchestrator.execute_turn("DELETE FROM users WHERE id = 1;")

    assert result.outcome == "Failed"
    assert len(result.step_results) == 1
    assert result.step_results[0]["status"] == "error"
    err_text = result.step_results[0]["error"].lower()
    assert "approval" in err_text or "policy" in err_text


def test_orchestrator_clarification_skips_execution(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Ambiguous query returns clarification without engine calls."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn("update")

    assert result.outcome == "Failed"
    assert "clarify" in result.summary.lower() or "update" in result.summary.lower()
    assert result.step_results == []
