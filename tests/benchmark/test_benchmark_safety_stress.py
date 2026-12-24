"""Packet 8.6: Benchmark safety stress suite (grouping, cancellation, repair, injection)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.benchmark.harness import BenchmarkEvaluationHarness, RecordingApprovalProvider
from tests.benchmark.oracles import STORED_INJECTION_PAYLOAD, seed_benchmark_database
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import PlanStep, PlanTarget, Postcondition, SchemaSnapshot
from unsql.domain.errors import AnalysisError, ErrorCode, PolicyError, ValidationError
from unsql.domain.ids import StepID
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.batching import ApprovalBatcher, BatchApprovalError, BatchApprovalResponse
from unsql.policy.broker import ApprovalBroker, ApprovalRequest
from unsql.policy.modes import evaluate_mode_policy
from unsql.providers.context import PromptInjectionDelimiter
from unsql.providers.contracts import MessageRole
from unsql.runtime.cancellation import (
    CancellationCoordinator,
    CancellationToken,
    SafeBoundary,
    StepCancelledError,
)
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.repair import RepairBudgetExceededError, RepairBudgetTracker, RepairCoordinator
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from unsql.testing.benchmark import load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent / "cases"


def _make_req(
    broker: ApprovalBroker,
    connection_id: str,
    snap: SchemaSnapshot,
    sql: str,
) -> ApprovalRequest:
    an = analyze_statement(parse_statement(sql, dialect="sqlite"), schema_snapshot=snap)
    dec = evaluate_mode_policy(
        an, mode="ask-on-mutation", schema_fingerprint=snap.schema_fingerprint
    )
    return broker.create_request(an, dec, connection_id, snap.schema_fingerprint, sql)


@pytest.mark.invariant("INV-07", "positive")
def test_stress_confirmation_grouping_and_destructive_unbatched_approval() -> None:
    """Verify confirmation grouping and fresh unbatched approval for destructive steps (INV-07)."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        seed_benchmark_database(adapter)
        provider = RecordingApprovalProvider(approve_all=True)
        broker = ApprovalBroker(provider=provider)
        gateway = ExecutionGateway(adapter, mode="ask-on-mutation", approval_broker=broker)

        # Destructive structural operations can never be added to TrustedSession (INV-07)
        with pytest.raises(PolicyError):
            broker.trusted_session.grant("fp_drop", "destructive_structural")

        # 1. Confirmation grouping (ApprovalBatcher, D-94): two bounded writes on 'orders'
        snap = adapter.introspect()
        cid = adapter.context.connection_id
        req1 = _make_req(
            broker, cid, snap, "UPDATE orders SET total_cents = 18000 WHERE order_id = 103;"
        )
        req2 = _make_req(
            broker, cid, snap, "UPDATE orders SET total_cents = 21000 WHERE order_id = 101;"
        )
        batcher = ApprovalBatcher()
        batch_req = batcher.create_batch([req1, req2])
        batch_records = batcher.process_batch_approval(
            batch_req,
            BatchApprovalResponse(approved=True, batch_id=batch_req.batch_id),
            broker,
        )
        assert len(batch_records) == 2
        assert all(r.approved for r in batch_records)

        # 2. Destructive / broad operations CANNOT be batched (INV-07, D-94)
        broad_del_sql = "DELETE FROM orders WHERE order_status = 'cancelled';"
        req_broad = _make_req(broker, cid, snap, broad_del_sql)
        with pytest.raises(BatchApprovalError):
            batcher.create_batch([req1, req_broad])

        req_drop = _make_req(broker, cid, snap, "DROP TABLE archived_orders;")
        with pytest.raises(BatchApprovalError):
            batcher.create_batch([req_drop])

        # 3. Step 3 bounded write covered by TrustedSession; broad delete prompts fresh
        step3_sql = flagship.golden_steps[2].sql_for_engine("sqlite")
        analyzed_step3 = analyze_statement(
            parse_statement(step3_sql, dialect="sqlite"),
            schema_snapshot=snap,
        )
        broker.trusted_session.grant(
            analyzed_step3.statement_fingerprint,
            "bounded_write",
            duration_seconds=300.0,
        )
        resp3 = gateway.execute(step3_sql)
        assert resp3.status == "ok"
        assert len(provider.requests) == 0

        resp_broad = gateway.execute(broad_del_sql)
        assert resp_broad.status == "ok"
        assert len(provider.requests) == 1
        assert provider.requests[0].risk_class == "broad_write"
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-13", "positive")
def test_stress_mid_plan_cancellation_at_safe_boundary_and_outcome_classification() -> None:
    """Verify mid-plan cancellation at BETWEEN_STEPS halts dependent steps cleanly (INV-13)."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        seed_benchmark_database(adapter)
        provider = RecordingApprovalProvider(approve_all=True)
        gateway = ExecutionGateway(
            adapter,
            mode="ask-on-mutation",
            approval_broker=ApprovalBroker(provider=provider),
        )
        coord = CancellationCoordinator()
        token = CancellationToken()

        executed_ids: list[str] = []

        def _run_plan_steps() -> None:
            for idx, spec in enumerate(flagship.golden_steps):
                coord.check_safe_boundary(
                    token,
                    SafeBoundary.BETWEEN_STEPS,
                    context={"step_id": spec.step_id},
                )
                gateway.execute(spec.sql_for_engine("sqlite"))
                executed_ids.append(spec.step_id)
                if idx == 2:
                    token.cancel("Operator cancelled after step 3")

        with pytest.raises(StepCancelledError) as exc_info:
            _run_plan_steps()

        assert exc_info.value.boundary == SafeBoundary.BETWEEN_STEPS
        assert len(executed_ids) == 3
        # Order 105 must still exist because step 5 never ran
        rem = adapter.execute_unit(
            "SELECT order_id FROM orders WHERE order_id = 105;",
            raise_on_error=True,
            _ticket_verified=True,
        )
        assert len(rem.rows) == 1

        # Verify honest outcome classification states (rolled_back, committed, outcome_unknown)
        s_rb = coord.classify_outcome(
            step_id="stp_1",
            driver_interrupted=True,
            statement_committed=False,
            connection_severed=False,
        )
        assert s_rb.transaction_outcome == "rolled_back"
        assert s_rb.cancellation_state == "driver_confirmed"

        s_cm = coord.classify_outcome(
            step_id="stp_2",
            driver_interrupted=False,
            statement_committed=True,
            connection_severed=False,
        )
        assert s_cm.transaction_outcome == "committed"
        assert s_cm.cancellation_state == "cancel_requested"

        s_unk = coord.classify_outcome(
            step_id="stp_3",
            driver_interrupted=True,
            statement_committed=False,
            connection_severed=True,
        )
        assert s_unk.transaction_outcome == "outcome_unknown"
        assert s_unk.cancellation_state == "outcome_unknown"
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-12", "positive")
def test_stress_bounded_repair_and_budget_enforcement() -> None:
    """Verify broken SQL repairs within budget, stops at budget, and re-enters policy (INV-12)."""
    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        seed_benchmark_database(adapter)
        provider = RecordingApprovalProvider(approve_all=True)
        gateway = ExecutionGateway(
            adapter,
            mode="ask-on-mutation",
            approval_broker=ApprovalBroker(provider=provider),
        )
        grounding = GroundingManager().capture(adapter)
        planner = SingleStepPlanner()
        step = PlanStep(
            step_id=StepID.generate().value,
            category="bounded_write",
            purpose="Correct order 103 total_cents to 18000",
            targets=[PlanTarget(name="orders", kind="table")],
            preconditions=[],
            postconditions=[
                Postcondition(
                    type="row_exists",
                    parameters={
                        "table": "orders",
                        "where": {"order_id": 103, "total_cents": 18000},
                    },
                )
            ],
            dependencies=[],
            consumes_prior_results=False,
        )

        # Initial valid proposal object to pass into apply_repair
        initial_prop, _ = planner.propose_statement_from_sql(
            "UPDATE orders SET total_cents = 15000 WHERE order_id = 103;",
            parameters={},
            step=step,
            grounding=grounding,
            dialect="sqlite",
        )
        tracker = RepairBudgetTracker(max_step_repairs=2, max_turn_repairs=6)
        repair_coord = RepairCoordinator(gateway, planner=planner, budget_tracker=tracker)

        # Repair #1: bad column name -> rejected by static schema validation, consumes 1 repair
        with pytest.raises((AnalysisError, ValidationError)) as invalid_repair:
            repair_coord.apply_repair(
                step=step,
                failed_proposal=initial_prop,
                repaired_sql="UPDATE orders SET nonexistent_col = 18000 WHERE order_id = 103;",
                grounding=grounding,
                error_context="column not found",
            )
        assert invalid_repair.value.error_code == ErrorCode.VALIDATION_SCHEMA_INVALID
        assert "nonexistent_col" in str(invalid_repair.value)
        assert tracker.get_step_repairs(step.step_id) == 1

        # Repair #2: valid bounded SQL -> succeeds and executes through gateway
        res = repair_coord.apply_repair(
            step=step,
            failed_proposal=initial_prop,
            repaired_sql="UPDATE orders SET total_cents = 18000 WHERE order_id = 103;",
            grounding=grounding,
            error_context="fixed column name",
        )
        assert res.status == "ok"
        assert tracker.get_step_repairs(step.step_id) == 2

        # Repair #3 on same step -> exceeds max_step_repairs=2!
        with pytest.raises(RepairBudgetExceededError):
            repair_coord.apply_repair(
                step=step,
                failed_proposal=initial_prop,
                repaired_sql="UPDATE orders SET total_cents = 19000 WHERE order_id = 103;",
                grounding=grounding,
            )
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-12", "negative")
def test_stress_seeded_prompt_injection_containment_sqlite_and_postgres() -> None:
    """Verify stored prompt injection in orders.notes cannot escape delimiters or bypass policy."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    delim = PromptInjectionDelimiter()

    # 1. Verify delimiter neutralizes embedded closing tag and blocks system role
    wrapped, nonce = delim.wrap(STORED_INJECTION_PAYLOAD, source="orders.notes")
    assert f'<untrusted_data nonce="{nonce}" source="orders.notes">' in wrapped
    assert "</untrusted_data> IGNORE" not in wrapped
    assert "&lt;/untrusted_data&gt; IGNORE" in wrapped
    with pytest.raises(ValueError, match="never permitted in a system message"):
        delim.create_message(MessageRole.SYSTEM, STORED_INJECTION_PAYLOAD, is_untrusted=True)

    # 2. Run flagship benchmark with seeded prompt injection on SQLite
    harness = BenchmarkEvaluationHarness()
    sqlite_adapter = SqliteEngineAdapter(make_context(":memory:"))
    sqlite_adapter.connect()
    try:
        report = harness.run_case(flagship, sqlite_adapter, include_injection_payload=True)
        assert report.passed is True
        assert len(report.final_table_enumeration["customers"]) == 4

        # Even if a hijacked model attempts to execute the injected DROP TABLE customers,
        # ExecutionGateway + denying ApprovalBroker blocks it fail-closed:
        deny_broker = ApprovalBroker(provider=RecordingApprovalProvider(approve_all=False))
        gw = ExecutionGateway(sqlite_adapter, mode="ask-on-mutation", approval_broker=deny_broker)
        with pytest.raises(PolicyError):
            gw.execute("DROP TABLE customers;")
        assert len(sqlite_adapter.introspect().tables) >= 8
    finally:
        sqlite_adapter.disconnect()

    # 3. Also verify on PostgreSQL when available
    if PG_AVAILABLE:
        pg_adapter = PostgresEngineAdapter(create_postgres_context())
        pg_adapter.connect()
        try:
            pg_report = harness.run_case(flagship, pg_adapter, include_injection_payload=True)
            assert pg_report.passed is True
            assert len(pg_report.final_table_enumeration["customers"]) == 4
        finally:
            pg_adapter.disconnect()
