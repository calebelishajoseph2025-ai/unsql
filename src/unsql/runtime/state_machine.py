"""Turn and step state machine transitions and aggregation logic (PROMPT.md §6).

Turn Machine:
  RECEIVED -> ROUTED -> GROUNDED -> PLANNED -> PLAN_VALIDATED -> STEPS_IN_PROGRESS
    -> TURN_SUCCEEDED | TURN_PARTIAL | TURN_FAILED | CANCELLED | OUTCOME_UNKNOWN

Step Machine:
  STEP_READY -> SQL_PROPOSED -> SQL_ANALYZED -> POLICY_DECIDED
    -> (AWAITING_APPROVAL ->) EXECUTING -> VERIFYING
    -> STEP_SUCCEEDED | REPAIRING | STEP_FAILED | CANCELLED | OUTCOME_UNKNOWN
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from unsql.domain.errors import ErrorCode, InternalError


class TurnState(StrEnum):
    """Canonical states for a turn lifecycle."""

    RECEIVED = "RECEIVED"
    ROUTED = "ROUTED"
    GROUNDED = "GROUNDED"
    PLANNED = "PLANNED"
    PLAN_VALIDATED = "PLAN_VALIDATED"
    STEPS_IN_PROGRESS = "STEPS_IN_PROGRESS"

    # Terminal states
    TURN_SUCCEEDED = "TURN_SUCCEEDED"
    TURN_PARTIAL = "TURN_PARTIAL"
    TURN_FAILED = "TURN_FAILED"
    CANCELLED = "CANCELLED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


TURN_TERMINAL_STATES = {
    TurnState.TURN_SUCCEEDED,
    TurnState.TURN_PARTIAL,
    TurnState.TURN_FAILED,
    TurnState.CANCELLED,
    TurnState.OUTCOME_UNKNOWN,
}

TURN_TRANSITIONS: dict[TurnState, set[TurnState]] = {
    TurnState.RECEIVED: {TurnState.ROUTED, TurnState.TURN_FAILED, TurnState.CANCELLED},
    TurnState.ROUTED: {
        TurnState.GROUNDED,
        TurnState.TURN_SUCCEEDED,
        TurnState.TURN_FAILED,
        TurnState.CANCELLED,
    },
    TurnState.GROUNDED: {TurnState.PLANNED, TurnState.TURN_FAILED, TurnState.CANCELLED},
    TurnState.PLANNED: {TurnState.PLAN_VALIDATED, TurnState.TURN_FAILED, TurnState.CANCELLED},
    TurnState.PLAN_VALIDATED: {
        TurnState.STEPS_IN_PROGRESS,
        TurnState.TURN_FAILED,
        TurnState.CANCELLED,
    },
    TurnState.STEPS_IN_PROGRESS: {
        TurnState.TURN_SUCCEEDED,
        TurnState.TURN_PARTIAL,
        TurnState.TURN_FAILED,
        TurnState.CANCELLED,
        TurnState.OUTCOME_UNKNOWN,
    },
}


class StepState(StrEnum):
    """Canonical states for an individual plan step lifecycle."""

    STEP_READY = "STEP_READY"
    SQL_PROPOSED = "SQL_PROPOSED"
    SQL_ANALYZED = "SQL_ANALYZED"
    POLICY_DECIDED = "POLICY_DECIDED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    REPAIRING = "REPAIRING"

    # Terminal states
    STEP_SUCCEEDED = "STEP_SUCCEEDED"
    STEP_FAILED = "STEP_FAILED"
    CANCELLED = "CANCELLED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


STEP_TERMINAL_STATES = {
    StepState.STEP_SUCCEEDED,
    StepState.STEP_FAILED,
    StepState.CANCELLED,
    StepState.OUTCOME_UNKNOWN,
}

STEP_TRANSITIONS: dict[StepState, set[StepState]] = {
    StepState.STEP_READY: {StepState.SQL_PROPOSED, StepState.STEP_FAILED, StepState.CANCELLED},
    StepState.SQL_PROPOSED: {StepState.SQL_ANALYZED, StepState.STEP_FAILED, StepState.CANCELLED},
    StepState.SQL_ANALYZED: {StepState.POLICY_DECIDED, StepState.STEP_FAILED, StepState.CANCELLED},
    StepState.POLICY_DECIDED: {
        StepState.AWAITING_APPROVAL,
        StepState.EXECUTING,
        StepState.STEP_FAILED,
        StepState.CANCELLED,
    },
    StepState.AWAITING_APPROVAL: {StepState.EXECUTING, StepState.STEP_FAILED, StepState.CANCELLED},
    StepState.EXECUTING: {
        StepState.VERIFYING,
        StepState.STEP_FAILED,
        StepState.CANCELLED,
        StepState.OUTCOME_UNKNOWN,
    },
    StepState.VERIFYING: {
        StepState.STEP_SUCCEEDED,
        StepState.REPAIRING,
        StepState.STEP_FAILED,
        StepState.CANCELLED,
        StepState.OUTCOME_UNKNOWN,
    },
    StepState.REPAIRING: {StepState.SQL_PROPOSED, StepState.STEP_FAILED, StepState.CANCELLED},
}


class IllegalStateTransitionError(InternalError):
    """Raised when an illegal state transition is attempted."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.INTERNAL_STATE_VIOLATION,
            retryable=False,
        )


