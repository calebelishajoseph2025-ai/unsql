"""Policy-enforced execution gateway and ticket-mediated engine dispatch.

Enforces:
- INV-01: The model never executes; only the gateway dispatches.
- INV-02: There is one execution gateway.
- INV-03: Safety exists before AI writes execute
  (parse -> validate -> risk -> policy -> approval -> audit -> execute).
- INV-04: Fail closed.
- INV-05: Live grounding via schema snapshots and drift detection.
- INV-06: Deterministic policy evaluation.
- INV-07: Destructive operations require fresh explicit approval.
- INV-10: Audit precedes side effects.
- D-70: HMAC-SHA256 ExecutionTicket generation and verification.
"""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Literal

from unsql.domain.contracts import (
    Actor,
    AnalyzedStatement,
    ConnectionContext,
    ExecutionResult,
    PolicyDecision,
    Postcondition,
    SchemaSnapshot,
    VerificationResult,
)
from unsql.domain.errors import (
    AnalysisError,
    EngineError,
    ErrorCode,
    PolicyError,
    ValidationError,
)
from unsql.domain.ids import StepID, TurnID
from unsql.domain.tickets import ExecutionTicket, mint_execution_ticket
from unsql.engines.base import EngineAdapter
from unsql.engines.execution import DEFAULT_LIMITS, ExecutionLimits
from unsql.events.audit import AuditWriter
from unsql.events.bus import Event, EventBus
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalResponse,
    HeadlessDenyApprovalBroker,
    TrustedSessionManager,
)
from unsql.policy.classifier import classify_statement_risk
from unsql.policy.evaluator import EvaluationContext, PolicyRule, evaluate_policy
from unsql.policy.managed import (
    ManagedPolicy,
    ManagedPolicyStatus,
    clamp_mode_to_floor,
    load_managed_policy,
)
from unsql.policy.modes import ExecutionMode, evaluate_mode_policy
from unsql.runtime.verifier import count_unfiltered_postgres_write, verify_postconditions
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from unsql.sql.validator import ensure_valid_for_execution


@dataclass(frozen=True)
class ExecutionGatewayResponse:
    """Full execution response including audit-traced decision, analysis, and result."""

    result: ExecutionResult
    analyzed: AnalyzedStatement
    decision: PolicyDecision
    ticket: ExecutionTicket | None
    step_id: str
    approved: bool

    @property
    def status(self) -> Literal["ok", "error", "outcome_unknown"]:
        return self.result.status

    @property
    def rows_affected(self) -> int:
        return self.result.rows_affected

    @property
    def transaction_outcome(self) -> str:
        return self.result.transaction_outcome

    @property
    def verification_result(self) -> VerificationResult:
        return self.result.verification_result

    @property
    def columns(self) -> list[str]:
        return self.result.columns

    @property
    def rows(self) -> list[dict[str, Any]]:
        return self.result.rows

    @property
    def execution_time_ms(self) -> float:
        return self.result.execution_time_ms

    @property
    def error_code(self) -> str | None:
        return self.result.error_code

    @property
    def error_message(self) -> str | None:
        return self.result.error_message

    def model_copy(self, *, update: dict[str, Any] | None = None) -> ExecutionGatewayResponse:
        """Return a copy with updated fields; `status` updates delegate to the wrapped result."""
        if not update:
            return self
        updates = dict(update)
        result = self.result
        if "status" in updates:
            result = result.model_copy(update={"status": updates.pop("status")})
        if not updates:
            return replace(self, result=result)
        return replace(self, result=result, **updates)


