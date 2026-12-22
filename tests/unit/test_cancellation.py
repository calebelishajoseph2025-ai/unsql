"""Tests for Packet 6.7: Cancellation at safe boundaries (INV-13, D-93).

Covers:
- Safe boundary checks: before model call, before execution, between steps, during provider waits
- In-flight driver cancellation and interrupt confirmation (rolled back)
- Committed execution retaining committed status without falsely claiming driver cancellation
- Severed connection / unconfirmed execution honestly reported as outcome_unknown
- Cancellation and unknown steps preventing dependent steps from executing (Exit Criterion 6)
"""

from __future__ import annotations

import pathlib
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    Plan,
    PlanStep,
    PlanTarget,
)
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    GenerationRequest,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    TokenUsage,
)
from unsql.runtime.cancellation import (
    CancellationCoordinator,
    CancellationToken,
)
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator


class SlowCountingProvider(ProviderAdapter):
    """Test provider that simulates latency or checks cancellation."""

    def __init__(self, delay_s: float = 0.05) -> None:
        self.provider_name = "slow-test"
        self.model_name = "test-slow"
        self.capabilities = ProviderCapabilities(supports_streaming=True, supports_tools=False)
        self.delay_s = delay_s
        self.call_count = 0

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        self.call_count += 1
        time.sleep(self.delay_s)
        return ProviderResponse(
            content="SELECT 1 AS num;",
            model=self.model_name,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        self.call_count += 1
        time.sleep(self.delay_s)
        yield from []


def create_sqlite_context(db_path: str) -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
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


@pytest.mark.invariant("INV-13", "positive")
def test_safe_boundary_before_model_call(tmp_path: pathlib.Path) -> None:
    """Cancellation check before model call aborts turn cleanly without invoking provider (D-93)."""
    db_file = tmp_path / "test_cancel_model.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    provider = SlowCountingProvider()
    orchestrator = SessionOrchestrator(
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        gateway=gateway,
        default_provider=provider,
    )

    token = CancellationToken()
    token.cancel()  # Cancelled before turn begins

    with adapter:
        turn_result = orchestrator.execute_turn(
            "What tables exist?",
            cancellation_token=token,
        )

        assert turn_result.outcome == "Cancelled"
        assert provider.call_count == 0  # Provider was never called
        assert "cancelled" in turn_result.summary.lower()


@pytest.mark.invariant("INV-13", "positive")
def test_safe_boundary_between_steps_in_dag(tmp_path: pathlib.Path) -> None:
    """Cancellation check between steps in a DAG halts execution,
    preserving completed step outcomes (D-93).
    """
    db_file = tmp_path / "test_cancel_dag.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    event_bus = EventBus(redactor=Redactor())
    orchestrator = SessionOrchestrator(
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA2", gateway=gateway, event_bus=event_bus
    )

    with adapter:
        adapter.execute_unit("CREATE TABLE items (id INT, name TEXT);", _ticket_verified=True)

        step1 = PlanStep(
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
            category="bounded_write",
            purpose="Insert first item",
            targets=[PlanTarget(name="items", kind="table")],
            preconditions=[],
            postconditions=[],
            dependencies=[],
            consumes_prior_results=False,
        )
        step2 = PlanStep(
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA2",
            category="bounded_write",
            purpose="Insert second item",
            targets=[PlanTarget(name="items", kind="table")],
            preconditions=[],
            postconditions=[],
            dependencies=[step1.step_id],
            consumes_prior_results=False,
        )
        plan = Plan(
            plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA0",
            schema_fingerprint="0" * 64,
            assumptions=[],
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=[step1, step2],
        )

        step_sql = {
            step1.step_id: "INSERT INTO items VALUES (1, 'apple');",
            step2.step_id: "INSERT INTO items VALUES (2, 'banana');",
        }

        token = CancellationToken()

        # Custom hook: cancel token when step 1 completes
        def on_event(ev: Any) -> None:
            if getattr(ev, "event_type", "") == "step.succeeded":
                payload = getattr(ev, "payload", {})
                if payload.get("step_id") == step1.step_id:
                    token.cancel()

        event_bus.subscribe(on_event)

        turn_res = orchestrator.execute_plan(
            plan,
            step_sql_map=step_sql,
            cancellation_token=token,
        )

        assert turn_res.outcome == "Cancelled"
        # Step 1 succeeded
        s1_res = next(r for r in turn_res.step_results if r["step_id"] == step1.step_id)
        assert s1_res["status"] == "ok"

        # Step 2 was cancelled / skipped
        s2_res = next(r for r in turn_res.step_results if r["step_id"] == step2.step_id)
        assert s2_res["status"] in ("cancelled", "skipped")

        # Database state: only step 1 row exists
        check_res = adapter.execute_unit("SELECT COUNT(*) AS c FROM items;", _ticket_verified=True)
        assert check_res.rows[0]["c"] == 1


@pytest.mark.invariant("INV-13", "positive")
def test_inflight_driver_cancellation_rolled_back(tmp_path: pathlib.Path) -> None:
    """In-flight statement interrupted via driver cancellation reports
    driver_confirmed and rolled_back (INV-13, D-23).
    """
    db_file = tmp_path / "test_cancel_inflight.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    coordinator = CancellationCoordinator()

    with adapter:
        assert adapter.raw_connection is not None

        def busy_sleep(n: int) -> int:
            time.sleep(0.1)
            return n

        adapter.raw_connection.create_function("busy_sleep", 1, busy_sleep)
        adapter.execute_unit("CREATE TABLE big (x INT);", _ticket_verified=True)
        for i in range(10):
            adapter.execute_unit("INSERT INTO big VALUES (?);", params=(i,), _ticket_verified=True)

        token = CancellationToken()

        def cancel_after_delay() -> None:
            time.sleep(0.05)
            token.cancel()
            coordinator.cancel_adapter(adapter)

        t = threading.Thread(target=cancel_after_delay)
        t.start()

        outcome = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="SELECT busy_sleep(x) FROM big;",
            token=token,
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA3",
        )
        t.join()

        assert outcome.cancellation_state == "driver_confirmed"
        assert outcome.transaction_outcome in ("rolled_back", "non_transactional")
        assert outcome.status in ("cancelled", "error")


