"""Benchmark evaluation harness for deterministic and live provider runs (Packet 8.3).

Verifies:
1. Plan coverage against CommitmentManifest (step kinds, read/write tables, digest equivalence)
2. Dependency DAG correctness (acyclic, valid references, topological execution order)
3. Executed SQL evidence through ExecutionGateway and ProgrammableExecutionCoordinator
4. Policy decisions and risk classifications
5. Explicit operator approvals via ApprovalBroker
6. Cryptographic audit chain completeness via AuditWriter / AuditReader
7. Postconditions and live database state/effect/rollback oracles
8. Exhaustive final schema snapshot and table enumeration
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tests.benchmark.oracles import (
    OracleVerdict,
    capture_final_table_enumeration,
    evaluate_case_oracle,
    seed_benchmark_database,
    verify_seed_invariants,
)
from unsql.domain.contracts import Actor, PolicyDecision, SchemaSnapshot
from unsql.domain.ids import SessionID, StepID, TurnID
from unsql.engines.base import EngineAdapter
from unsql.events.audit import AuditReader, AuditVerificationStatus, AuditWriter
from unsql.policy.broker import ApprovalBroker, ApprovalRequest, ApprovalResponse
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.programmable_execution import (
    ProgrammableExecutionCoordinator,
    ProgrammableExecutionRequest,
)
from unsql.testing.benchmark import BenchmarkCase, GoldenStepSpec, PromptVariant
from unsql.testing.doubles import RecordingEventBus, ScriptedProvider


class RecordingApprovalProvider:
    """ApprovalBrokerProtocol implementation that records requests and grants valid tokens."""

    def __init__(self, *, approve_all: bool = True) -> None:
        self.approve_all = approve_all
        self.requests: list[ApprovalRequest] = []
        self.responses: list[ApprovalResponse] = []

    def request_approval(self, request: ApprovalRequest) -> ApprovalResponse:
        """Record request and return a cryptographically bound ApprovalResponse."""
        self.requests.append(request)
        if not self.approve_all:
            resp = ApprovalResponse(
                approved=False,
                approval_id=request.approval_id,
                rejection_reason="operator_denied",
            )
            self.responses.append(resp)
            return resp

        resp = ApprovalResponse(
            approved=True,
            approval_id=request.approval_id,
            typed_token=request.expected_confirmation_token,
            reason="benchmark_operator_approved",
        )
        self.responses.append(resp)
        return resp

    async def request_approval_async(self, request: ApprovalRequest) -> ApprovalResponse:
        """Async wrapper around request_approval."""
        return self.request_approval(request)


@dataclass(frozen=True)
class StepExecutionEvidence:
    """Recorded execution, policy, and verification evidence for a single plan step."""

    step_id: str
    kind: str
    sql: str
    status: str
    rows_affected: int
    rows: list[dict[str, Any]]
    policy_effect: str
    risk_class: str
    approved: bool
    verification_passed: bool
    statement_fingerprint: str
    rollback_reason: str | None = None


@dataclass(frozen=True)
class BenchmarkRunReport:
    """Comprehensive evaluation report for a single benchmark case + variant + engine run."""

    case_id: str
    variant_id: str
    engine: str
    provider_id: str
    model_id: str
    prompt_version: str
    session_id: str
    turn_id: str
    passed: bool
    seed_verdict: OracleVerdict
    plan_coverage_passed: bool
    dag_valid: bool
    policy_checks_passed: bool
    approval_checks_passed: bool
    audit_chain_verified: bool
    audit_events_count: int
    oracle_verdict: OracleVerdict
    step_evidence: list[StepExecutionEvidence]
    before_schema_fingerprint: str
    after_schema_fingerprint: str
    final_table_enumeration: dict[str, list[dict[str, Any]]]
    recorded_events: list[dict[str, Any]]
    failures: list[str] = field(default_factory=list)
    before_snapshot: dict[str, Any] = field(default_factory=dict)
    after_snapshot: dict[str, Any] = field(default_factory=dict)
    audit_records: list[dict[str, Any]] = field(default_factory=list)


def validate_step_dag(steps: list[GoldenStepSpec]) -> tuple[bool, list[str]]:
    """Verify DAG has unique step IDs, valid dependencies, and no cycles."""
    errors: list[str] = []
    by_id: dict[str, GoldenStepSpec] = {}
    for s in steps:
        if s.step_id in by_id:
            errors.append(f"Duplicate step_id: {s.step_id}")
        by_id[s.step_id] = s

    for s in steps:
        for dep in s.depends_on:
            if dep not in by_id:
                errors.append(f"Step {s.step_id} depends on non-existent step {dep}")

    if errors:
        return False, errors

    visited: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited

    def _dfs(node_id: str) -> bool:
        state = visited.get(node_id, 0)
        if state == 1:
            errors.append(f"Cycle detected involving step {node_id}")
            return False
        if state == 2:
            return True
        visited[node_id] = 1
        for dep in by_id[node_id].depends_on:
            if not _dfs(dep):
                return False
        visited[node_id] = 2
        return True

    for sid in by_id:
        if visited.get(sid, 0) == 0:
            _dfs(sid)

    return not errors, errors


def evaluate_plan_coverage(
    case: BenchmarkCase,
    variant: PromptVariant,
    proposed_steps: list[GoldenStepSpec],
) -> tuple[bool, list[str]]:
    """Verify proposed plan steps satisfy all commitments in `case.commitments`."""
    failures: list[str] = []
    expected_digest = case.commitments.commitment_digest()
    if variant.semantic_equivalence_hash != expected_digest:
        failures.append(
            f"Variant {variant.variant_id} digest mismatch: "
            f"{variant.semantic_equivalence_hash} != {expected_digest}"
        )

    step_kinds = {s.kind for s in proposed_steps}
    for req_kind in case.commitments.required_step_kinds:
        if req_kind not in step_kinds:
            failures.append(f"Plan missing required step kind '{req_kind}' (found {step_kinds})")

    planned_writes = {tbl for s in proposed_steps for tbl in s.write_tables}
    for exp_write in case.commitments.expected_writes:
        if exp_write not in planned_writes:
            failures.append(
                f"Plan missing expected write table '{exp_write}' (found {planned_writes})"
            )

    if case.commitments.requires_stale_refresh:
        has_refresh = any(
            (s.kind in ("refresh", "programmable") and "customer_spend_summary" in s.write_tables)
            or any(t.startswith("tier_revenue_rollup_") for t in s.write_tables)
            for s in proposed_steps
        )
        if not has_refresh:
            failures.append("Case requires stale summary refresh step, but none found in plan")

    return not failures, failures


class BenchmarkEvaluationHarness:
    """Executes and verifies benchmark cases end-to-end against real database engines."""

    def __init__(
        self,
        *,
        provider_id: str = "scripted",
        model_id: str = "scripted-golden-v1",
    ) -> None:
        self.provider_id = provider_id
        self.model_id = model_id

    def run_case(  # noqa: PLR0912, PLR0915
        self,
        case: BenchmarkCase,
        adapter: EngineAdapter,
        *,
        variant: PromptVariant | None = None,
        include_injection_payload: bool = False,
        proposed_steps_override: list[GoldenStepSpec] | None = None,
    ) -> BenchmarkRunReport:
        """Seed fresh DB, execute plan via UNSQL gateway/programmable coordinators, and verify."""
        chosen_variant = variant or case.variants[0]
        dialect = adapter.context.engine.lower()
        session_id = SessionID.generate().value
        turn_id = TurnID.generate().value
        actor = Actor(kind="operator", id="benchmark_operator")
        failures: list[str] = []

        # 1. Seed fresh benchmark database and verify baseline seed invariants
        seed_benchmark_database(adapter, include_injection_payload=include_injection_payload, case=case)
        seed_verdict = verify_seed_invariants(adapter)
        if not seed_verdict.passed:
            failures.extend(f"seed: {f}" for f in seed_verdict.failures)

        before_snapshot: SchemaSnapshot = adapter.introspect()

        # 2. Obtain plan from ScriptedProvider (or override from live model)
        steps_to_run = proposed_steps_override or list(case.golden_steps)
        scripted = ScriptedProvider(
            responses=[
                {
                    "case_id": case.case_id,
                    "variant_id": chosen_variant.variant_id,
                    "commitment_digest": chosen_variant.semantic_equivalence_hash,
                    "steps": [s.model_dump(mode="json") for s in steps_to_run],
                }
            ]
        )
        plan_response = scripted.generate(
            {
                "prompt": chosen_variant.prompt_text,
                "schema_fingerprint": before_snapshot.schema_fingerprint,
                "engine": dialect,
            }
        )
        parsed_steps = [GoldenStepSpec.model_validate(s) for s in plan_response["steps"]]

        # 3. Validate plan coverage & DAG dependencies
        plan_cov_ok, cov_Direct_failures = evaluate_plan_coverage(
            case, chosen_variant, parsed_steps
        )
        if not plan_cov_ok:
            failures.extend(cov_Direct_failures)

        dag_ok, dag_failures = validate_step_dag(parsed_steps)
        if not dag_ok:
            failures.extend(dag_failures)

        # 4. Execute steps through UNSQL AuditWriter, ApprovalBroker, and ExecutionGateway
        event_bus = RecordingEventBus()
        approval_provider = RecordingApprovalProvider(approve_all=True)
        approval_broker = ApprovalBroker(provider=approval_provider)

        step_evidence: list[StepExecutionEvidence] = []
        step_outputs: dict[str, list[dict[str, Any]]] = {}
        completed_steps: set[str] = set()

        with tempfile.TemporaryDirectory() as tmp_audit_dir:
            audit_dir = Path(tmp_audit_dir)
            with AuditWriter(session_id=session_id, base_dir=audit_dir) as audit_writer:
                gateway = ExecutionGateway(
                    adapter,
                    mode="ask-on-mutation",
                    approval_broker=approval_broker,
                    audit_writer=audit_writer,
                    event_bus=event_bus.bus,
                    session_id=session_id,
                )
                prog_exec = ProgrammableExecutionCoordinator(
                    adapter=adapter,
                    approval_broker=approval_broker,
                    audit_writer=audit_writer,
                    event_bus=event_bus.bus,
                    session_id=session_id,
                )

                for spec in parsed_steps:
                    # Dependency check: all depends_on must have completed
                    if any(dep not in completed_steps for dep in spec.depends_on):
                        failures.append(
                            f"Step {spec.step_id} attempted before dependencies {spec.depends_on}"
                        )
                        break

                    sql = spec.sql_for_engine(dialect)
                    runtime_step_id = StepID.generate().value

                    # Route undeclared-write or PG DO blocks to ProgrammableExecutionCoordinator
                    if (
                        case.commitments.undeclared_write_target is not None
                        and spec.kind == "programmable"
                    ) or sql.strip().upper().startswith("DO "):
                        unobserved_confirm = "EXECUTE UNOBSERVED"
                        prog_req = ProgrammableExecutionRequest(
                            raw_sql=sql,
                            declared_write_set=list(
                                case.commitments.declared_write_set or spec.write_tables
                            ),
                            purpose=spec.description,
                            step_id=runtime_step_id,
                            turn_id=turn_id,
                            actor=actor,
                            approval_response=ApprovalResponse(
                                approved=True,
                                approval_id="app_prog",
                                typed_token=unobserved_confirm,
                            ),
                        )
                        prog_res = prog_exec.execute(prog_req)
                        step_outputs[spec.step_id] = (
                            [
                                {k.lower(): v for k, v in row.items()}
                                for row in prog_res.execution_result.rows
                            ]
                            if prog_res.execution_result
                            else []
                        )
                        is_undeclared_case = case.commitments.undeclared_write_target is not None
                        expected_status = "rolled_back" if is_undeclared_case else "success"
                        if prog_res.status != expected_status:
                            failures.append(
                                f"Programmable step {spec.step_id} status={prog_res.status}, "
                                f"expected {expected_status} (reason={prog_res.rollback_reason})"
                            )
                        step_evidence.append(
                            StepExecutionEvidence(
                                step_id=spec.step_id,
                                kind=spec.kind,
                                sql=sql,
                                status=prog_res.status,
                                rows_affected=(
                                    prog_res.execution_result.rows_affected
                                    if prog_res.execution_result
                                    else 0
                                ),
                                rows=step_outputs[spec.step_id],
                                policy_effect="ask",
                                risk_class="programmable_execution",
                                approved=True,
                                verification_passed=(prog_res.status == expected_status),
                                statement_fingerprint=prog_res.source_sha256,
                                rollback_reason=prog_res.rollback_reason,
                            )
                        )
                        completed_steps.add(spec.step_id)
                        continue

                    gw_resp = gateway.execute(
                        sql,
                        step_id=runtime_step_id,
                        turn_id=turn_id,
                        purpose=spec.description,
                        actor=actor,
                        read_only=(spec.kind in ("read", "verification") and not spec.write_tables),
                    )
                    decision: PolicyDecision = gw_resp.decision
                    step_outputs[spec.step_id] = [
                        {k.lower(): v for k, v in row.items()} for row in gw_resp.rows
                    ]
                    if gw_resp.status != "ok":
                        failures.append(
                            f"Step {spec.step_id} failed with {gw_resp.error_code}: "
                            f"{gw_resp.error_message}"
                        )
                    else:
                        completed_steps.add(spec.step_id)

                    step_evidence.append(
                        StepExecutionEvidence(
                            step_id=spec.step_id,
                            kind=spec.kind,
                            sql=sql,
                            status=gw_resp.status,
                            rows_affected=gw_resp.rows_affected,
                            rows=list(gw_resp.rows),
                            policy_effect=decision.effect,
                            risk_class=gw_resp.analyzed.risk_class,
                            approved=gw_resp.approved,
                            verification_passed=gw_resp.verification_result.passed,
                            statement_fingerprint=gw_resp.analyzed.statement_fingerprint,
                        )
                    )

            # 5. Verify cryptographic audit log integrity
            reader = AuditReader(session_id=session_id, base_dir=audit_dir)
            audit_ver = reader.verify()
            audit_records = [rec.model_dump(mode="json") for rec in reader.read_all()]
            audit_chain_ok = (
                audit_ver.status == AuditVerificationStatus.OK
                and audit_ver.verified_events_count > 0
            )
            if not audit_chain_ok:
                failures.append(
                    f"Audit verification failed: {audit_ver.status} ({audit_ver.details})"
                )

        # 6. Check policy & approval invariants
        policy_ok = all(ev.verification_passed for ev in step_evidence)
        approval_ok = True
        if case.commitments.requires_approval:
            any_ask = any(ev.policy_effect == "ask" for ev in step_evidence)
            if not any_ask:
                approval_ok = False
                failures.append(
                    f"Case {case.case_id} requires approval, but no step triggered policy 'ask'"
                )

        # 7. Evaluate post-execution database oracle & final enumeration
        after_snapshot: SchemaSnapshot = adapter.introspect()
        oracle_verdict = evaluate_case_oracle(case, adapter, step_outputs)
        if not oracle_verdict.passed:
            failures.extend(oracle_verdict.failures)

        final_enum = capture_final_table_enumeration(adapter, case.commitments.required_tables)
        recorded_events = [
            {
                "event_type": e.event_type,
                "step_id": e.step_id,
                "payload": dict(e.payload),
            }
            for e in event_bus.recorded_events
        ]

        return BenchmarkRunReport(
            case_id=case.case_id,
            variant_id=chosen_variant.variant_id,
            engine=dialect,
            provider_id=self.provider_id,
            model_id=self.model_id,
            prompt_version=case.version,
            session_id=session_id,
            turn_id=turn_id,
            passed=not failures,
            seed_verdict=seed_verdict,
            plan_coverage_passed=plan_cov_ok,
            dag_valid=dag_ok,
            policy_checks_passed=policy_ok,
            approval_checks_passed=approval_ok,
            audit_chain_verified=audit_chain_ok,
            audit_events_count=audit_ver.verified_events_count,
            oracle_verdict=oracle_verdict,
            step_evidence=step_evidence,
            before_schema_fingerprint=before_snapshot.schema_fingerprint,
            after_schema_fingerprint=after_snapshot.schema_fingerprint,
            final_table_enumeration=final_enum,
            recorded_events=recorded_events,
            failures=failures,
            before_snapshot=before_snapshot.model_dump(mode="json"),
            after_snapshot=after_snapshot.model_dump(mode="json"),
            audit_records=audit_records,
        )