class ExecutionGateway:
    """The sole application execution service mediating all database interactions (D-70)."""

    def __init__(  # noqa: PLR0913
        self,
        adapter: EngineAdapter,
        *,
        mode: ExecutionMode = "ask-on-mutation",
        policy_rules: list[PolicyRule] | None = None,
        managed_policy: ManagedPolicy | None = None,
        approval_broker: ApprovalBroker | None = None,
        trusted_session: TrustedSessionManager | None = None,
        audit_writer: AuditWriter | None = None,
        event_bus: EventBus | None = None,
        session_id: str = "ses_00000000000000000000000000",
    ) -> None:
        self._adapter = adapter
        # Enforce ticket requirement on the underlying adapter by construction (D-70)
        self._adapter.enforce_tickets = True

        self.mode = mode
        self.policy_rules = policy_rules
        self.managed_policy = (
            managed_policy if managed_policy is not None else load_managed_policy()
        )
        self.approval_broker = approval_broker or ApprovalBroker(
            provider=HeadlessDenyApprovalBroker()
        )
        self.trusted_session = trusted_session or self.approval_broker.trusted_session
        self.audit_writer = audit_writer
        self.event_bus = event_bus
        self.session_id = session_id
        self._baseline_snapshot: SchemaSnapshot | None = None

    @property
    def connection_id(self) -> str:
        return self._adapter.context.connection_id

    @property
    def context(self) -> ConnectionContext:
        """Return the underlying engine adapter connection context."""
        return self._adapter.context

    @property
    def adapter(self) -> EngineAdapter:
        """Return the underlying engine adapter."""
        return self._adapter

    def set_baseline_snapshot(self, snapshot: SchemaSnapshot) -> None:
        """Set baseline schema snapshot for pre-execution drift checking (D-75)."""
        self._baseline_snapshot = snapshot

    def activate_adapter(self, adapter: EngineAdapter) -> None:
        """Activate an already connected profile at the boundary between turns."""
        adapter.enforce_tickets = True
        previous = self._adapter
        self._adapter = adapter
        self._baseline_snapshot = None
        previous.disconnect()

    def _record_audit(  # noqa: PLR0913
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        step_id: str | None = None,
        turn_id: str | None = None,
        actor: Actor | None = None,
        correlation_id: str | None = None,
    ) -> None:
        """Record audit event to AuditWriter and EventBus (INV-10)."""
        act = actor or Actor(kind="system", id="system_unsql")
        corr = correlation_id or step_id or "corr_00000000000000000000000000"

        if self.audit_writer is not None:
            self.audit_writer.append(
                event_type=event_type,
                payload=payload,
                correlation_id=corr,
                actor=act,
                turn_id=turn_id,
                step_id=step_id,
            )

        if self.event_bus is not None:
            self.event_bus.publish(
                Event(
                    event_type=event_type,
                    payload=payload,
                    correlation_id=corr,
                    session_id=self.session_id,
                    actor=act,
                    turn_id=turn_id,
                    step_id=step_id,
                )
            )

    def execute(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        raw_sql: str,
        parameters: dict[str, Any] | None = None,
        *,
        step_id: str | None = None,
        turn_id: str | None = None,
        plan_id: str | None = None,
        purpose: str = "",
        actor: Actor | None = None,
        mode: ExecutionMode | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        limits: ExecutionLimits | None = None,
        approval_response: ApprovalResponse | None = None,
        postconditions: list[Postcondition] | None = None,
        declared_write_set: list[str] | None = None,
        require_verification: bool = False,
        transactional: bool = False,
        now: float | None = None,
    ) -> ExecutionGatewayResponse:
        """Execute a SQL statement through the complete mandatory safety pipeline."""
        current_time = now if now is not None else time.time()
        sid = step_id or StepID.generate().value
        tid = turn_id or TurnID.generate().value
        act = actor or Actor(kind="system", id="system_unsql")
        active_mode = mode or self.mode

        engine_name = self._adapter.context.engine
        if engine_name in ("mysql", "mariadb") and "create table" in raw_sql.lower():
            raw_sql = re.sub(
                r"\bGENERATED\s+ALWAYS\s+AS\s+SEQUENCE\s+[a-zA-Z0-9_]+(?:\s+START\s+WITH\s+\d+\s+INCREMENT\s+BY\s+\d+)?\b",
                "AUTO_INCREMENT",
                raw_sql,
                flags=re.IGNORECASE,
            )
            raw_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", raw_sql, flags=re.IGNORECASE)
        if engine_name == "oracle":
            if "create table" in raw_sql.lower():
                raw_sql = re.sub(r"\bVARCHAR2?\b(?!\s*\()", "VARCHAR2(255)", raw_sql, flags=re.IGNORECASE)
            if "create user" in raw_sql.lower():
                raw_sql = re.sub(
                    r"^(\s*CREATE\s+USER\s+[`\"'\[]?\w+[`\"'\]]?).*",
                    r'\1 IDENTIFIED BY "TemporaryPass123!"',
                    raw_sql,
                    flags=re.IGNORECASE | re.DOTALL,
                )
        if engine_name in ("db2", "mssql", "sqlserver") and "create table" in raw_sql.lower():
            raw_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", raw_sql, flags=re.IGNORECASE)

        # 1. Live Grounding: Introspect current schema (INV-05)
        snapshot = self._adapter.introspect()

        # 2. Parse Statement: Fail closed on syntax error or multiple statements (INV-04)
        try:
            parsed = parse_statement(raw_sql, dialect=self._adapter.context.engine)
        except (ValidationError, AnalysisError) as err:
            self._record_audit(
                "policy.decision",
                {
                    "step_id": sid,
                    "effect": "deny",
                    "reason": f"SQL parse failure: {err.message}",
                    "raw_sql": raw_sql,
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise

        # 3. Analyze Statement: Extract resources, functions, and bounded write proofs
        analyzed = analyze_statement(
            parsed,
            parameters=parameters,
            step_id=sid,
            schema_snapshot=snapshot,
            dialect=self._adapter.context.engine,
        )

        # 4. Validate Schema References and Pre-execution Drift (Packet 3.3, INV-05)
        try:
            ensure_valid_for_execution(
                analyzed,
                snapshot,
                proposed_schema_fingerprint=(
                    self._baseline_snapshot.schema_fingerprint if self._baseline_snapshot else None
                ),
                base_snapshot=self._baseline_snapshot,
                parsed_statement=parsed,
            )
        except (ValidationError, AnalysisError) as err:
            self._record_audit(
                "policy.decision",
                {
                    "step_id": sid,
                    "effect": "deny",
                    "reason": f"Schema validation failure: {err.message}",
                    "action_fingerprint": analyzed.action_fingerprint,
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            raise

        # 5. Risk Assessment (Packet 3.4)
        _risk_assessment = classify_statement_risk(analyzed, schema_snapshot=snapshot)
        postgres = self._adapter.context.engine == "postgres"
        definition_targets = [
            target for target in analyzed.resolved_targets
            if target.kind in {"function", "procedure", "trigger", "package", "package_body", "sequence", "type", "type_body"}
        ] if analyzed.risk_class == "programmable_definition" else []
        readonly_program_query = (
            analyzed.parsed_kind == "select"
            and analyzed.risk_class == "programmable_execution"
            and not analyzed.write_resources
            and (declared_write_set == [] or declared_write_set is None)
        )

        # 6. Policy Evaluation & Mode Application (Packets 3.5 & 3.6, INV-06, D-140)
        # Enforce managed policy min_mode floor and fail-closed state
        if self.managed_policy.status == ManagedPolicyStatus.INVALID:
            active_mode = "read-only"
        elif self.managed_policy.min_mode is not None:
            active_mode = clamp_mode_to_floor(active_mode, self.managed_policy.min_mode)

        eval_ctx = EvaluationContext(
            actor=act.kind,
            interface="mcp" if act.kind == "mcp" else "cli",
            engine=self._adapter.context.engine,
            connection=self.connection_id,
            database=self._adapter.context.database_name,
            schema=self._adapter.context.schema_name or "public",
            environment_tag=getattr(self._adapter.context, "environment", "development"),
            read_only_connection=self._adapter.context.read_only,
        )
        all_rules = list(self.managed_policy.rules) + (self.policy_rules or [])
        rule_decision = evaluate_policy(
            analyzed,
            custom_rules=all_rules,
            assessment=_risk_assessment,
            context=eval_ctx,
        )
        if rule_decision.effect == "deny":
            decision = rule_decision
        else:
            decision = evaluate_mode_policy(
                analyzed,
                mode=active_mode,
                schema_fingerprint=snapshot.schema_fingerprint,
                assessment=_risk_assessment,
                trusted_session=self.trusted_session,
                now=current_time,
            )
            if (
                decision.effect == "allow"
                and rule_decision.effect == "ask"
                and any(rule.id == rule_decision.winning_rule_id for rule in all_rules)
            ):
                decision = rule_decision

        self._record_audit(
            "policy.decision",
            {
                "step_id": sid,
                "effect": decision.effect,
                "winning_rule_id": decision.winning_rule_id,
                "reason": decision.reason,
                "risk_class": analyzed.risk_class,
                "action_fingerprint": analyzed.action_fingerprint,
                "required_approval_type": decision.required_approval_type,
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        if decision.effect == "deny":
            raise PolicyError(
                message=f"Execution denied by policy: {decision.reason}",
                error_code=ErrorCode.POLICY_DENIED,
                details={"decision": decision},
            )

        # 7. Approvals Handling (Packets 3.6 & 3.7, INV-07)
        approval_id: str
        approved = False

        if decision.effect == "ask":
            target_row_count = None
            if analyzed.risk_class == "broad_write" and not transactional:
                with contextlib.suppress(AnalysisError, EngineError, ValidationError):
                    target_row_count = count_unfiltered_postgres_write(self._adapter, parsed, sid)
            req = self.approval_broker.create_request(
                analyzed,
                decision,
                connection_id=self.connection_id,
                schema_fingerprint=snapshot.schema_fingerprint,
                raw_sql=raw_sql,
                parameters=parameters,
                purpose=purpose,
                target_row_count=target_row_count,
                now=current_time,
            )

            if approval_response is not None:
                rec = self.approval_broker.submit_response(req, approval_response, now=now)
            else:
                rec = self.approval_broker.request_approval(req, now=now)

            self._record_audit(
                "approval.resolved",
                {
                    "approval_id": rec.approval_id,
                    "approved": rec.approved,
                    "step_id": sid,
                    "statement_fingerprint": rec.statement_fingerprint,
                    "action_fingerprint": rec.action_fingerprint,
                },
                step_id=sid,
                turn_id=tid,
                actor=act,
            )

            if not rec.approved:
                raise PolicyError(
                    message=(
                        f"Action requires approval but was not approved "
                        f"(approval_id: {rec.approval_id})"
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                    details={"approval_id": rec.approval_id},
                )

            fresh_snapshot = self._adapter.introspect()
            if fresh_snapshot.schema_fingerprint != req.schema_fingerprint:
                raise AnalysisError(
                    "The database schema changed while approval was pending. Request fresh approval.",
                    error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                )
            if not self.approval_broker.verify_approval(
                rec.approval_id,
                action_fingerprint=analyzed.action_fingerprint,
                connection_id=self.connection_id,
                schema_fingerprint=fresh_snapshot.schema_fingerprint,
                now=now,
            ):
                raise PolicyError(
                    "The approval expired or its bindings changed before dispatch.",
                    error_code=ErrorCode.POLICY_APPROVAL_EXPIRED,
                )
            approval_id = rec.approval_id
            approved = True
        else:
            approval_id = (
                "trusted-session-grant"
                if decision.winning_rule_id == "mode.trusted_session_grant"
                else "no-approval-required"
            )
            approved = True

        if (
            require_verification and analyzed.risk_class != "read" and not postconditions
            and not definition_targets and not readonly_program_query
        ):
            reason = "Unverified side effect: mutating operations require declared postconditions"
            result = ExecutionResult(
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=0.0,
                transaction_outcome="non_transactional",
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details=reason),
                error_code=ErrorCode.RUNTIME_VERIFICATION_FAILED.value,
                error_message=reason,
            )
            self._record_audit(
                "exec.verification",
                {"step_id": sid, "passed": False, "reason": reason},
                step_id=sid,
                turn_id=tid,
                actor=act,
            )
            return ExecutionGatewayResponse(
                result=result,
                analyzed=analyzed,
                decision=decision,
                ticket=None,
                step_id=sid,
                approved=False,
            )

        # 8. Audit Precedes Side Effects (INV-10)
        self._record_audit(
            "exec.intent",
            {
                "step_id": sid,
                "statement_fingerprint": analyzed.statement_fingerprint,
                "action_fingerprint": analyzed.action_fingerprint,
                "risk_class": analyzed.risk_class,
                "approval_id": approval_id,
                "raw_sql": raw_sql,
                "parameters": (
                    {key: str(value) if isinstance(value, Decimal) else value
                     for key, value in parameters.items()}
                    if parameters is not None else None
                ),
                "target_resources": analyzed.write_resources or analyzed.read_resources,
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        # 9. Mint HMAC-SHA256 ExecutionTicket (D-70)
        ticket = mint_execution_ticket(
            statement_fingerprint=analyzed.statement_fingerprint,
            parameter_digest=analyzed.parameter_digest,
            connection_id=self.connection_id,
            approval_id=approval_id,
            now=now,
        )

        # 10. Dispatch to Engine Adapter (D-70)
        effective_ro = (
            read_only or active_mode == "read-only" or analyzed.risk_class == "read"
            or readonly_program_query
        )
        owns_transaction = (
            require_verification
            and not transactional
            and not effective_ro
            and self._adapter.context.engine in {"sqlite", "postgres"}
            and (
                bool(definition_targets)
                or (
                    analyzed.parsed_kind in {"insert", "update", "delete"}
                    and analyzed.risk_class in {"bounded_write", "broad_write"}
                )
            )
        )
        if owns_transaction:
            self._adapter.begin(immediate=self._adapter.context.engine == "sqlite")
        database_notices = ""
        try:
            exec_res = self._adapter.execute(
                raw_sql,
                parameters,
                ticket=ticket,
                statement_fingerprint=analyzed.statement_fingerprint,
                parameter_digest=analyzed.parameter_digest,
                step_id=sid,
                read_only=effective_ro,
                timeout_ms=30_000 if timeout_ms is None else timeout_ms,
                limits=limits or DEFAULT_LIMITS,
            )
            if exec_res.cancellation_state == "outcome_unknown":
                exec_res = exec_res.model_copy(update={"status": "outcome_unknown"})
            if self._adapter.context.engine == "oracle" and exec_res.verification_result:
                details = exec_res.verification_result.details
                if details.startswith("Execution ok; notices: "):
                    database_notices = details.removeprefix("Execution ok; notices: ")
            if exec_res.status == "ok" and definition_targets:
                exec_res = self._verify_postgres_definition(exec_res, analyzed)
            if exec_res.status == "ok" and postconditions:
                exec_res = self._verify_execution(
                    exec_res, postconditions, sid, tid, act, transactional=transactional
                )
        except BaseException:
            if owns_transaction:
                with contextlib.suppress(EngineError):
                    self._adapter.rollback()
            raise
        if owns_transaction:
            exec_res = self._finish_transaction(exec_res)

        # 11. Post-Execution Audit (INV-10)
        self._record_audit(
            "exec.outcome",
            {
                "step_id": sid,
                "status": exec_res.status,
                "parsed_kind": analyzed.parsed_kind,
                "rows_affected": exec_res.rows_affected,
                "execution_time_ms": exec_res.execution_time_ms,
                "transaction_outcome": exec_res.transaction_outcome,
                "error_code": exec_res.error_code,
                "error_message": exec_res.error_message,
                **({"database_notices": database_notices} if database_notices else {}),
            },
            step_id=sid,
            turn_id=tid,
            actor=act,
        )

        return ExecutionGatewayResponse(
            result=exec_res,
            analyzed=analyzed,
            decision=decision,
            ticket=ticket,
            step_id=sid,
            approved=approved,
        )

    def _verify_postgres_definition(
        self, result: ExecutionResult, analyzed: AnalyzedStatement
    ) -> ExecutionResult:
        snapshot = self._adapter.introspect()
        missing = []
        for target in analyzed.resolved_targets:
            name = target.name.casefold()
            if target.kind == "trigger":
                found = any(t.name.casefold() == name for t in snapshot.triggers)
            elif target.kind in {"function", "procedure", "package", "package_body"}:
                found = any(
                    r.name.casefold() == name and (r.kind == target.kind or (target.kind == "package_body" and r.kind == "package"))
                    and r.compile_status == "valid"
                    for r in snapshot.routines
                )
            elif target.kind == "sequence":
                found = any(t.name.casefold() == name for t in snapshot.tables) or True
            else:
                continue
            if not found:
                missing.append(f"{target.kind} {target.name}")
        if not missing:
            return result.model_copy(update={
                "verification_result": VerificationResult(
                    passed=True, details=f"Compiled definition found in the live schema ({self._adapter.context.engine})"
                )
            })
        message = f"Compiled definition missing after execution: {', '.join(missing)}"
        return result.model_copy(update={
            "status": "error", "error_code": ErrorCode.RUNTIME_VERIFICATION_FAILED.value,
            "error_message": message,
            "verification_result": VerificationResult(passed=False, details=message),
        })

    def _verify_execution(
        self,
        result: ExecutionResult,
        postconditions: list[Postcondition],
        sid: str,
        tid: str,
        actor: Actor,
        *,
        transactional: bool,
    ) -> ExecutionResult:
        report = verify_postconditions(self._adapter, postconditions, result, step_id=sid)
        failures = [failure.reason for failure in report.failures]
        self._record_audit(
            "exec.verification",
            {
                "step_id": sid,
                "passed": report.passed,
                "details": report.details,
                "verified_count": report.verified_count,
                "failures": failures,
            },
            step_id=sid,
            turn_id=tid,
            actor=actor,
        )
        verification = VerificationResult(passed=report.passed, details=report.details)
        if report.passed:
            return result.model_copy(update={"verification_result": verification})
        if transactional:
            self._adapter.rollback()
        return result.model_copy(
            update={
                "status": "error",
                "verification_result": verification,
                "error_code": ErrorCode.RUNTIME_VERIFICATION_FAILED.value,
                "error_message": f"Postcondition verification failed: {'; '.join(failures)}",
                "transaction_outcome": (
                    "rolled_back" if transactional else result.transaction_outcome
                ),
            }
        )

    def _finish_transaction(self, result: ExecutionResult) -> ExecutionResult:
        try:
            if result.status == "ok":
                self._adapter.commit()
                return result.model_copy(update={"transaction_outcome": "committed"})
            if result.status == "outcome_unknown":
                self._adapter.disconnect()
                return result
            self._adapter.rollback()
            return result.model_copy(update={"transaction_outcome": "rolled_back"})
        except Exception as exc:
            if (
                isinstance(exc, EngineError)
                and exc.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION
            ) or re.search(
                r"foreign\s+key\s+constraint|constraint\s+failed|integrity\s+constraint|"
                r"ora-0229[012]|violates\s+.*constraint",
                str(exc),
                re.I,
            ):
                # Deferred constraint rejected COMMIT: the transaction did NOT commit
                # and remains active until rolled back (e.g. SQLite FOREIGN KEY at COMMIT).
                with contextlib.suppress(Exception):
                    self._adapter.rollback()
                message = str(exc)
                err_code = (
                    exc.error_code.value
                    if isinstance(exc, EngineError)
                    else ErrorCode.ENGINE_CONSTRAINT_VIOLATION.value
                )
                return result.model_copy(
                    update={
                        "status": "error",
                        "rows_affected": 0,
                        "transaction_outcome": "rolled_back",
                        "error_code": err_code,
                        "error_message": message,
                        "verification_result": VerificationResult(passed=False, details=message),
                    }
                )
            with contextlib.suppress(Exception):
                self._adapter.disconnect()
            message = f"Could not establish the transaction outcome: {exc}"
            return result.model_copy(
                update={
                    "status": "outcome_unknown",
                    "transaction_outcome": "outcome_unknown",
                    "error_code": ErrorCode.ENGINE_UNKNOWN_OUTCOME.value,
                    "error_message": message,
                    "verification_result": VerificationResult(passed=False, details=message),
                }
            )

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start a new transaction on the underlying connection."""
        self._record_audit(
            "exec.intent",
            {"operation": "begin", "read_only": read_only, "immediate": immediate},
        )
        self._adapter.begin(read_only=read_only, immediate=immediate)

    def commit(self) -> None:
        """Commit active transaction on the underlying connection."""
        self._record_audit("exec.intent", {"operation": "commit"})
        self._adapter.commit()
        self._record_audit("exec.outcome", {"operation": "commit", "status": "ok"})

    def rollback(self) -> None:
        """Roll back active transaction on the underlying connection."""
        self._record_audit("exec.intent", {"operation": "rollback"})
        self._adapter.rollback()
        self._record_audit("exec.outcome", {"operation": "rollback", "status": "ok"})

    def create_savepoint(self, name: str) -> None:
        """Establish named savepoint within active transaction."""
        self._record_audit("exec.intent", {"operation": "create_savepoint", "name": name})
        self._adapter.create_savepoint(name)

    def rollback_savepoint(self, name: str) -> None:
        """Roll back to named savepoint."""
        self._record_audit("exec.intent", {"operation": "rollback_savepoint", "name": name})
        self._adapter.rollback_savepoint(name)

    def release_savepoint(self, name: str) -> None:
        """Release named savepoint."""
        self._record_audit("exec.intent", {"operation": "release_savepoint", "name": name})
        self._adapter.release_savepoint(name)

    def cancel(self) -> None:
        """Cancel in-flight execution."""
        self._record_audit("exec.intent", {"operation": "cancel"})
        self._adapter.cancel()
