"""Unit tests for Phase 5 Packet 5.6: Approval, Verification & Turn Result.

Verifies Phase 5 Exit Criteria:
- 1. A real SQLite read request runs end to end and returns verified rows.
- 2. A bounded write requires approval where configured and is re-selected afterward.
- 3. A destructive request is denied without broker, requires typed approval with broker.
- 4. A hallucinated table/column is blocked before execution.
- 5. Schema changed between generation and execution invalidates the proposal.
- 6. The audit log reconstructs the entire turn.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    TurnResult,
)
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.events.bus import EventBus
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalRequest,
    ApprovalResponse,
    InjectableApprovalBroker,
)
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
    raw.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL);")
    raw.execute("INSERT INTO users (id, username, email) VALUES (1, 'alice', 'alice@example.com');")
    raw.execute("INSERT INTO users (id, username, email) VALUES (2, 'bob', 'bob@example.com');")
    try:
        yield adapter
    finally:
        adapter.disconnect()


def test_exit_criterion_1_real_sqlite_read_end_to_end(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Exit Criterion 1: A real SQLite read request runs end to end and returns verified rows."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn("SELECT id, username, email FROM users ORDER BY id;")

    assert isinstance(result, TurnResult)
    assert result.outcome == "Success"
    assert len(result.step_results) == 1
    assert result.step_results[0]["status"] == "ok"
    rows = result.step_results[0]["rows"]
    assert len(rows) == 2
    assert rows[0]["username"] == "alice"
    assert rows[1]["username"] == "bob"


def test_exit_criterion_2_bounded_write_approval_and_reselection(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Exit Criterion 2: Bounded write executes after approval, verified by read-back."""
    recorded_requests: list[ApprovalRequest] = []

    def approve_write(req: ApprovalRequest) -> ApprovalResponse:
        recorded_requests.append(req)
        return ApprovalResponse(
            approved=True,
            approval_id=req.approval_id,
            typed_token=req.expected_confirmation_token,
        )

    broker = ApprovalBroker(provider=InjectableApprovalBroker(callback=approve_write))
    gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-mutation", approval_broker=broker)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    write_sql = "INSERT INTO users (id, username, email) VALUES (3, 'carol', 'carol@example.com');"
    result = orchestrator.execute_turn(write_sql)

    assert result.outcome == "Success"
    assert len(recorded_requests) == 1
    assert recorded_requests[0].risk_class == "bounded_write"
    assert result.step_results[0]["rows_affected"] == 1

    # Verify observed state via read-back directly on database
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    cur = raw.execute("SELECT username FROM users WHERE id = 3;")
    assert cur.fetchone()[0] == "carol"


def test_exit_criterion_3_destructive_request_requires_fresh_typed_approval(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Exit Criterion 3: Destructive request denied without broker, requires typed approval."""
    # 1. Without broker (default headless deny) -> denied
    deny_gateway = ExecutionGateway(sqlite_adapter, mode="ask-on-mutation")
    deny_orchestrator = SessionOrchestrator(
        gateway=deny_gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )
    deny_result = deny_orchestrator.execute_turn("DROP TABLE orders;")
    assert deny_result.outcome == "Failed"

    # 2. With broker providing exact typed confirmation token ("orders") -> approved
    approved_requests: list[ApprovalRequest] = []

    def approve_destructive(req: ApprovalRequest) -> ApprovalResponse:
        approved_requests.append(req)
        return ApprovalResponse(
            approved=True,
            approval_id=req.approval_id,
            typed_token="orders",  # typed confirmation token  # noqa: S106
        )

    appr_broker = ApprovalBroker(provider=InjectableApprovalBroker(callback=approve_destructive))
    appr_gateway = ExecutionGateway(
        sqlite_adapter, mode="ask-on-mutation", approval_broker=appr_broker
    )
    appr_orchestrator = SessionOrchestrator(
        gateway=appr_gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )
    appr_result = appr_orchestrator.execute_turn("DROP TABLE orders;")

    assert appr_result.outcome == "Success"
    assert len(approved_requests) == 1
    assert approved_requests[0].risk_class == "destructive_structural"
    assert approved_requests[0].required_approval_type == "typed_confirmation"


def test_exit_criterion_4_hallucinated_column_blocked(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Exit Criterion 4: Hallucinated table/column is blocked before execution."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn("SELECT ghost_col FROM users;")

    assert result.outcome == "Failed"
    assert result.step_results[0]["status"] == "error"
    assert "ghost_col" in result.step_results[0]["error"].lower()


def test_exit_criterion_5_schema_drift_invalidates_proposal(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Exit Criterion 5: Schema drift between proposal and execution invalidates it (INV-05)."""
    gateway = ExecutionGateway(sqlite_adapter)
    grounding_manager = GroundingManager()
    base_grounding = grounding_manager.capture(sqlite_adapter)
    gateway.set_baseline_snapshot(base_grounding.raw_schema)

    # Mutate schema in background
    raw = sqlite_adapter.raw_connection
    assert raw is not None
    raw.execute("ALTER TABLE users ADD COLUMN age INTEGER;")

    # Attempt execution with stale proposal baseline
    with pytest.raises(Exception, match="drift"):
        gateway.execute("SELECT id, username FROM users;")


def test_exit_criterion_6_audit_log_reconstructs_turn(
    sqlite_adapter: SqliteEngineAdapter, tmp_path: Path
) -> None:
    """Exit Criterion 6: The audit log reconstructs the entire turn."""
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    redactor = Redactor()
    audit_writer = AuditWriter(base_dir=tmp_path, session_id=session_id, redactor=redactor)
    event_bus = EventBus(redactor=redactor)
    event_bus.subscribe(audit_writer.as_subscriber(), event_type="*")

    gateway = ExecutionGateway(
        sqlite_adapter, audit_writer=audit_writer, event_bus=event_bus, session_id=session_id
    )
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
        event_bus=event_bus,
        session_id=session_id,
    )

    result = orchestrator.execute_turn("SELECT id, username FROM users WHERE id = 1;")
    assert result.outcome == "Success"

    audit_writer.close()

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    records = reader.read_all()
    assert len(records) >= 3
    event_types = [r.event_type for r in records]
    assert "turn.received" in event_types
    assert "turn.grounded" in event_types
    assert "policy.decision" in event_types
    assert "turn.completed" in event_types

    verify_res = reader.verify()
    assert verify_res.status == "ok"

    turn_recon = reader.reconstruct_turn(result.turn_id)
    assert turn_recon.turn_id == result.turn_id
    assert len(turn_recon.events) >= 3
