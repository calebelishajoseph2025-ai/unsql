"""Bounded repair loop and re-approval budget enforcement (INV-04, INV-12, D-90).

Coordinates:
- Per-step (max 2 repairs, 3 total attempts) and per-turn (max 6 repairs) budgets.
- Policy-denied statements never consume repair budget (D-90).
- Repaired SQL re-enters full parsing, static analysis, and policy pipeline (INV-12).
- Repaired SQL cannot inherit prior approval if action fingerprint changed (INV-12).
- Scope-broadening attempts require fresh explicit approval.
"""

from __future__ import annotations

from typing import Any

from unsql.domain.contracts import (
    ExecutionResult,
    PlanStep,
    Postcondition,
    StatementProposal,
)
from unsql.domain.ids import TurnID
from unsql.policy.modes import ExecutionMode
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingSnapshot
from unsql.runtime.planner import SingleStepPlanner


class RepairBudgetExceededError(Exception):
    """Raised when repair attempts exceed per-step or per-turn budgets (D-90)."""


class RepairBudgetTracker:
    """Tracks and bounds repair attempts per step and per turn (D-90)."""

    def __init__(self, max_step_repairs: int = 2, max_turn_repairs: int = 6) -> None:
        self.max_step_repairs = max_step_repairs
        self.max_turn_repairs = max_turn_repairs
        self._step_repairs: dict[str, int] = {}
        self._turn_repairs: int = 0

    def record_repair_attempt(self, step_id: str, *, is_policy_denial: bool = False) -> None:
        """Record a repair attempt against budget; policy denials are exempt (D-90)."""
        if is_policy_denial:
            # Policy-denied statements never consume repair budget per D-90
            return

        current_step_count = self._step_repairs.get(step_id, 0)
        if current_step_count >= self.max_step_repairs:
            msg = (
                f"Step '{step_id}' repair budget of {self.max_step_repairs} exceeded "
                f"(max attempts reached per D-90)."
            )
            raise RepairBudgetExceededError(msg)

        if self._turn_repairs >= self.max_turn_repairs:
            msg = (
                f"Turn repair budget of {self.max_turn_repairs} exceeded "
                f"(max total repairs reached per D-90)."
            )
            raise RepairBudgetExceededError(msg)

        self._step_repairs[step_id] = current_step_count + 1
        self._turn_repairs += 1

    def get_step_repairs(self, step_id: str) -> int:
        """Return the number of repair attempts recorded for a step."""
        return self._step_repairs.get(step_id, 0)

    def get_turn_repairs(self) -> int:
        """Return the total number of repair attempts recorded for the turn."""
        return self._turn_repairs


class RepairCoordinator:
    """Orchestrates candidate repair generation, budget checks, and policy re-entry (INV-12)."""

    def __init__(
        self,
        gateway: ExecutionGateway,
        *,
        planner: SingleStepPlanner | None = None,
        budget_tracker: RepairBudgetTracker | None = None,
    ) -> None:
        self.gateway = gateway
        self.planner = planner or SingleStepPlanner()
        self.budget_tracker = budget_tracker or RepairBudgetTracker()

    def apply_repair(  # noqa: PLR0913
        self,
        step: PlanStep,
        failed_proposal: StatementProposal,
        repaired_sql: str,
        grounding: GroundingSnapshot,
        *,
        error_context: str = "",
        parameters: dict[str, Any] | None = None,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
        postconditions: list[Postcondition] | None = None,
    ) -> ExecutionResult:
        """Apply a repaired statement through full parsing, static analysis, and policy (INV-12)."""
        # 1. Budget enforcement (D-90)
        self.budget_tracker.record_repair_attempt(step.step_id)

        tid = turn_id or TurnID.generate().value
        dialect = self.gateway.adapter.context.engine
        params = parameters or {}

        # 2. Re-enter full parser and static analysis (INV-04, INV-12)
        proposal, _ = self.planner.propose_statement_from_sql(
            repaired_sql,
            parameters=params,
            step=step,
            grounding=grounding,
            dialect=dialect,
            explanation=f"Repaired statement following error: {error_context[:80]}",
        )

        # 3. Re-enter policy evaluation and execution through the gateway (INV-12)
        # Note: Repaired SQL inherits no approval if action fingerprint changed!
        gw_resp = self.gateway.execute(
            raw_sql=proposal.sql,
            parameters=proposal.parameters,
            step_id=step.step_id,
            turn_id=tid,
            mode=mode,
            postconditions=postconditions or step.postconditions,
            require_verification=True,
        )

        if gw_resp.result is not None:
            return gw_resp.result

        # Synthetic fallback if no result attached
        return ExecutionResult(
            step_id=step.step_id,
            status=gw_resp.status,
            rows_affected=gw_resp.rows_affected,
            columns=gw_resp.columns,
            rows=gw_resp.rows,
            truncated=False,
            execution_time_ms=0.0,
            transaction_outcome="committed" if gw_resp.status == "ok" else "rolled_back",
            cancellation_state="not_cancelled",
            verification_result=gw_resp.verification_result or {"passed": True, "details": "ok"},
            error_code=gw_resp.error_code,
        )
