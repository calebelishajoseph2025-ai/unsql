"""Partial execution and resume semantics (INV-04, INV-11, D-93).

Covers:
- No automatic resume without explicit command
- Explicit categorization: completed, rolled_back, skipped, failed, cancelled, outcome_unknown
- Re-evaluating postconditions of failed/unknown steps with read-only queries
- Never re-running a step whose postcondition already holds (satisfied_by_inspection)
- Allowing retry only after read-only verification confirms mutation did not take place
- Failing closed on unknown-outcome mutations without verifiable postconditions (D-93, INV-04)
- Pruning satisfied dependencies for remaining plan steps
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any

from unsql.domain.contracts import ContractModel, Plan, PlanStep, TurnResult
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.ids import PlanID
from unsql.engines.base import EngineAdapter
from unsql.runtime.verifier import verify_postconditions

logger = logging.getLogger(__name__)


class StepResumeStatus(StrEnum):
    """Resume qualification status for an individual plan step (D-93)."""

    ALREADY_COMPLETED = "already_completed"
    SATISFIED_BY_INSPECTION = "satisfied_by_inspection"
    READY_TO_RUN = "ready_to_run"
    BLOCKED_UNKNOWN = "blocked_unknown"
    BLOCKED_DEPENDENCY = "blocked_dependency"


class UnsafeResumeError(EngineError):
    """Raised when resume would violate safety invariants (INV-04, D-93)."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.POLICY_DENIED,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message=message, error_code=error_code, details=details or {})


class ResumePlanResult(ContractModel):
    """Reconstructed resume plan and step qualification statuses (D-93)."""

    original_plan_id: str
    resumed_plan: Plan | None = None
    statuses: dict[str, StepResumeStatus]
    satisfied_step_ids: list[str]


class ResumeCoordinator:
    """Coordinates plan reconstruction and read-only postcondition inspection (D-93)."""

    def inspect_prior_step(
        self,
        adapter: EngineAdapter,
        step: PlanStep,
        prior_result: dict[str, Any],
    ) -> StepResumeStatus:
        """Inspect prior step result and live database to determine resume eligibility."""
        prior_status = prior_result.get("status")

        # 1. Already completed and verified during prior turn
        if prior_status == "ok":
            return StepResumeStatus.ALREADY_COMPLETED

        # 2. Step has declared postconditions: verify live database state with read-only inspection
        if step.postconditions:
            try:
                report = verify_postconditions(adapter, step.postconditions)
                if report.passed:
                    # Postconditions already hold in live database: never re-run (D-93, INV-11)
                    return StepResumeStatus.SATISFIED_BY_INSPECTION
            except Exception as exc:
                logger.warning(f"Postcondition inspection error for step {step.step_id}: {exc}")
                if prior_status == "outcome_unknown":
                    # Cannot confirm outcome: fail closed
                    return StepResumeStatus.BLOCKED_UNKNOWN
        elif prior_status == "outcome_unknown":
            # An unknown-outcome mutation without verifiable postconditions cannot be retried (D-93)
            return StepResumeStatus.BLOCKED_UNKNOWN

        return StepResumeStatus.READY_TO_RUN

    def build_resume_plan(
        self,
        original_plan: Plan,
        prior_turn_result: TurnResult,
        adapter: EngineAdapter,
    ) -> ResumePlanResult:
        """Build a reconstructed execution plan for uncompleted steps (D-93)."""
        if prior_turn_result.outcome == "Success":
            raise ValueError(
                f"Plan {original_plan.plan_id} already successfully completed; cannot resume."
            )

        prior_results_map = {r["step_id"]: r for r in prior_turn_result.step_results}
        statuses: dict[str, StepResumeStatus] = {}

        for step in original_plan.steps:
            prior_r = prior_results_map.get(step.step_id, {"status": "skipped"})
            status = self.inspect_prior_step(adapter, step, prior_r)

            if status == StepResumeStatus.BLOCKED_UNKNOWN:
                raise UnsafeResumeError(
                    message=(
                        f"Cannot safely resume plan {original_plan.plan_id}: step {step.step_id} "
                        "ended with outcome_unknown and has no verifiable postconditions to "
                        "confirm database state (D-93, INV-04)."
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                    details={"step_id": step.step_id, "plan_id": original_plan.plan_id},
                )

            statuses[step.step_id] = status

        satisfied_step_ids = [
            sid
            for sid, s in statuses.items()
            if s in (StepResumeStatus.ALREADY_COMPLETED, StepResumeStatus.SATISFIED_BY_INSPECTION)
        ]
        satisfied_set = set(satisfied_step_ids)

        remaining_steps: list[PlanStep] = []
        for step in original_plan.steps:
            if step.step_id not in satisfied_set:
                pruned_deps = [d for d in step.dependencies if d not in satisfied_set]
                remaining_steps.append(step.model_copy(update={"dependencies": pruned_deps}))

        resumed_plan: Plan | None = None
        if remaining_steps:
            resumed_plan = Plan(
                plan_id=PlanID.generate().value,
                schema_fingerprint=original_plan.schema_fingerprint,
                assumptions=original_plan.assumptions,
                atomicity=original_plan.atomicity,
                failure_policy=original_plan.failure_policy,
                steps=remaining_steps,
            )

        return ResumePlanResult(
            original_plan_id=original_plan.plan_id,
            resumed_plan=resumed_plan,
            statuses=statuses,
            satisfied_step_ids=satisfied_step_ids,
        )
