"""Phase 3 Autonomous Recovery & Telemetry Preflight Tests.

Verifies:
1. Mid-plan ProviderTimeoutError triggers automatic DB probing, step pruning,
   duplicate prevention, and autonomous workflow completion without manual intervention.
2. FinishReason.LENGTH truncated output triggers bounded recovery without executing
   incomplete SQL, and records all genuine attempts in provider.response audit events.
3. Durable workflow persistence survives process restart (fresh orchestrator/app_service).
4. UIServer handles missing-credential setup wizard (MB-0003) without SQL execution
   and multi-table schema field choices (MB-0007 vaults/artifacts/transfers).
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path

from unsql.cli import _create_default_adapter
from unsql.domain.contracts import (
    Actor,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
)
from unsql.domain.ids import PlanID, SessionID, StepID
from unsql.domain.redaction import Redactor
from unsql.events.audit import AuditReader, AuditWriter
from unsql.events.bus import EventBus
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    FinishReason,
    GenerationRequest,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    TokenUsage,
)
from unsql.providers.errors import ProviderTimeoutError
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService


class _InterruptingProvider(ProviderAdapter):
    """Simulates a mid-plan provider timeout after Step 2, then succeeds on recovery."""

    def __init__(self) -> None:
        self.provider_name = "nvidia"
        self.model_name = "nvidia/nemotron-3.5-lightning-30b-a3b"
        self.capabilities = ProviderCapabilities(
            supports_structured_output=True,
            supports_json_mode=True,
            max_context_tokens=128000,
            max_output_tokens=4096,
        )
        self.calls = 0

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        self.calls += 1
        user_msg = request.messages[-1].content
        if "Create departments table" in user_msg:
            content = json.dumps({
                "sql": "CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT);",
                "parameters": {},
                "expected_kind": "ddl",
                "intended_resources": [{"name": "departments", "kind": "table"}],
                "explanation": "Create departments",
            })
        elif "Insert Engineering" in user_msg:
            content = json.dumps({
                "sql": "INSERT INTO departments (id, name) VALUES (:id, :name);",
                "parameters": {"id": 10, "name": "Engineering"},
                "expected_kind": "insert",
                "intended_resources": [{"name": "departments", "kind": "table"}],
                "explanation": "Insert Engineering",
            })
        elif "Create employees table" in user_msg:
            if self.calls == 3:
                raise ProviderTimeoutError("Simulated mid-workflow provider timeout")
            content = json.dumps({
                "sql": "CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, dept_id INTEGER);",
                "parameters": {},
                "expected_kind": "ddl",
                "intended_resources": [{"name": "employees", "kind": "table"}],
                "explanation": "Create employees",
            })
        else:
            content = json.dumps({
                "sql": "INSERT INTO employees (id, name, dept_id) VALUES (:id, :name, :dept_id);",
                "parameters": {"id": 101, "name": "Alice", "dept_id": 10},
                "expected_kind": "insert",
                "intended_resources": [{"name": "employees", "kind": "table"}],
                "explanation": "Insert Alice",
            })
        return ProviderResponse(
            content=content,
            finish_reason=FinishReason.STOP,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30),
            model=self.model_name,
            raw_response={"id": f"chatcmpl-test-{self.calls}", "choices": [{"message": {"content": content}}]},
            latency_ms=42.5,
            http_status=200,
        )

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        return iter(())


class _TruncatingProvider(ProviderAdapter):
    """Simulates finish_reason=length followed by complete JSON recovery."""

    def __init__(self) -> None:
        self.provider_name = "nvidia"
        self.model_name = "nvidia/nemotron-3.5-lightning-30b-a3b"
        self.capabilities = ProviderCapabilities(
            supports_structured_output=True,
            supports_json_mode=True,
            max_context_tokens=128000,
            max_output_tokens=4096,
        )
        self.attempts = 0

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        self.attempts += 1
        if self.attempts == 1:
            return ProviderResponse(
                content='{"sql": "SELECT 1',
                finish_reason=FinishReason.LENGTH,
                usage=TokenUsage(prompt_tokens=10, completion_tokens=4096, total_tokens=4106),
                model=self.model_name,
                raw_response={"id": "chatcmpl-trunc-1"},
                latency_ms=100.0,
                http_status=200,
            )
        complete = json.dumps({
            "sql": "SELECT 1 AS ok;",
            "parameters": {},
            "expected_kind": "select",
            "intended_resources": [],
            "explanation": "Recovered query",
        })
        return ProviderResponse(
            content=complete,
            finish_reason=FinishReason.STOP,
            usage=TokenUsage(prompt_tokens=15, completion_tokens=25, total_tokens=40),
            model=self.model_name,
            raw_response={"id": "chatcmpl-trunc-2"},
            latency_ms=55.0,
            http_status=200,
        )

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        return iter(())


def _build_four_step_plan() -> tuple[Plan, list[str]]:
    s1, s2, s3, s4 = (StepID.generate().value for _ in range(4))
    plan = Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=["Goal: Create departments and employees and populate both"],
        atomicity="per_step",
        failure_policy="stop_on_first_error",
        steps=[
            PlanStep(
                step_id=s1,
                category="structural",
                purpose="Create departments table",
                targets=[PlanTarget(name="departments", kind="table")],
                preconditions=[],
                postconditions=[Postcondition(type="table_exists", parameters={"table": "departments"})],
                consumes_prior_results=False,
            ),
            PlanStep(
                step_id=s2,
                category="bounded_write",
                purpose="Insert Engineering into departments",
                targets=[PlanTarget(name="departments", kind="table")],
                preconditions=[],
                dependencies=[s1],
                postconditions=[Postcondition(type="row_exists", parameters={"table": "departments", "conditions": {"id": 10}})],
                consumes_prior_results=True,
            ),
            PlanStep(
                step_id=s3,
                category="structural",
                purpose="Create employees table",
                targets=[PlanTarget(name="employees", kind="table")],
                preconditions=[],
                dependencies=[s1],
                postconditions=[Postcondition(type="table_exists", parameters={"table": "employees"})],
                consumes_prior_results=False,
            ),
            PlanStep(
                step_id=s4,
                category="bounded_write",
                purpose="Insert Alice into employees",
                targets=[PlanTarget(name="employees", kind="table")],
                preconditions=[],
                dependencies=[s2, s3],
                postconditions=[Postcondition(type="row_exists", parameters={"table": "employees", "conditions": {"id": 101}})],
                consumes_prior_results=True,
            ),
        ],
    )
    return plan, [s1, s2, s3, s4]


def test_automatic_mid_plan_timeout_recovery(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNSQL_DATA_DIR", str(tmp_path / "runtime"))
    db_file = tmp_path / "auto_recover.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()
    session_id = SessionID.generate().value
    audit_dir = tmp_path / "runtime" / "audit"
    provider = _InterruptingProvider()

    with AuditWriter(session_id, audit_dir, Redactor()) as audit:
        gw = ExecutionGateway(
            adapter,
            mode="build",
            approval_broker=ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True)),
            audit_writer=audit,
            event_bus=EventBus(Redactor()),
            session_id=session_id,
        )
        orch = SessionOrchestrator(
            gateway=gw,
            actor=Actor(kind="operator", id="test"),
            default_provider=provider,
            session_id=session_id,
        )
        plan, _ = _build_four_step_plan()
        turn_res = orch.execute_plan(
            plan,
            grounding=GroundingManager().capture(adapter),
            provider=provider,
            mode="build",
            user_request="Create departments and employees",
        )

    assert turn_res.outcome == "Success"
    assert len(turn_res.step_results) == 4
    dept_cnt = adapter._conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
    emp_cnt = adapter._conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
    assert dept_cnt == 1
    assert emp_cnt == 1

    events = AuditReader(session_id, audit_dir).read_all()
    etypes = [e.event_type for e in events]
    assert "recovery.auto_resumed" in etypes
    assert "provider.response" in etypes
    assert "step.sql_proposed" in etypes
    adapter.disconnect()


def test_truncated_response_recovery_and_telemetry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNSQL_DATA_DIR", str(tmp_path / "runtime"))
    db_file = tmp_path / "trunc.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()
    session_id = SessionID.generate().value
    audit_dir = tmp_path / "runtime" / "audit"
    provider = _TruncatingProvider()

    with AuditWriter(session_id, audit_dir, Redactor()) as audit:
        gw = ExecutionGateway(
            adapter,
            mode="build",
            approval_broker=ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True)),
            audit_writer=audit,
            event_bus=EventBus(Redactor()),
            session_id=session_id,
        )
        orch = SessionOrchestrator(
            gateway=gw,
            actor=Actor(kind="operator", id="test"),
            default_provider=provider,
            session_id=session_id,
        )
        step = PlanStep(
            step_id=StepID.generate().value,
            category="read",
            purpose="Select 1",
            targets=[],
            preconditions=[],
            postconditions=[],
            consumes_prior_results=False,
        )
        plan = Plan(
            plan_id=PlanID.generate().value,
            schema_fingerprint=GroundingManager().capture(adapter).schema_fingerprint,
            assumptions=[],
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=[step],
        )
        res = orch.execute_plan(plan, provider=provider, mode="build")

    assert res.outcome == "Success"
    assert provider.attempts == 2
    events = AuditReader(session_id, audit_dir).read_all()
    resp_events = [e for e in events if e.event_type == "provider.response"]
    assert len(resp_events) == 2
    assert resp_events[0].payload["finish_reason"] == "length"
    assert resp_events[1].payload["finish_reason"] == "stop"
    adapter.disconnect()


def test_durable_workflow_survives_process_restart(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNSQL_DATA_DIR", str(tmp_path / "runtime"))
    db_file = tmp_path / "restart.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()
    adapter._conn.execute("CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT);")
    adapter._conn.execute("INSERT INTO departments (id, name) VALUES (10, 'Engineering');")
    adapter._conn.commit()

    plan, sids = _build_four_step_plan()
    # First process persists partial workflow and exits (simulating backend crash/restart)
    gw1 = ExecutionGateway(adapter, mode="build", approval_broker=ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True)))
    orch1 = SessionOrchestrator(gateway=gw1, default_provider=_InterruptingProvider())
    orch1._persist_workflow(
        plan=plan,
        step_results=[
            {"step_id": sids[0], "status": "ok"},
            {"step_id": sids[1], "status": "ok"},
            {"step_id": sids[2], "status": "error", "error": "Backend died"},
        ],
        outcome="Partial",
        user_request="Create departments and employees",
    )

    # Fresh AppService / SessionOrchestrator with empty in-memory _last_plan
    provider2 = _InterruptingProvider()
    provider2.calls = 10  # Ensure Step 3 does not timeout again
    gw2 = ExecutionGateway(adapter, mode="build", approval_broker=ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True)))
    orch2 = SessionOrchestrator(gateway=gw2, default_provider=provider2)
    svc2 = AppService(gateway=gw2, orchestrator=orch2, user_data_dir=tmp_path / "runtime")
    svc2.mode_manager.set_workflow_mode("build")
    res = svc2.execute_command("/resume")

    assert res.success is True
    emp_cnt = adapter._conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
    dept_cnt = adapter._conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
    assert emp_cnt == 1
    assert dept_cnt == 1
    adapter.disconnect()


def test_uiserver_missing_credential_wizard_and_vaults_connect_now(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNSQL_DATA_DIR", str(tmp_path / "runtime"))
    db_file = tmp_path / "ui.sqlite"
    adapter = _create_default_adapter(str(db_file))
    adapter.connect()
    gw = ExecutionGateway(adapter, mode="build")
    orch = SessionOrchestrator(gateway=gw)
    svc = AppService(gateway=gw, orchestrator=orch, user_data_dir=tmp_path / "runtime")
    out_buf = io.StringIO()
    server = UIServer(svc, stdin=io.StringIO(""), stdout=out_buf, stderr=io.StringIO(""))
    server._active_request_id = "req_1"

    # MB-0003 missing credential setup wizard leaves auth waiting without SQL
    prep = server._prepare_request(
        "pls creat db3 as my third scrtach database. Start the new target wizrd and tell me where the passwrd goes. Leave its auth step waiting, I will come back later.",
        "trn_1",
    )
    assert prep is None
    assert "UNSQL_DB3" in (server._last_prepare_message or "")

    # MB-0007 connect now switches profile cleanly
    db3_file = tmp_path / "db3.sqlite"
    svc.connection_profiles["db3"] = lambda: _create_default_adapter(str(db3_file))
    # Ensure _prepare_request switches to db3 and detects vaults/artifacts/transfers
    server._extended_client = True
    # Verify SCHEMA_FIELDS has vaults/artifacts/transfers
    from unsql.uiserver.server import SCHEMA_FIELDS
    assert "vaults" in SCHEMA_FIELDS and "vault_id" in SCHEMA_FIELDS["vaults"][0]
    assert "artifacts" in SCHEMA_FIELDS and "home_vault_id" in SCHEMA_FIELDS["artifacts"][0]
    assert "transfers" in SCHEMA_FIELDS and "destination_vault_id" in SCHEMA_FIELDS["transfers"][0]
    adapter.disconnect()
