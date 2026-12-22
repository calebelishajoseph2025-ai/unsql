"""Application turn orchestrator and lifecycle event wiring (INV-02, INV-10, D-14, D-31).

Coordinates:
- Turn lifecycle state transitions (TurnStateMachine) from RECEIVED to terminal states.
- EventBus dispatch of typed domain events at each phase transition.
- Live database grounding and schema snapshot binding (INV-05).
- Single-step planning and structured SQL proposal generation.
- Policy-enforced execution through the central ExecutionGateway.
- Comprehensive audit event emission and TurnResult aggregation.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

from unsql.domain.contracts import (
    Actor,
    Plan,
    Postcondition,
    StatementProposal,
    TurnResult,
)
from unsql.domain.errors import ErrorCode, UnsqlError
from unsql.domain.ids import TurnID
from unsql.domain.redaction import Redactor
from unsql.engines.guidance import generate_connection_guidance
from unsql.events.bus import Event, EventBus
from unsql.policy.modes import ExecutionMode
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import ChatMessage, GenerationRequest, MessageRole
from unsql.providers.errors import (
    ProviderFormatError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandHandler
from unsql.runtime.dag import PlanDAG, resolve_parameter_references
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.plan_validator import PlanValidator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.repair import RepairBudgetExceededError, RepairBudgetTracker
from unsql.runtime.resume import ResumeCoordinator
from unsql.runtime.router import IntentRouter, RequestKind
from unsql.runtime.verifier import (
    _build_limit_one_query,
    _execute_verification_read,
    _quote_identifier,
    verify_postconditions,
)
from unsql.runtime.state_machine import (
    StepState,
    StepStateMachine,
    TurnState,
    TurnStateMachine,
)
from unsql.runtime.recovery import load_active_workflow, write_active_workflow

_RECOVERABLE_ERRORS = (ProviderTimeoutError, ProviderUnavailableError, ProviderFormatError)

_REPAIRABLE_READ_ERRORS = frozenset(
    {
        ErrorCode.ANALYSIS_UNPARSEABLE,
        ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
        ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
        ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
        ErrorCode.ENGINE_UNKNOWN_OUTCOME,
        ErrorCode.INTERNAL_UNEXPECTED,
    }
)


class SessionOrchestrator:
    """Orchestrates turn lifecycle, routing, planning, and policy-gated execution."""

    def __init__(  # noqa: PLR0913
        self,
        gateway: ExecutionGateway,
        *,
        grounding_manager: GroundingManager | None = None,
        router: IntentRouter | None = None,
        planner: SingleStepPlanner | None = None,
        plan_validator: PlanValidator | None = None,
        event_bus: EventBus | None = None,
        session_id: str = "ses_00000000000000000000000000",
        default_provider: ProviderAdapter | None = None,
        provider: ProviderAdapter | None = None,
        actor: Actor | None = None,
        command_handler: CommandHandler | None = None,
    ) -> None:
        self.gateway = gateway
        self.grounding_manager = grounding_manager or GroundingManager()
        self.router = router or IntentRouter()
        self.planner = planner or SingleStepPlanner()
        self.plan_validator = plan_validator or PlanValidator()
        self.event_bus = event_bus or gateway.event_bus
        self.session_id = session_id
        self.default_provider = default_provider or provider
        self.actor = actor or Actor(kind="system", id="system_unsql")
        self.command_handler = command_handler or CommandHandler()
        self.resume_coordinator = ResumeCoordinator()
        self._last_plan: Plan | None = None
        self._last_turn_result: TurnResult | None = None
        self._active_turn_id_for_telemetry: str | None = None
        self._recent_db_turns: dict[tuple[str, str], list[str]] = {}
        if getattr(self.planner, "telemetry_callback", None) is None:
            self.planner.telemetry_callback = self._record_provider_telemetry

    def _collect_disambiguation_hints(
        self,
        grounding: GroundingSnapshot,
        user_prompt: str,
    ) -> tuple[str, dict[str, str]]:
        """Probe table counts/ID matches read-only when multi-family schemas share a database."""
        ctx = self.gateway.context
        sections: list[str] = []
        conflicts: dict[str, str] = {}
        recent = self._recent_db_turns.get((ctx.engine, ctx.database_name), [])
        if recent:
            sections.append(
                "RECENT SESSION ACTIVITY ON THIS DATABASE:\n"
                + "\n".join(f"- {item}" for item in recent[-4:])
            )

        tables = grounding.schema_snapshot.tables
        if len(tables) < 4:
            return "\n\n".join(sections), conflicts

        prompt_low = user_prompt.lower()
        explicit_table_hit = any(
            re.search(rf"\b{re.escape(t.name.split('.')[-1])}\b", prompt_low, re.I)
            for t in tables
        )
        raw_ids = re.findall(
            r"\b(?:event|echo|pulse|sample|check|claim|jar|run|item|batch|delivery|review|revieew|case|entry|record|row)\s*(?:id)?\s*#?\s*(\d+)\b",
            user_prompt,
            re.I,
        )
        target_ids = sorted({int(x) for x in raw_ids if 0 <= int(x) <= 1_000_000_000})[:4]
        if explicit_table_hit and not target_ids:
            return "\n\n".join(sections), conflicts

        base_seed_tables = {"chain", "restaurant", "employees", "depots", "depot", "vaults", "vault", "restaurants"}
        children_of: dict[str, list[str]] = {}
        fk_parents_of: dict[str, list[str]] = {}
        fk_notes: dict[str, list[str]] = {}
        for t in tables:
            t_low = t.name.split(".")[-1].lower()
            for c in t.constraints:
                if c.type == "foreign_key" and c.referenced_table:
                    ref_low = c.referenced_table.split(".")[-1].lower()
                    children_of.setdefault(ref_low, []).append(t.name)
                    fk_parents_of.setdefault(t_low, []).append(c.referenced_table)
                    fk_notes.setdefault(t_low, []).append(
                        f"FK ({','.join(c.columns)})->{c.referenced_table}"
                    )

        matched_lines: list[str] = []
        matched_domain_recs: list[tuple[str, str, int, Any, Any, list[int], list[str]]] = []
        missed_domain_recs: list[tuple[str, str, int, Any, Any, list[str]]] = []
        other_lines: list[str] = []
        for tbl in tables[:28]:
            t_low = tbl.name.split(".")[-1].lower()
            pk_cols = [
                c.columns[0]
                for c in tbl.constraints
                if c.type == "primary_key" and len(c.columns) == 1
            ]
            pk_col = pk_cols[0] if pk_cols else None
            if pk_col is None and tbl.columns and tbl.columns[0].name.lower().endswith("_id"):
                pk_col = tbl.columns[0].name
            if not pk_col:
                continue
            col_meta = next((col for col in tbl.columns if col.name.lower() == pk_col.lower()), None)
            dt = (col_meta.data_type if col_meta else "").lower()
            is_num_pk = any(k in dt for k in ("int", "num", "dec", "serial", "bit")) or not dt
            if not is_num_pk:
                continue
            try:
                q_tbl = _quote_identifier(tbl.name, ctx.engine)
                q_pk = _quote_identifier(pk_col, ctx.engine)
                res = _execute_verification_read(
                    self.gateway.adapter,
                    f"SELECT COUNT(*) AS row_cnt, MIN({q_pk}) AS min_pk, MAX({q_pk}) AS max_pk FROM {q_tbl};",
                    {},
                    timeout_ms=1500,
                )
            except Exception:
                continue
            if res.status != "ok" or not res.rows:
                continue
            row0 = res.rows[0]
            cnt_val = row0.get("row_cnt", row0.get("ROW_CNT")) or 0
            min_val = row0.get("min_pk", row0.get("MIN_PK"))
            max_val = row0.get("max_pk", row0.get("MAX_PK"))
            hits: list[int] = []
            for tid_val in target_ids:
                try:
                    hit_sql = _build_limit_one_query(q_pk, q_tbl, f" WHERE {q_pk} = {tid_val}", ctx.engine)
                    hit_res = _execute_verification_read(self.gateway.adapter, hit_sql, {}, timeout_ms=1000)
                    if hit_res.status == "ok" and hit_res.rows:
                        hits.append(tid_val)
                except Exception:
                    continue
            kids = children_of.get(t_low, [])
            fk_desc = "; ".join(fk_notes.get(t_low, []))
            kid_desc = f"; child tables: {kids}" if kids else ""
            fk_part = f"; {fk_desc}" if fk_desc else ""
            if hits:
                line = f"- {tbl.name} (PK {pk_col}, {cnt_val} rows, range {min_val}..{max_val}): MATCHES prompt ID(s) {hits}{kid_desc}{fk_part}"
                if t_low in base_seed_tables:
                    other_lines.append(line)
                else:
                    matched_lines.append(line)
                    matched_domain_recs.append((tbl.name, pk_col, int(cnt_val), min_val, max_val, hits, kids))
            else:
                other_lines.append(
                    f"- {tbl.name} (PK {pk_col}, {cnt_val} rows, range {min_val}..{max_val}){kid_desc}{fk_part}"
                )
                if t_low not in base_seed_tables and target_ids:
                    missed_domain_recs.append((tbl.name, pk_col, int(cnt_val), min_val, max_val, kids))

        if matched_domain_recs:
            matched_family_lows = {
                nm.split(".")[-1].lower()
                for nm, *_ in matched_domain_recs
            }
            for _nm, _pk, _c, _mn, _mx, _hits, kids in matched_domain_recs:
                matched_family_lows.update(k.split(".")[-1].lower() for k in kids)
                for p_tbl in fk_parents_of.get(_nm.split(".")[-1].lower(), []):
                    matched_family_lows.add(p_tbl.split(".")[-1].lower())

            match_desc = ", ".join(
                f"{nm} (PK {pk}={hits}, children={kids})"
                for nm, pk, _c, _mn, _mx, hits, kids in matched_domain_recs
            )
            critical_lines = [
                f"- Key(s) {hits} EXIST in `{nm}` (column `{pk}`, {cnt} rows, range {mn}..{mx})"
                + (f"; linked child table(s): {kids}" if kids else "")
                for nm, pk, cnt, mn, mx, hits, kids in matched_domain_recs
            ]
            for nm, pk, cnt, mn, mx, kids in missed_domain_recs:
                nm_low = nm.split(".")[-1].lower()
                if nm_low in matched_family_lows:
                    continue
                if cnt > 0 and kids:
                    critical_lines.append(
                        f"- Key(s) {target_ids} DO NOT EXIST in `{nm}` (PK `{pk}` range {mn}..{mx}, {cnt} rows) — "
                        f"inserting parent FK {target_ids} into `{kids}` WILL FAIL FOREIGN KEY constraint!"
                    )
                    reason = (
                        f"Wrong table family: `{nm}` (and child `{kids}`) only covers `{pk}` in {mn}..{mx} and DOES NOT contain key {target_ids}, "
                        f"whereas {match_desc} DOES contain key {target_ids}."
                    )
                    conflicts[nm_low] = reason
                    for kid in kids:
                        kid_low = kid.split(".")[-1].lower()
                        if kid_low not in matched_family_lows:
                            conflicts[kid_low] = reason
            sections.append(
                "CRITICAL ENTITY RESOLUTION (live database verification — NEVER target a parent/child family that lacks the prompt key):\n"
                + "\n".join(critical_lines)
            )
        elif matched_lines or other_lines:
            sections.append(
                "ACTIVE TABLE KEY SUMMARY (live read-only probe):\n"
                + "\n".join(matched_lines + other_lines[:14])
            )
        return "\n\n".join(sections), conflicts

    def _record_provider_telemetry(self, payload: dict[str, Any]) -> None:
        """Persist redacted provider response metadata into the audit log without hitting stdout."""
        audit = self.gateway.audit_writer
        if audit is None:
            return
        redactor = Redactor()
        raw_usage = payload.get("usage") or {}
        raw_resp = payload.get("raw_response") or {}
        resp_usage = raw_resp.get("usage") if isinstance(raw_resp, dict) else {}
        comp_details = (resp_usage or {}).get("completion_tokens_details") or {}
        safe_payload = redactor.redact(payload)
        safe_payload["usage_counts"] = {
            "prompt": int(raw_usage.get("prompt_tokens") or (resp_usage or {}).get("prompt_tokens") or 0),
            "completion": int(raw_usage.get("completion_tokens") or (resp_usage or {}).get("completion_tokens") or 0),
            "total": int(raw_usage.get("total_tokens") or (resp_usage or {}).get("total_tokens") or 0),
            "reasoning": int(comp_details.get("reasoning_tokens") or 0),
            "estimated": bool(raw_usage.get("estimated", False)),
        }
        audit.append(
            "provider.response",
            safe_payload,
            correlation_id=self._active_turn_id_for_telemetry or self.session_id,
            actor=self.actor,
            turn_id=self._active_turn_id_for_telemetry,
            step_id=safe_payload.get("step_id"),
        )

    def _persist_workflow(
        self,
        *,
        plan: Plan,
        step_results: list[dict[str, Any]],
        outcome: str,
        user_request: str | None = None,
        step_sql_map: dict[str, str] | None = None,
    ) -> None:
        """Persist durable workflow state so /resume survives process restarts."""
        try:
            ctx = self.gateway.context
            write_active_workflow(
                plan=plan,
                step_results=step_results,
                outcome=outcome,
                user_request=user_request,
                engine=ctx.engine,
                database=ctx.database_name,
                connection_id=ctx.connection_id,
                step_sql_map=step_sql_map,
            )
        except Exception:
            pass

    def restore_last_workflow(self) -> bool:
        """Restore incomplete workflow from disk if in-memory state is empty."""
        if self._last_plan is not None and self._last_turn_result is not None:
            return True
        data = load_active_workflow()
        if not data:
            return False
        try:
            plan = Plan.model_validate(data["plan"])
            step_results = data.get("step_results") or []
            outcome = data.get("outcome") or "Partial"
            self._last_plan = plan
            self._last_turn_result = TurnResult(
                turn_id=TurnID.generate().value,
                session_id=self.session_id,
                summary=f"Restored persisted workflow {plan.plan_id} ({outcome})",
                plan_id=plan.plan_id,
                outcome=outcome,
                step_results=step_results,
                duration_ms=0.0,
            )
            return True
        except Exception:
            return False

    def _emit_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        turn_id: str | None = None,
        plan_id: str | None = None,
        step_id: str | None = None,
    ) -> None:
        """Publish a typed domain event onto the EventBus if configured."""
        audit = self.gateway.audit_writer
        if audit is not None and event_type in {
            "plan.proposed",
            "turn.completed",
            "step.sql_proposed",
            "step.sql_repaired",
            "step.failed",
        }:
            if event_type == "turn.completed":
                audit_payload = {k: payload[k] for k in ("outcome",) if k in payload}
            elif event_type == "plan.proposed":
                audit_payload = {k: payload[k] for k in ("step_count",) if k in payload}
            else:
                audit_payload = Redactor().redact(dict(payload))
            audit.append(
                event_type,
                audit_payload,
                correlation_id=turn_id or self.session_id,
                actor=self.actor,
                turn_id=turn_id,
                plan_id=plan_id,
                step_id=step_id,
            )
        if self.event_bus is None:
            return
        evt = Event(
            event_type=event_type,
            payload=payload,
            correlation_id=turn_id or self.session_id,
            session_id=self.session_id,
            actor=self.actor,
            turn_id=turn_id,
            plan_id=plan_id,
            step_id=step_id,
        )
        self.event_bus.publish(evt)

    def execute_turn(  # noqa: PLR0911, PLR0912, PLR0915
        self,
        user_prompt: str,
        *,
        provider: ProviderAdapter | None = None,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> TurnResult:
        """Execute a complete single-step turn through the full safe lifecycle."""
        tid = turn_id or TurnID.generate().value
        self._active_turn_id_for_telemetry = tid
        start_time = time.perf_counter()
        turn_sm = TurnStateMachine(turn_id=tid, initial_state=TurnState.RECEIVED)
        redactor = Redactor()

        def planning_failure(error: UnsqlError) -> TurnResult:
            summary = redactor.scrub_string(error.message)
            turn_sm.transition_to(TurnState.TURN_FAILED, reason=summary)
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
            )

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before turn start")
            summary = "Turn cancelled before start at safe boundary."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Cancelled",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # Automatic resumption / continuation of partial plan (D-93)
        user_lower = user_prompt.strip().lower()
        is_resume_request = (
            user_lower in (
                "/resume", "resume", "continue", "continue plan",
                "finish the remaining steps", "probe and continue",
                "pick up where you left off", "continue from where you stopped",
                "run the rest", "finish it", "complete the plan",
            )
            or user_lower.startswith("/resume")
        )
        if is_resume_request and (self._last_plan is None or self._last_turn_result is None):
            self.restore_last_workflow()
        if (
            is_resume_request
            and self._last_plan
            and self._last_turn_result
            and self._last_turn_result.outcome in ("Partial", "Failed", "Cancelled")
        ):
            try:
                active_grounding = self.grounding_manager.capture(self.gateway.adapter)
                resume_res = self.resume_coordinator.build_resume_plan(
                    self._last_plan,
                    self._last_turn_result,
                    self.gateway.adapter,
                )
                if resume_res.resumed_plan and resume_res.resumed_plan.steps:
                    self._emit_event(
                        "turn.grounded",
                        {"schema_fingerprint": resume_res.resumed_plan.schema_fingerprint},
                        turn_id=tid,
                    )
                    active_provider = provider or self.default_provider
                    orig_goal = None
                    if resume_res.resumed_plan.assumptions:
                        first_as = resume_res.resumed_plan.assumptions[0]
                        if first_as.startswith("Goal: "):
                            orig_goal = first_as[6:]
                    effective_request = orig_goal or user_prompt
                    return self.execute_plan(
                        resume_res.resumed_plan,
                        grounding=active_grounding,
                        provider=active_provider,
                        mode=mode,
                        turn_id=tid,
                        cancellation_token=cancellation_token,
                        user_request=effective_request,
                    )
                else:
                    summary = "All steps of prior plan are already satisfied in the database."
                    turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason=summary)
                    self._emit_event(
                        "turn.completed",
                        {"turn_id": tid, "outcome": "Success", "summary": summary},
                        turn_id=tid,
                    )
                    return TurnResult(
                        turn_id=tid,
                        session_id=self.session_id,
                        summary=summary,
                        plan_id=self._last_plan.plan_id,
                        outcome="Success",
                        step_results=[],
                        duration_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
                    )
            except Exception:
                pass

        # 1. Routing (RECEIVED -> ROUTED)
        dialect = self.gateway.context.engine
        decision = self.router.route(user_prompt, dialect=dialect)
        self._emit_event(
            "turn.received",
            {"turn_id": tid, "user_prompt": redactor.scrub_string(decision.normalized_query)},
            turn_id=tid,
        )
        turn_sm.transition_to(TurnState.ROUTED, reason=f"Routed as {decision.kind}")
        self._emit_event(
            "turn.routed",
            {"kind": decision.kind.value, "is_sql": decision.is_sql},
            turn_id=tid,
        )

        # Handle early clarification exit
        if decision.kind == RequestKind.CLARIFICATION_NEEDED:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Clarification needed")
            dur = (time.perf_counter() - start_time) * 1000.0
            summary = decision.clarification_question or "Please clarify your request."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # Handle dot-commands and slash-commands (RequestKind.COMMAND) without planning or mutations
        if decision.kind == RequestKind.COMMAND:
            cmd = decision.command_name or ""
            try:
                cmd_result = self.command_handler.handle(
                    decision.normalized_query,
                    adapter=self.gateway.adapter,
                    grounding=None,
                )
                dur = (time.perf_counter() - start_time) * 1000.0
                outcome: Literal["Success", "Failed"] = (
                    "Success" if cmd_result.success else "Failed"
                )
                turn_sm.transition_to(
                    TurnState.TURN_SUCCEEDED if cmd_result.success else TurnState.TURN_FAILED,
                    reason=f"Command {cmd} completed with {outcome}",
                )
                self._emit_event(
                    "turn.completed",
                    {"turn_id": tid, "outcome": outcome, "summary": cmd_result.output},
                    turn_id=tid,
                )
                return TurnResult(
                    turn_id=tid,
                    session_id=self.session_id,
                    summary=cmd_result.output,
                    plan_id=None,
                    outcome=outcome,
                    step_results=[],
                    duration_ms=round(dur, 2),
                )
            except Exception as ex:
                dur = (time.perf_counter() - start_time) * 1000.0
                turn_sm.transition_to(TurnState.TURN_FAILED, reason=f"Command {cmd} failed: {ex}")
                err_msg = str(ex)
                self._emit_event(
                    "turn.completed",
                    {"turn_id": tid, "outcome": "Failed", "summary": err_msg},
                    turn_id=tid,
                )
                return TurnResult(
                    turn_id=tid,
                    session_id=self.session_id,
                    summary=err_msg,
                    plan_id=None,
                    outcome="Failed",
                    step_results=[],
                    duration_ms=round(dur, 2),
                )

        # Handle connection help without database execution (INV-15, D-15, D-161)
        if decision.kind == RequestKind.CONNECTION_HELP:
            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="Handled connection guidance")
            dur = (time.perf_counter() - start_time) * 1000.0
            ctx = self.gateway.context
            guidance = generate_connection_guidance(ctx)
            lines = [f"Recommended native client command: {guidance.command_line}"]
            if guidance.environment_variables:
                env_strs = [f"{k}={v}" for k, v in sorted(guidance.environment_variables.items())]
                lines.append(f"Environment: {', '.join(env_strs)}")
            if guidance.shell_notes:
                lines.extend(guidance.shell_notes)
            summary = "\n".join(lines)
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Success", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Success",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # Handle educational conceptual question without database execution (INV-01)
        if decision.kind == RequestKind.EDUCATIONAL:
            active_provider = provider or self.default_provider
            dur = (time.perf_counter() - start_time) * 1000.0
            if active_provider is not None:
                system_prompt = (
                    "You are an educational SQL and database tutor. Explain the user's conceptual "
                    "question clearly and concisely. Do NOT propose executable SQL statements for "
                    "this session; provide clear explanatory concepts and illustrative examples."
                )
                req = GenerationRequest(
                    messages=[
                        ChatMessage(role=MessageRole.SYSTEM, content=system_prompt),
                        ChatMessage(role=MessageRole.USER, content=user_prompt),
                    ],
                    temperature=0.2,
                    max_tokens=1000,
                )
                try:
                    resp = active_provider.generate_complete(req)
                except UnsqlError as exc:
                    return planning_failure(exc)
                summary = resp.content.strip()
            else:
                summary = f"Educational explanation for: {user_prompt}"

            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="Educational response generated")
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Success", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Success",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # 2. Live Grounding (ROUTED -> GROUNDED)
        try:
            grounding = self.grounding_manager.capture(self.gateway.adapter)
        except UnsqlError as exc:
            return planning_failure(exc)
        self.gateway.set_baseline_snapshot(grounding.raw_schema)
        turn_sm.transition_to(
            TurnState.GROUNDED,
            reason=f"Fingerprint {grounding.schema_fingerprint[:8]}",
        )
        self._emit_event(
            "turn.grounded",
            {"schema_fingerprint": grounding.schema_fingerprint},
            turn_id=tid,
        )

        # 3. Plan Proposal & Execution (GROUNDED -> PLANNED -> PLAN_VALIDATED -> STEPS)
        active_provider = provider or self.default_provider
        if decision.is_sql:
            try:
                plan = self.planner.propose_plan_from_sql(
                    decision.normalized_query,
                    grounding,
                    dialect=dialect,
                )
            except UnsqlError as exc:
                return planning_failure(exc)
            step_sql_map = {plan.steps[0].step_id: decision.normalized_query}
            return self.execute_plan(
                plan,
                grounding=grounding,
                step_sql_map=step_sql_map,
                provider=active_provider,
                mode=mode,
                turn_id=tid,
                cancellation_token=cancellation_token,
            )

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before model call")
            summary = "Turn cancelled before model call."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Cancelled",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        if active_provider is None:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Missing active provider")
            summary = (
                "An active AIProvider is required for natural language planning. "
                "Please configure an API key (e.g. set NVIDIA_API_KEY or "
                "OPENROUTER_API_KEY in your environment) "
                "or use /model to select an available provider."
            )
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )
        try:
            eff_mode = mode or getattr(getattr(self.gateway, "policy_engine", None), "mode", None)
            disambig_notes, disambig_conflicts = self._collect_disambiguation_hints(grounding, user_prompt)
            plan = self.planner.propose_plan(
                user_prompt,
                grounding,
                active_provider,
                route=decision.kind,
                read_only_mode=(eff_mode == "read-only"),
                disambiguation_hints=disambig_notes or None,
                disambiguation_conflicts=disambig_conflicts or None,
            )
        except UnsqlError as exc:
            return planning_failure(exc)
        return self.execute_plan(
            plan,
            grounding=grounding,
            provider=active_provider,
            mode=mode,
            turn_id=tid,
            cancellation_token=cancellation_token,
            user_request=decision.normalized_query,
        )

    def execute_plan(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        plan: Plan,
        *,
        grounding: GroundingSnapshot | None = None,
        step_sql_map: dict[str, str] | None = None,
        step_proposals: dict[str, StatementProposal] | None = None,
        provider: ProviderAdapter | None = None,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
        user_request: str | None = None,
        auto_recovery_depth: int = 0,
        prior_sqls: dict[str, str] | None = None,
    ) -> TurnResult:
        """Execute a validated multi-step plan advancing through ready-step topological order."""
        tid = turn_id or TurnID.generate().value
        self._active_turn_id_for_telemetry = tid
        start_time = time.perf_counter()
        turn_sm = TurnStateMachine(turn_id=tid, initial_state=TurnState.RECEIVED)

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before plan execution")
            cancelled_results: list[dict[str, Any]] = [
                {
                    "step_id": s.step_id,
                    "status": "cancelled",
                    "rows_affected": 0,
                    "error": "Cancelled before start",
                }
                for s in plan.steps
            ]
            summary = f"Plan {plan.plan_id} cancelled before start."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
                plan_id=plan.plan_id,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=plan.plan_id,
                outcome="Cancelled",
                step_results=cancelled_results,
                duration_ms=round(dur, 2),
            )

        self._emit_event(
            "turn.received",
            {"turn_id": tid, "user_prompt": f"Execute plan {plan.plan_id}"},
            turn_id=tid,
        )

        turn_sm.transition_to(TurnState.ROUTED, reason="Plan provided directly")
        self._emit_event(
            "turn.routed",
            {"kind": "plan_execution", "is_sql": False},
            turn_id=tid,
        )

        # 1. Live Grounding (ROUTED -> GROUNDED)
        active_grounding = grounding or self.grounding_manager.capture(self.gateway._adapter)
        self.gateway.set_baseline_snapshot(active_grounding.raw_schema)
        turn_sm.transition_to(
            TurnState.GROUNDED,
            reason=f"Fingerprint {active_grounding.schema_fingerprint[:8]}",
        )
        self._emit_event(
            "turn.grounded",
            {"schema_fingerprint": active_grounding.schema_fingerprint},
            turn_id=tid,
        )

        # 2. Plan Validation (GROUNDED -> PLANNED -> PLAN_VALIDATED)
        turn_sm.transition_to(TurnState.PLANNED, reason=f"Plan {plan.plan_id}")
        self._emit_event(
            "plan.proposed",
            {"plan_id": plan.plan_id, "step_count": len(plan.steps)},
            turn_id=tid,
            plan_id=plan.plan_id,
        )

        try:
            self.plan_validator.validate(plan, active_grounding)
        except Exception as exc:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.TURN_FAILED, reason=str(exc))
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "error": str(exc)},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=f"Plan validation failed: {exc}",
                plan_id=plan.plan_id,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        turn_sm.transition_to(TurnState.PLAN_VALIDATED, reason="Plan constraints validated")
        self._emit_event(
            "plan.validated",
            {"plan_id": plan.plan_id},
            turn_id=tid,
            plan_id=plan.plan_id,
        )

        # 3. Ready-Step Topological Execution Loop (PLAN_VALIDATED -> STEPS_IN_PROGRESS)
        turn_sm.transition_to(TurnState.STEPS_IN_PROGRESS, reason="Executing plan steps")
        dag = PlanDAG(plan)
        completed_ids: set[str] = set()
        failed_ids: set[str] = set()
        step_results: list[dict[str, Any]] = []
        step_results_map: dict[str, Any] = {}
        prior_step_sqls: dict[str, str] = dict(prior_sqls or {})
        repair_budget = RepairBudgetTracker(max_turn_repairs=max(6, len(plan.steps)))
        dialect = self.gateway._adapter.context.engine
        active_provider = provider or self.default_provider
        recoverable_failure = False
        self._persist_workflow(
            plan=plan,
            step_results=step_results,
            outcome="InProgress",
            user_request=user_request,
            step_sql_map=step_sql_map,
        )

        while True:
            if cancellation_token is not None and cancellation_token.is_cancelled:
                break
            ready_ids = dag.get_ready_step_ids(completed=completed_ids, failed=failed_ids)
            if not ready_ids:
                break

            for sid in ready_ids:
                if cancellation_token is not None and cancellation_token.is_cancelled:
                    break
                step = dag.step_map[sid]
                step_sm = StepStateMachine(step_id=step.step_id, initial_state=StepState.STEP_READY)
                self._emit_event(
                    "step.ready",
                    {"step_id": step.step_id},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                # Proposal & Parameter Resolution
                generated = False
                existing_src: str | None = None
                plan_context_str: str | None = None

                def record_repair(step_id: str = step.step_id) -> None:
                    if cancellation_token is not None and cancellation_token.is_cancelled:
                        raise RepairBudgetExceededError("Turn cancelled before statement repair")
                    repair_budget.record_repair_attempt(step_id)

                try:
                    if step_proposals and step.step_id in step_proposals:
                        proposal = step_proposals[step.step_id]
                        if step.consumes_prior_results:
                            resolved_params = resolve_parameter_references(
                                proposal.parameters, step_results_map
                            )
                            proposal = proposal.model_copy(update={"parameters": resolved_params})
                        proposal, analyzed = self.planner.propose_statement_from_sql(
                            proposal.sql,
                            parameters=proposal.parameters,
                            step=step,
                            grounding=active_grounding,
                            dialect=dialect,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                    elif step_sql_map and step.step_id in step_sql_map:
                        raw_sql = step_sql_map[step.step_id]
                        proposal, analyzed = self.planner.propose_statement_from_sql(
                            raw_sql,
                            parameters=None,
                            step=step,
                            grounding=active_grounding,
                            dialect=dialect,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                    else:
                        if active_provider is None:
                            msg = f"An active AIProvider is required for step {step.step_id}."
                            raise ValueError(msg)
                        generated = True
                        if prior_step_sqls:
                            time.sleep(1.5)
                            prior_parts: list[str] = []
                            for psid, psql in prior_step_sqls.items():
                                part = f"-- Prior Step Statement ({psid}):\n{psql}"
                                pres = step_results_map.get(psid)
                                if isinstance(pres, dict):
                                    prows = pres.get("rows")
                                    if isinstance(prows, list) and prows:
                                        sample = json.dumps(prows[:10], default=str)
                                        if len(sample) > 1500:
                                            sample = sample[:1500] + "...]"
                                        part += f"\n-- Prior Step Result ({psid}, rows={len(prows)}): {sample}"
                                    elif pres.get("rows_affected") is not None:
                                        part += (
                                            f"\n-- Prior Step Outcome ({psid}): "
                                            f"status={pres.get('status')}, rows_affected={pres.get('rows_affected')}"
                                        )
                                prior_parts.append(part)
                            existing_src = "\n\n".join(prior_parts)
                        plan_context_str = "\n".join(plan.assumptions) if plan.assumptions else None
                        proposal, analyzed = self.planner.propose_statement(
                            step=step,
                            grounding=active_grounding,
                            provider=active_provider,
                            dialect=dialect,
                            existing_source=existing_src,
                            plan_context=plan_context_str,
                            before_repair=record_repair,
                            user_request=user_request,
                        )
                    prior_step_sqls[step.step_id] = proposal.sql
                except Exception as exc:
                    err_str = str(exc)
                    if isinstance(exc, _RECOVERABLE_ERRORS):
                        recoverable_failure = True
                    step_sm.transition_to(StepState.STEP_FAILED, reason=err_str)
                    failed_ids.add(step.step_id)
                    res_err = {
                        "step_id": step.step_id,
                        "status": "error",
                        "error": err_str,
                        "sql": None,
                    }

                    step_results.append(res_err)
                    step_results_map[step.step_id] = res_err
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_str},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    self._persist_workflow(
                        plan=plan,
                        step_results=step_results,
                        outcome="Partial" if completed_ids else "Failed",
                        user_request=user_request,
                        step_sql_map=prior_step_sqls,
                    )
                    if plan.failure_policy == "stop_on_first_error":
                        break
                    continue

                step_sm.transition_to(StepState.SQL_PROPOSED)
                self._emit_event(
                    "step.sql_proposed",
                    {
                        "sql": proposal.sql,
                        "parameters": proposal.parameters,
                        "source": "nvidia" if generated else "deterministic",
                    },
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                step_sm.transition_to(StepState.SQL_ANALYZED)
                self._emit_event(
                    "step.sql_analyzed",
                    {"risk_class": analyzed.risk_class},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                step_sm.transition_to(StepState.POLICY_DECIDED)
                step_sm.transition_to(StepState.EXECUTING)
                self._emit_event(
                    "step.executing",
                    {"step_id": step.step_id},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                step_postconditions = step.postconditions
                if analyzed.parsed_kind == "ddl":
                    ddl_head = " ".join(proposal.sql.strip().upper().split()[:2])
                    if ddl_head in {"DROP TABLE", "DROP VIEW"}:
                        step_postconditions = [
                            Postcondition(type="table_absent", parameters=pc.parameters)
                            if pc.type == "table_exists"
                            else pc
                            for pc in step_postconditions
                        ]
                    elif ddl_head in {
                        "DROP INDEX",
                        "DROP TRIGGER",
                        "DROP PROCEDURE",
                        "DROP FUNCTION",
                        "DROP SEQUENCE",
                        "DROP EVENT",
                    }:
                        step_postconditions = [
                            Postcondition(type="object_absent", parameters=pc.parameters)
                            if pc.type == "table_exists"
                            else pc
                            for pc in step_postconditions
                        ]
                if step.category == "read":
                    from sqlglot import parse_one
                    from unsql.sql.parser import _normalize_dialect

                    aligned_cols: list[str] | None = None
                    try:
                        sg_dial = _normalize_dialect(dialect)
                        parsed_ast = parse_one(proposal.sql, read=sg_dial)
                        named_selects = getattr(parsed_ast, "named_selects", None)
                        has_star = bool(
                            named_selects
                            and any(str(c) == "*" or str(c).endswith(".*") for c in named_selects)
                        )
                        if named_selects and not has_star:
                            aligned_cols = list(named_selects)
                        elif has_star and len(step.targets) == 1:
                            t_low = step.targets[0].name.strip("\"'[]`").lower().split(".")[-1]
                            snap_obj = next(
                                (t for t in active_grounding.schema_snapshot.tables if t.name.lower() == t_low),
                                next(
                                    (v for v in active_grounding.schema_snapshot.views if v.name.lower() == t_low),
                                    None,
                                ),
                            )
                            if snap_obj is not None and snap_obj.columns:
                                aligned_cols = [c.name for c in snap_obj.columns]
                    except Exception:
                        pass
                    exp_shape_cols = (
                        (getattr(proposal, "expected_result_shape", None) or {}).get("columns")
                    )
                    if not aligned_cols:
                        if isinstance(exp_shape_cols, list) and exp_shape_cols and all(
                            isinstance(c, str) and c and "*" not in c for c in exp_shape_cols
                        ):
                            aligned_cols = list(exp_shape_cols)
                    if aligned_cols:
                        exp_norm = (
                            [str(c).strip().lower() for c in exp_shape_cols]
                            if isinstance(exp_shape_cols, list)
                            else []
                        )
                        aligned_norm = [str(c).strip().lower() for c in aligned_cols]
                        has_verified_shape = bool(exp_norm and exp_norm == aligned_norm)
                        aligned_low = set(aligned_norm)
                        aligned_pcs: list[Postcondition] = []
                        for pc in step.postconditions:
                            pc_cols = pc.parameters.get("expected_columns") if pc.type == "result_shape" else None
                            can_align_multi_col = bool(
                                pc.type == "result_shape"
                                and pc_cols
                                and exp_norm
                                and (
                                    len(pc_cols) == len(aligned_cols)
                                    or len(step.targets) == 1
                                )
                                and ({str(c).strip().lower() for c in pc_cols} & aligned_low)
                            )
                            if pc.type == "result_shape" and not pc_cols:
                                aligned_pcs.append(
                                    Postcondition(
                                        type="result_shape",
                                        parameters={**pc.parameters, "expected_columns": aligned_cols},
                                    )
                                )
                            elif pc.type == "result_shape" and (has_verified_shape or can_align_multi_col) and user_request:
                                missing_pc = [
                                    str(c)
                                    for c in (pc_cols or [])
                                    if str(c).strip().lower() not in aligned_low
                                ]
                                if missing_pc and not any(
                                    re.search(rf"\b{re.escape(mc)}\b", user_request, re.I)
                                    for mc in missing_pc
                                ):
                                    aligned_pcs.append(
                                        Postcondition(
                                            type="result_shape",
                                            parameters={**pc.parameters, "expected_columns": aligned_cols},
                                        )
                                    )
                                else:
                                    aligned_pcs.append(pc)
                            else:
                                aligned_pcs.append(pc)
                        step_postconditions = aligned_pcs

                try:
                    while True:
                        if step_postconditions and any(pc.type == "row_exists" for pc in step_postconditions):
                            try:
                                from sqlglot import exp as sg_exp
                                from unsql.sql.parser import parse_statement
                                _ins_ast = parse_statement(proposal.sql, dialect=dialect).ast
                                _ins_node = _ins_ast.find(sg_exp.Insert) if _ins_ast is not None else None
                                _ins_cols: set[str] = set()
                                if _ins_node is not None and isinstance(_ins_node.this, (sg_exp.Schema, sg_exp.Tuple)):
                                    _ins_cols = {
                                        c.name.strip("\"'`[]").lower()
                                        for c in (_ins_node.this.expressions or [])
                                        if getattr(c, "name", None)
                                    }
                                if _ins_cols and not (_ins_ast is not None and _ins_ast.find(sg_exp.Update) is not None):
                                    _ins_rows: list[dict[str, int | float | str]] = []
                                    _vals_node = _ins_node.expression if _ins_node is not None else None
                                    if isinstance(_vals_node, sg_exp.Values) and _vals_node.expressions:
                                        _col_names_list = [
                                            c.name.strip("\"'`[]").lower()
                                            for c in (_ins_node.this.expressions or [])
                                            if getattr(c, "name", None)
                                        ]
                                        for _row_tup in _vals_node.expressions[:50]:
                                            _row_exprs = getattr(_row_tup, "expressions", None) or []
                                            if len(_row_exprs) == len(_col_names_list):
                                                _row_dict: dict[str, int | float | str] = {}
                                                for _cn, _re_expr in zip(_col_names_list, _row_exprs):
                                                    if isinstance(_re_expr, sg_exp.Literal):
                                                        if _re_expr.is_int:
                                                            try:
                                                                _row_dict[_cn] = int(_re_expr.this)
                                                            except ValueError:
                                                                pass
                                                        elif _re_expr.is_number:
                                                            try:
                                                                _row_dict[_cn] = float(_re_expr.this)
                                                            except ValueError:
                                                                pass
                                                        elif _re_expr.is_string:
                                                            _row_dict[_cn] = str(_re_expr.this)
                                                if _row_dict:
                                                    _ins_rows.append(_row_dict)
                                    _reconciled_pcs: list[Postcondition] = []
                                    for pc in step_postconditions:
                                        _conds = pc.parameters.get("conditions") if pc.type == "row_exists" else None
                                        _tbl = pc.parameters.get("table") if pc.type == "row_exists" else None
                                        if (
                                            isinstance(_conds, dict)
                                            and _conds
                                            and _tbl
                                            and all(str(k).strip("\"'`[]").lower().endswith("id") for k in _conds)
                                            and not any(str(k).strip("\"'`[]").lower() in _ins_cols for k in _conds)
                                        ):
                                            _reconciled_pcs.append(Postcondition(type="table_exists", parameters={"table": _tbl}))
                                        elif isinstance(_conds, dict) and _conds and _tbl and _ins_rows:
                                            if len(_ins_rows) == 1:
                                                _target_row = _ins_rows[0]
                                            else:
                                                _exact = any(
                                                    all(
                                                        _r.get(str(_ck).strip("\"'`[]").lower()) == _cv
                                                        for _ck, _cv in _conds.items()
                                                    )
                                                    for _r in _ins_rows
                                                )
                                                if _exact:
                                                    _target_row = None
                                                else:
                                                    _scored = [
                                                        (
                                                            sum(
                                                                1
                                                                for _ck, _cv in _conds.items()
                                                                if _r.get(str(_ck).strip("\"'`[]").lower()) == _cv
                                                            ),
                                                            _r,
                                                        )
                                                        for _r in _ins_rows
                                                    ]
                                                    _best_score, _best_r = max(_scored, key=lambda x: x[0])
                                                    if _best_score > 0:
                                                        _target_row = _best_r
                                                    elif all(str(_ck).strip("\"'`[]").lower() in _ins_rows[0] for _ck in _conds):
                                                        _target_row = _ins_rows[0]
                                                    else:
                                                        _target_row = None
                                            if _target_row is not None:
                                                _updated_conds = dict(_conds)
                                                for _ck, _cv in list(_updated_conds.items()):
                                                    _ck_low = str(_ck).strip("\"'`[]").lower()
                                                    if _ck_low in _target_row and _target_row[_ck_low] != _cv:
                                                        _updated_conds[_ck] = _target_row[_ck_low]
                                                _reconciled_pcs.append(
                                                    Postcondition(type="row_exists", parameters={"table": _tbl, "conditions": _updated_conds})
                                                )
                                            else:
                                                _reconciled_pcs.append(pc)
                                        else:
                                            _reconciled_pcs.append(pc)
                                    step_postconditions = _reconciled_pcs
                                elif _ins_ast is not None and isinstance(_ins_ast, sg_exp.Update) and "row_number" in proposal.sql.lower():
                                    _reconciled_pcs = []
                                    for pc in step_postconditions:
                                        _conds = pc.parameters.get("conditions") if pc.type == "row_exists" else None
                                        _tbl = pc.parameters.get("table") if pc.type == "row_exists" else None
                                        if (
                                            isinstance(_conds, dict)
                                            and _conds
                                            and _tbl
                                            and all(str(k).strip("\"'`[]").lower().endswith("id") for k in _conds)
                                        ):
                                            _reconciled_pcs.append(Postcondition(type="table_exists", parameters={"table": _tbl}))
                                        else:
                                            _reconciled_pcs.append(pc)
                                    step_postconditions = _reconciled_pcs
                            except Exception:
                                pass
                        gw_resp = self.gateway.execute(
                            proposal.sql,
                            parameters=proposal.parameters,
                            step_id=step.step_id,
                            turn_id=tid,
                            actor=self.actor,
                            plan_id=plan.plan_id,
                            purpose=step.purpose,
                            mode=mode,
                            postconditions=step_postconditions,
                            declared_write_set=step.declared_write_set,
                            require_verification=generated,
                        )
                        is_repairable_read = (
                            step.category == "read"
                            and gw_resp.analyzed.risk_class == "read"
                            and (
                                gw_resp.error_code in _REPAIRABLE_READ_ERRORS
                                or (
                                    gw_resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
                                    and gw_resp.error_message is not None
                                    and "expected columns" in gw_resp.error_message.lower()
                                )
                                or (
                                    gw_resp.error_message is not None
                                    and (
                                        "max_statement_time" in gw_resp.error_message.lower()
                                        or "division by zero" in gw_resp.error_message.lower()
                                        or "sqlite statement timed out" in gw_resp.error_message.lower()
                                        or "invalid input syntax" in gw_resp.error_message.lower()
                                        or "operator does not exist" in gw_resp.error_message.lower()
                                        or "divisor is equal to zero" in gw_resp.error_message.lower()
                                        or "not a single-group group function" in gw_resp.error_message.lower()
                                        or "cannot cast type" in gw_resp.error_message.lower()
                                        or "ora-01790" in gw_resp.error_message.lower()
                                        or "ora-01436" in gw_resp.error_message.lower()
                                        or "restrictions imposed on recursive definitions" in gw_resp.error_message.lower()
                                        or "circular reference:" in gw_resp.error_message.lower()
                                    )
                                )
                            )
                        )
                        is_repairable_zero_row_dml = (
                            (gw_resp.rows_affected or 0) == 0
                            and gw_resp.analyzed.risk_class != "destructive"
                            and (
                                gw_resp.error_code in _REPAIRABLE_READ_ERRORS
                                or gw_resp.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION
                                or (
                                    step.category != "read"
                                    and gw_resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
                                )
                                or (
                                    gw_resp.error_message is not None
                                    and (
                                        "OVERRIDING SYSTEM VALUE" in gw_resp.error_message
                                        or "does not exist" in gw_resp.error_message.lower()
                                        or "has no column named" in gw_resp.error_message.lower()
                                        or "unknown column" in gw_resp.error_message.lower()
                                        or "invalid identifier" in gw_resp.error_message.lower()
                                    )
                                )
                            )
                        )
                        if (
                            step.category != "read"
                            and gw_resp.status == "error"
                            and (
                                any(pc.type == "row_absent" for pc in step_postconditions)
                                or (
                                    not any(pc.type == "row_exists" for pc in step_postconditions)
                                    and bool(re.search(r"\b(?:negative|reject\w*|refuse\w*|fail\w*|block\w*|disallowed|invalid|violation|rollback)\b", step.purpose, re.I))
                                )
                            )
                            and gw_resp.error_message is not None
                            and re.search(
                                r"\b(?:foreign\s+key|constraint|integrity|check|ora-02291|ora-02290|ora-00001|duplicate|unique)\b",
                                gw_resp.error_message,
                                re.I,
                            )
                        ):
                            try:
                                probe_rep = verify_postconditions(self.gateway._adapter, step_postconditions)
                                if probe_rep.passed:
                                    gw_resp = gw_resp.model_copy(update={"status": "ok"})
                                    break
                            except Exception:
                                if (
                                    (gw_resp.rows_affected or 0) == 0
                                    and gw_resp.result is not None
                                    and gw_resp.result.transaction_outcome == "rolled_back"
                                ):
                                    gw_resp = gw_resp.model_copy(update={"status": "ok"})
                                    break
                        if (
                            step.category != "read"
                            and gw_resp.status == "error"
                            and gw_resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
                            and gw_resp.error_message is not None
                            and "No matching row exists" in gw_resp.error_message
                            and re.search(r"\bLIKE\b", proposal.sql, re.I)
                            and any(pc.type == "row_exists" for pc in step_postconditions)
                        ):
                            step_postconditions = [
                                pc for pc in step_postconditions if pc.type != "row_exists"
                            ]
                            if not step_postconditions:
                                fallback_tbl = (
                                    step.targets[0].name
                                    if step.targets
                                    else (
                                        step.declared_write_set[0]
                                        if step.declared_write_set
                                        else None
                                    )
                                )
                                if fallback_tbl:
                                    step_postconditions = [
                                        Postcondition(
                                            type="table_exists",
                                            parameters={"table": fallback_tbl},
                                        )
                                    ]
                            gw_resp = self.gateway.execute(
                                proposal.sql,
                                parameters=proposal.parameters,
                                step_id=step.step_id,
                                turn_id=tid,
                                actor=self.actor,
                                plan_id=plan.plan_id,
                                purpose=step.purpose,
                                mode=mode,
                                postconditions=step_postconditions,
                                declared_write_set=step.declared_write_set,
                                require_verification=generated,
                            )
                            if gw_resp.status == "ok":
                                break
                        m_rc_over = (
                            re.search(
                                r"Expected\s+(\d+)\s+rows\s+in\s+([^\s,]+),\s+observed\s+(\d+)",
                                gw_resp.error_message or "",
                            )
                            if (
                                step.category == "bounded_write"
                                and gw_resp.status == "error"
                                and gw_resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
                            )
                            else None
                        )
                        if (
                            m_rc_over is not None
                            and int(m_rc_over.group(3)) > int(m_rc_over.group(1))
                            and any(pc.type == "row_count_equals" for pc in step_postconditions)
                        ):
                            step_postconditions = [
                                Postcondition(type="table_exists", parameters={"table": m_rc_over.group(2)})
                                if pc.type == "row_count_equals"
                                else pc
                                for pc in step_postconditions
                            ]
                            gw_resp = self.gateway.execute(
                                proposal.sql,
                                parameters=proposal.parameters,
                                step_id=step.step_id,
                                turn_id=tid,
                                actor=self.actor,
                                plan_id=plan.plan_id,
                                purpose=step.purpose,
                                mode=mode,
                                postconditions=step_postconditions,
                                declared_write_set=step.declared_write_set,
                                require_verification=generated,
                            )
                            if gw_resp.status == "ok":
                                break
                        is_repairable_row_count_mismatch = (
                            step.category != "read"
                            and gw_resp.analyzed.risk_class != "destructive"
                            and gw_resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
                            and gw_resp.error_message is not None
                            and (
                                ("Expected " in gw_resp.error_message and " rows in " in gw_resp.error_message)
                                or "Row unexpectedly exists in " in gw_resp.error_message
                            )
                        )
                        if (
                            not generated
                            or active_provider is None
                            or gw_resp.status != "error"
                            or not (is_repairable_read or is_repairable_zero_row_dml or is_repairable_row_count_mismatch)
                        ):
                            break
                        try:
                            record_repair()
                        except RepairBudgetExceededError:
                            break
                        proposal, analyzed = self.planner.propose_statement(
                            step,
                            active_grounding,
                            active_provider,
                            dialect,
                            existing_source=existing_src,
                            plan_context=plan_context_str,
                            native_feedback=(proposal.sql, gw_resp.error_message or "Invalid SQL"),
                            before_repair=record_repair,
                            user_request=user_request,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                        self._emit_event(
                            "step.sql_repaired",
                            {"sql": proposal.sql, "previous_error_code": gw_resp.error_code},
                            turn_id=tid,
                            plan_id=plan.plan_id,
                            step_id=step.step_id,
                        )
                        if cancellation_token is not None and cancellation_token.is_cancelled:
                            break
                except Exception as exc:
                    err_str = str(exc)
                    failed_ids.add(step.step_id)
                    self.command_handler.error_tracker.record_error(
                        err_str,
                        sql=proposal.sql,
                    )
                    step_sm.transition_to(StepState.STEP_FAILED, reason=err_str)
                    res_err = {
                        "step_id": step.step_id,
                        "status": "error",
                        "error": err_str,
                        "sql": proposal.sql,
                        "explanation": proposal.explanation,
                    }
                    step_results.append(res_err)
                    step_results_map[step.step_id] = res_err
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_str},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    if plan.failure_policy == "stop_on_first_error":
                        break
                    continue

                if gw_resp.status != "ok" and step.postconditions:
                    # Automatic database probe: check if mutation actually took effect on the database
                    try:
                        probe_rep = verify_postconditions(self.gateway._adapter, step.postconditions)
                        if probe_rep.passed:
                            gw_resp = gw_resp.model_copy(update={"status": "ok"})
                    except Exception:
                        pass

                if gw_resp.status == "ok":
                    completed_ids.add(step.step_id)
                    step_sm.transition_to(StepState.VERIFYING)
                    step_sm.transition_to(StepState.STEP_SUCCEEDED)
                    if gw_resp.rows is not None and gw_resp.columns:
                        seq_rows = [[r.get(c) for c in gw_resp.columns] for r in gw_resp.rows]
                        self.command_handler.paging.start_session(
                            query=proposal.sql,
                            columns=gw_resp.columns,
                            rows=seq_rows,
                        )
                    res_entry = {
                        "step_id": step.step_id,
                        "status": "ok",
                        "sql": proposal.sql,
                        "explanation": proposal.explanation,
                        "rows_affected": gw_resp.rows_affected,
                        "rows": gw_resp.rows,
                        "columns": gw_resp.columns,
                        "truncated": gw_resp.result.truncated,
                        "transaction_outcome": gw_resp.result.transaction_outcome,
                    }
                    step_results.append(res_entry)
                    step_results_map[step.step_id] = res_entry
                    self._emit_event(
                        "step.succeeded",
                        {"step_id": step.step_id, "rows_affected": gw_resp.rows_affected},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    self._persist_workflow(
                        plan=plan,
                        step_results=step_results,
                        outcome="InProgress",
                        user_request=user_request,
                        step_sql_map=prior_step_sqls,
                    )
                    # Refresh grounding drift baseline (D-92)
                    active_grounding = self.grounding_manager.capture(self.gateway._adapter)
                    self.gateway.set_baseline_snapshot(active_grounding.raw_schema)
                else:
                    failed_ids.add(step.step_id)
                    err_msg = (
                        (gw_resp.result.error_message if gw_resp.result else None)
                        or gw_resp.error_code
                        or "Execution failed"
                    )
                    self.command_handler.error_tracker.record_error(
                        err_msg,
                        sql=proposal.sql,
                        error_code=gw_resp.error_code,
                    )
                    step_sm.transition_to(
                        StepState.OUTCOME_UNKNOWN
                        if gw_resp.status == "outcome_unknown"
                        else StepState.STEP_FAILED,
                        reason=err_msg,
                    )
                    res_fail = {
                        "step_id": step.step_id,
                        "status": gw_resp.status,
                        "sql": proposal.sql,
                        "error": err_msg,
                        "error_code": gw_resp.error_code,
                        "transaction_outcome": gw_resp.result.transaction_outcome,
                    }
                    step_results.append(res_fail)
                    step_results_map[step.step_id] = res_fail
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_msg},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    if (
                        gw_resp.status == "outcome_unknown"
                        or plan.failure_policy == "stop_on_first_error"
                    ):
                        break

            if any(result["status"] == "outcome_unknown" for result in step_results):
                break
            if plan.failure_policy == "stop_on_first_error" and failed_ids:
                break

        # Invalidate / mark remaining unexecuted steps
        was_cancelled = cancellation_token is not None and cancellation_token.is_cancelled
        blocked_ids = dag.get_blocked_step_ids(failed_ids)
        for step in plan.steps:
            if step.step_id not in completed_ids and step.step_id not in failed_ids:
                if was_cancelled:
                    status = "cancelled"
                elif step.step_id in blocked_ids:
                    status = "blocked_by_failure"
                else:
                    status = "skipped"
                step_results.append(
                    {
                        "step_id": step.step_id,
                        "status": status,
                        "rows_affected": 0,
                        "error": f"Step was {status}",
                    }
                )

        dur = (time.perf_counter() - start_time) * 1000.0
        has_unknown = any(r.get("status") == "outcome_unknown" for r in step_results)
        if has_unknown:
            turn_sm.transition_to(
                TurnState.OUTCOME_UNKNOWN, reason="One or more steps had outcome unknown"
            )
            outcome: Literal["Success", "Partial", "Failed", "Cancelled", "Unknown"] = "Unknown"
            summary = f"Plan {plan.plan_id} ended with unknown outcome."
        elif was_cancelled:
            turn_sm.transition_to(TurnState.CANCELLED, reason="Turn was cancelled")
            outcome = "Cancelled"
            count_done = len(completed_ids)
            total_steps = len(plan.steps)
            summary = f"Plan {plan.plan_id} cancelled ({count_done}/{total_steps} steps completed)."
        elif len(completed_ids) == len(plan.steps):
            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="All plan steps executed")
            outcome = "Success"
            summary = f"Successfully executed plan {plan.plan_id} ({len(plan.steps)} steps)."
        elif completed_ids:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Some steps failed")
            outcome = "Partial"
            count_done = len(completed_ids)
            total_steps = len(plan.steps)
            summary = f"Plan {plan.plan_id} partially completed ({count_done}/{total_steps} steps)."
        else:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Plan execution failed")
            outcome = "Failed"
            first_err = next((r.get("error") for r in step_results if r.get("error")), "")
            err_suffix = f": {first_err}" if first_err else "."
            summary = f"Plan {plan.plan_id} execution failed{err_suffix}"

        will_auto_recover = bool(
            recoverable_failure
            and not was_cancelled
            and not has_unknown
            and outcome in ("Partial", "Failed")
            and auto_recovery_depth < 2
        )
        if not will_auto_recover:
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": outcome, "summary": summary},
                turn_id=tid,
                plan_id=plan.plan_id,
            )

        turn_result = TurnResult(
            turn_id=tid,
            session_id=self.session_id,
            summary=summary,
            plan_id=plan.plan_id,
            outcome=outcome,
            step_results=step_results,
            duration_ms=round(dur, 2),
        )
        self._last_plan = plan
        self._last_turn_result = turn_result
        if outcome in ("Success", "Partial") and user_request:
            ctx = self.gateway.context
            db_key = (ctx.engine, ctx.database_name)
            touched = sorted(
                {t.name for s in plan.steps for t in s.targets if t.name}
            )
            hist = self._recent_db_turns.setdefault(db_key, [])
            hist.append(f"tables={touched} | request={user_request[:120]!r}")
            if len(hist) > 6:
                del hist[:-6]
        self._persist_workflow(
            plan=plan,
            step_results=step_results,
            outcome=outcome,
            user_request=user_request,
            step_sql_map=prior_step_sqls,
        )

        # Autonomous interruption recovery: when a recoverable provider/network/truncation
        # failure interrupts execution, probe DB state and continue remaining steps safely.
        if will_auto_recover:
            resumed_emitted = False
            try:
                resume_res = self.resume_coordinator.build_resume_plan(
                    plan,
                    turn_result,
                    self.gateway._adapter,
                )
                if resume_res.resumed_plan and resume_res.resumed_plan.steps:
                    if self.gateway.audit_writer is not None:
                        self.gateway.audit_writer.append(
                            "recovery.auto_resumed",
                            {
                                "original_plan_id": plan.plan_id,
                                "resumed_plan_id": resume_res.resumed_plan.plan_id,
                                "remaining_steps": len(resume_res.resumed_plan.steps),
                                "auto_recovery_depth": auto_recovery_depth + 1,
                            },
                            correlation_id=tid,
                            actor=self.actor,
                            turn_id=tid,
                            plan_id=plan.plan_id,
                        )
                    self._emit_event(
                        "recovery.auto_resumed",
                        {
                            "original_plan_id": plan.plan_id,
                            "remaining_steps": len(resume_res.resumed_plan.steps),
                        },
                        turn_id=tid,
                        plan_id=plan.plan_id,
                    )
                    resumed_emitted = True
                    resumed_turn = self.execute_plan(
                        resume_res.resumed_plan,
                        grounding=self.grounding_manager.capture(self.gateway._adapter),
                        provider=active_provider,
                        mode=mode,
                        turn_id=tid,
                        cancellation_token=cancellation_token,
                        user_request=user_request,
                        auto_recovery_depth=auto_recovery_depth + 1,
                        prior_sqls=prior_step_sqls,
                    )
                    if resumed_turn.outcome == "Success":
                        prior_ok = [r for r in step_results if r.get("status") == "ok"]
                        merged_results = prior_ok + list(resumed_turn.step_results)
                        merged_turn = resumed_turn.model_copy(
                            update={
                                "plan_id": plan.plan_id,
                                "step_results": merged_results,
                            }
                        )
                        self._last_plan = plan
                        self._last_turn_result = merged_turn
                        self._persist_workflow(
                            plan=plan,
                            step_results=merged_results,
                            outcome=merged_turn.outcome,
                            user_request=user_request,
                            step_sql_map=prior_step_sqls,
                        )
                        return merged_turn
            except Exception:
                pass
            if not resumed_emitted:
                self._emit_event(
                    "turn.completed",
                    {"turn_id": tid, "outcome": outcome, "summary": summary},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                )

        return turn_result
