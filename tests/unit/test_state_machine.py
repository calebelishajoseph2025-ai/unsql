"""Unit and stateful property tests for Turn and Step state machines (PROMPT.md §6)."""

from __future__ import annotations

import pytest

from unsql.runtime.state_machine import (
    IllegalStateTransitionError,
    StepState,
    StepStateMachine,
    TurnState,
    TurnStateMachine,
    aggregate_turn_outcome,
)


def test_turn_happy_path() -> None:
    sm = TurnStateMachine(turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert sm.state == TurnState.RECEIVED

    sm.transition_to(TurnState.ROUTED)
    sm.transition_to(TurnState.GROUNDED)
    sm.transition_to(TurnState.PLANNED)
    sm.transition_to(TurnState.PLAN_VALIDATED)
    sm.transition_to(TurnState.STEPS_IN_PROGRESS)
    sm.transition_to(TurnState.TURN_SUCCEEDED)

    assert sm.state == TurnState.TURN_SUCCEEDED
    assert sm.is_terminal
    assert len(sm.history) == 7


def test_turn_illegal_transition_fails() -> None:
    sm = TurnStateMachine(turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    # Cannot jump straight from RECEIVED to STEPS_IN_PROGRESS
    with pytest.raises(
        IllegalStateTransitionError, match="Illegal transition from RECEIVED to STEPS_IN_PROGRESS"
    ):
        sm.transition_to(TurnState.STEPS_IN_PROGRESS)


def test_turn_transition_from_terminal_fails() -> None:
    sm = TurnStateMachine(turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    sm.transition_to(TurnState.TURN_FAILED)
    assert sm.is_terminal

    with pytest.raises(IllegalStateTransitionError, match="Cannot transition from terminal state"):
        sm.transition_to(TurnState.RECEIVED)


def test_step_happy_path_with_approval() -> None:
    sm = StepStateMachine(step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert sm.state == StepState.STEP_READY

    sm.transition_to(StepState.SQL_PROPOSED)
    sm.transition_to(StepState.SQL_ANALYZED)
    sm.transition_to(StepState.POLICY_DECIDED)
    sm.transition_to(StepState.AWAITING_APPROVAL)
    sm.transition_to(StepState.EXECUTING)
    sm.transition_to(StepState.VERIFYING)
    sm.transition_to(StepState.STEP_SUCCEEDED)

    assert sm.state == StepState.STEP_SUCCEEDED
    assert sm.is_terminal


def test_step_repair_loop() -> None:
    sm = StepStateMachine(step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    sm.transition_to(StepState.SQL_PROPOSED)
    sm.transition_to(StepState.SQL_ANALYZED)
    sm.transition_to(StepState.POLICY_DECIDED)
    sm.transition_to(StepState.EXECUTING)
    sm.transition_to(StepState.VERIFYING)

    # Verification fails -> enters REPAIRING -> re-proposes SQL
    sm.transition_to(StepState.REPAIRING)
    sm.transition_to(StepState.SQL_PROPOSED)
    sm.transition_to(StepState.SQL_ANALYZED)
    sm.transition_to(StepState.POLICY_DECIDED)
    sm.transition_to(StepState.EXECUTING)
    sm.transition_to(StepState.VERIFYING)
    sm.transition_to(StepState.STEP_SUCCEEDED)

    assert sm.state == StepState.STEP_SUCCEEDED


def test_step_illegal_transition_fails() -> None:
    sm = StepStateMachine(step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    # Cannot jump from STEP_READY to EXECUTING
    with pytest.raises(
        IllegalStateTransitionError, match="Illegal transition from STEP_READY to EXECUTING"
    ):
        sm.transition_to(StepState.EXECUTING)


def test_step_transition_from_terminal_fails() -> None:
    sm = StepStateMachine(step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    sm.transition_to(StepState.CANCELLED)
    assert sm.is_terminal

    with pytest.raises(IllegalStateTransitionError, match="Cannot transition from terminal state"):
        sm.transition_to(StepState.STEP_READY)


def test_aggregate_turn_outcomes() -> None:
    # 1. OUTCOME_UNKNOWN always wins if any step has OUTCOME_UNKNOWN
    assert (
        aggregate_turn_outcome(
            [StepState.STEP_SUCCEEDED, StepState.OUTCOME_UNKNOWN, StepState.STEP_FAILED],
            was_turn_cancelled=True,
        )
        == TurnState.OUTCOME_UNKNOWN
    )

    # 2. Cancelled wins if turn was cancelled and no OUTCOME_UNKNOWN
    assert (
        aggregate_turn_outcome(
            [StepState.STEP_SUCCEEDED, StepState.CANCELLED],
            was_turn_cancelled=True,
        )
        == TurnState.CANCELLED
    )

    # 3. All succeeded
    assert (
        aggregate_turn_outcome(
            [StepState.STEP_SUCCEEDED, StepState.STEP_SUCCEEDED],
            was_turn_cancelled=False,
        )
        == TurnState.TURN_SUCCEEDED
    )

    # 4. Partial success (some succeeded, some failed)
    assert (
        aggregate_turn_outcome(
            [StepState.STEP_SUCCEEDED, StepState.STEP_FAILED],
            was_turn_cancelled=False,
        )
        == TurnState.TURN_PARTIAL
    )

    # 5. All failed
    assert (
        aggregate_turn_outcome(
            [StepState.STEP_FAILED, StepState.STEP_FAILED],
            was_turn_cancelled=False,
        )
        == TurnState.TURN_FAILED
    )