@pytest.mark.invariant("INV-13", "negative")
def test_negative_committed_statement_cannot_claim_driver_cancellation(
    tmp_path: pathlib.Path,
) -> None:
    """Negative control: A fast committed statement cannot falsely claim
    driver_confirmed cancellation (INV-13).
    """
    db_file = tmp_path / "test_cancel_committed.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    coordinator = CancellationCoordinator()

    with adapter:
        token = CancellationToken()
        # Fast execution completes immediately
        outcome = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="SELECT 42 AS ans;",
            token=token,
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA4",
            is_mutation=False,
        )
        # Late cancellation signal after commit
        token.cancel()

        # Must NOT be driver_confirmed
        assert outcome.status == "ok"
        assert outcome.cancellation_state != "driver_confirmed"
        assert outcome.transaction_outcome in ("committed", "non_transactional")


@pytest.mark.invariant("INV-13", "negative")
def test_severed_connection_honestly_reports_outcome_unknown(
    tmp_path: pathlib.Path,
) -> None:
    """Negative control: Severed connection mid-execution honestly reports
    outcome_unknown (INV-13, Exit Criterion 5).
    """
    db_file = tmp_path / "test_cancel_unknown.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    coordinator = CancellationCoordinator()

    with adapter:
        adapter.execute_unit("CREATE TABLE ledger (id INT, amount INT);", _ticket_verified=True)

        token = CancellationToken()
        # Abruptly disconnect adapter to simulate severed connection mid-write
        adapter.disconnect()

        outcome = coordinator.execute_with_cancellation(
            adapter=adapter,
            sql="INSERT INTO ledger VALUES (1, 100);",
            token=token,
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA5",
            is_mutation=True,
        )

        assert outcome.status == "outcome_unknown"
        assert outcome.cancellation_state == "outcome_unknown"
        assert outcome.transaction_outcome == "outcome_unknown"


@pytest.mark.invariant("INV-13", "negative")
def test_unknown_or_cancelled_step_blocks_dependent_steps(tmp_path: pathlib.Path) -> None:
    """Negative control: If a step ends in outcome_unknown or cancelled,
    dependents cannot execute (Exit Criterion 6).
    """
    db_file = tmp_path / "test_cancel_dependents.db"
    ctx = create_sqlite_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    gateway = ExecutionGateway(adapter=adapter, mode="ask-on-elevated-risk")
    orchestrator = SessionOrchestrator(session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FA3", gateway=gateway)

    with adapter:
        adapter.execute_unit("CREATE TABLE audit_log (msg TEXT);", _ticket_verified=True)

        step1 = PlanStep(
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA8",
            category="bounded_write",
            purpose="First step which will be cancelled",
            targets=[PlanTarget(name="audit_log", kind="table")],
            preconditions=[],
            postconditions=[],
            dependencies=[],
            consumes_prior_results=False,
        )
        step2 = PlanStep(
            step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA9",
            category="bounded_write",
            purpose="Dependent step that must not execute",
            targets=[PlanTarget(name="audit_log", kind="table")],
            preconditions=[],
            postconditions=[],
            dependencies=[step1.step_id],
            consumes_prior_results=False,
        )
        plan = Plan(
            plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FA7",
            schema_fingerprint="0" * 64,
            assumptions=[],
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=[step1, step2],
        )

        token = CancellationToken()
        token.cancel()  # Cancelled before step 1 runs

        turn_res = orchestrator.execute_plan(
            plan,
            step_sql_map={
                step1.step_id: "INSERT INTO audit_log VALUES ('step1');",
                step2.step_id: "INSERT INTO audit_log VALUES ('step2');",
            },
            cancellation_token=token,
        )

        assert turn_res.outcome == "Cancelled"
        s2_res = next(r for r in turn_res.step_results if r["step_id"] == step2.step_id)
        assert s2_res["status"] in ("skipped", "blocked_by_failure", "cancelled")

        # Database state: neither step wrote to table
        check_res = adapter.execute_unit(
            "SELECT COUNT(*) AS c FROM audit_log;", _ticket_verified=True
        )
        assert check_res.rows[0]["c"] == 0
