"""Execution gateway, transaction lifecycle, state machine, and verification (Rank 5)."""

from __future__ import annotations

from unsql.runtime.cancellation import (
    CancellationCoordinator,
    CancellationToken,
    ExecutionOutcomeState,
    SafeBoundary,
    StepCancelledError,
)
from unsql.runtime.commands import (
    CommandHandler,
    CommandResult,
    ErrorTracker,
    PagingManager,
)
from unsql.runtime.dag import (
    PlanCycleError,
    PlanDAG,
    PlanValidationError,
    ResultReference,
    resolve_parameter_references,
    resolve_result_reference,
)
from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.plan_validator import PlanValidator
from unsql.runtime.planner import (
    RawStatementProposalPayload,
    SingleStepPlanner,
    SingleStepPlanProposal,
)
from unsql.runtime.preview import PreviewRunner
from unsql.runtime.programmable_definition import (
    DefinitionDiffInfo,
    ProgrammableDefinitionCoordinator,
    ProgrammableDefinitionRequest,
    ProgrammableDefinitionResult,
)
from unsql.runtime.programmable_execution import (
    ProgrammableExecutionCoordinator,
    ProgrammableExecutionRequest,
    ProgrammableExecutionResult,
)
from unsql.runtime.repair import (
    RepairBudgetExceededError,
    RepairBudgetTracker,
    RepairCoordinator,
)
from unsql.runtime.resume import (
    ResumeCoordinator,
    ResumePlanResult,
    StepResumeStatus,
    UnsafeResumeError,
)
from unsql.runtime.router import IntentRouter, RequestKind, RoutingDecision
from unsql.runtime.state_machine import (
    STEP_TERMINAL_STATES,
    STEP_TRANSITIONS,
    TURN_TERMINAL_STATES,
    TURN_TRANSITIONS,
    IllegalStateTransitionError,
    StepState,
    StepStateMachine,
    TurnState,
    TurnStateMachine,
    aggregate_turn_outcome,
)
from unsql.runtime.transactions import (
    TransactionCoordinator,
    UnsupportedProjectionError,
    project_schema_after_statement,
)
from unsql.runtime.verifier import (
    DerivedResultTracker,
    PostconditionFailure,
    StaleDerivedResultError,
    VerificationReport,
    verify_postconditions,
)

__all__ = [
    "STEP_TERMINAL_STATES",
    "STEP_TRANSITIONS",
    "TURN_TERMINAL_STATES",
    "TURN_TRANSITIONS",
    "CancellationCoordinator",
    "CancellationToken",
    "CommandHandler",
    "CommandResult",
    "DefinitionDiffInfo",
    "DerivedResultTracker",
    "ErrorTracker",
    "ExecutionGateway",
    "ExecutionGatewayResponse",
    "ExecutionOutcomeState",
    "GroundingManager",
    "GroundingSnapshot",
    "IllegalStateTransitionError",
    "IntentRouter",
    "PagingManager",
    "PlanCycleError",
    "PlanDAG",
    "PlanValidationError",
    "PlanValidator",
    "PostconditionFailure",
    "PreviewRunner",
    "ProgrammableDefinitionCoordinator",
    "ProgrammableDefinitionRequest",
    "ProgrammableDefinitionResult",
    "ProgrammableExecutionCoordinator",
    "ProgrammableExecutionRequest",
    "ProgrammableExecutionResult",
    "RawStatementProposalPayload",
    "RepairBudgetExceededError",
    "RepairBudgetTracker",
    "RepairCoordinator",
    "RequestKind",
    "ResultReference",
    "ResumeCoordinator",
    "ResumePlanResult",
    "RoutingDecision",
    "SafeBoundary",
    "SessionOrchestrator",
    "SingleStepPlanProposal",
    "SingleStepPlanner",
    "StaleDerivedResultError",
    "StepCancelledError",
    "StepResumeStatus",
    "StepState",
    "StepStateMachine",
    "TransactionCoordinator",
    "TurnState",
    "TurnStateMachine",
    "UnsafeResumeError",
    "UnsupportedProjectionError",
    "VerificationReport",
    "aggregate_turn_outcome",
    "project_schema_after_statement",
    "resolve_parameter_references",
    "resolve_result_reference",
    "verify_postconditions",
]