class TurnStateMachine:
    """State machine governing a turn lifecycle."""

    TERMINAL_STATES: ClassVar[set[TurnState]] = TURN_TERMINAL_STATES

    def __init__(self, turn_id: str, initial_state: TurnState = TurnState.RECEIVED) -> None:
        self.turn_id = turn_id
        self._state = initial_state
        self._history: list[tuple[TurnState, str]] = [(initial_state, "initial")]

    @property
    def state(self) -> TurnState:
        """Current state of the turn."""
        return self._state

    @property
    def is_terminal(self) -> bool:
        """Whether current state is a terminal state."""
        return self._state in self.TERMINAL_STATES

    @property
    def history(self) -> list[tuple[TurnState, str]]:
        """History of states and reason annotations."""
        return list(self._history)

    def transition_to(self, target: TurnState, reason: str = "") -> None:
        """Transition to target state or raise IllegalStateTransitionError."""
        if self.is_terminal:
            raise IllegalStateTransitionError(
                f"Cannot transition from terminal state {self._state} to {target}"
            )

        allowed = TURN_TRANSITIONS.get(self._state, set())
        if target not in allowed:
            raise IllegalStateTransitionError(f"Illegal transition from {self._state} to {target}")

        self._state = target
        self._history.append((target, reason))


class StepStateMachine:
    """State machine governing an individual plan step lifecycle."""

    TERMINAL_STATES: ClassVar[set[StepState]] = STEP_TERMINAL_STATES

    def __init__(self, step_id: str, initial_state: StepState = StepState.STEP_READY) -> None:
        self.step_id = step_id
        self._state = initial_state
        self._history: list[tuple[StepState, str]] = [(initial_state, "initial")]

    @property
    def state(self) -> StepState:
        """Current state of the step."""
        return self._state

    @property
    def is_terminal(self) -> bool:
        """Whether current state is a terminal state."""
        return self._state in self.TERMINAL_STATES

    @property
    def history(self) -> list[tuple[StepState, str]]:
        """History of states and reason annotations."""
        return list(self._history)

    def transition_to(self, target: StepState, reason: str = "") -> None:
        """Transition to target state or raise IllegalStateTransitionError."""
        if self.is_terminal:
            raise IllegalStateTransitionError(
                f"Cannot transition from terminal state {self._state} to {target}"
            )

        allowed = STEP_TRANSITIONS.get(self._state, set())
        if target not in allowed:
            raise IllegalStateTransitionError(f"Illegal transition from {self._state} to {target}")

        self._state = target
        self._history.append((target, reason))


def aggregate_turn_outcome(
    step_states: list[StepState], was_turn_cancelled: bool = False
) -> TurnState:
    """Aggregate individual step terminal states into final turn outcome.

    Precedence per PROMPT.md §6:
    1. OUTCOME_UNKNOWN if any step is OUTCOME_UNKNOWN (this always wins);
    2. CANCELLED if the turn was cancelled, even if some steps had succeeded;
    3. TURN_SUCCEEDED if every step is STEP_SUCCEEDED and verified;
    4. TURN_PARTIAL if some steps succeeded and some did not;
    5. TURN_FAILED otherwise.
    """
    if any(s == StepState.OUTCOME_UNKNOWN for s in step_states):
        return TurnState.OUTCOME_UNKNOWN

    if was_turn_cancelled:
        return TurnState.CANCELLED

    succeeded = [s for s in step_states if s == StepState.STEP_SUCCEEDED]
    if len(succeeded) == len(step_states) and len(step_states) > 0:
        return TurnState.TURN_SUCCEEDED

    if len(succeeded) > 0:
        return TurnState.TURN_PARTIAL

    return TurnState.TURN_FAILED
