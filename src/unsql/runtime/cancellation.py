"""Cancellation at safe boundaries, driver cancellation, and honest outcomes (INV-13, D-23, D-93).

Covers:
- Safe boundary checks: before model call, before execution, between steps, during waits
- Driver cancellation (Connection.interrupt for SQLite, driver cancel for others)
- Honest outcome distinction:
  - driver_confirmed (rolled back)
  - cancel_requested on committed (committed, never falsely claiming driver cancellation)
  - outcome_unknown on severed connection or ambiguous write
- Non-automatic retry/resume semantics
"""

from __future__ import annotations

import logging
import threading
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field

from unsql.domain.contracts import ContractModel
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.base import EngineAdapter

logger = logging.getLogger(__name__)


class SafeBoundary(StrEnum):
    """Execution lifecycle checkpoints where cancellation can occur cleanly (D-93)."""

    BEFORE_ROUTING = "before_routing"
    BEFORE_GROUNDING = "before_grounding"
    BEFORE_MODEL_CALL = "before_model_call"
    BEFORE_EXECUTION = "before_execution"
    BETWEEN_STEPS = "between_steps"
    DURING_WAIT = "during_wait"


class CancellationToken:
    """Thread-safe cancellation token supporting sub-250ms interruptible waits (D-86, D-93)."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason: str | None = None

    def cancel(self, reason: str = "User requested cancellation") -> None:
        """Signal cancellation with optional reason."""
        self._reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        """Return True if cancellation was requested."""
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        """Reason why cancellation was requested."""
        return self._reason

    def wait(self, timeout: float) -> bool:
        """Wait up to timeout seconds. Return True if cancelled during wait, False if timed out."""
        return self._event.wait(timeout)


class StepCancelledError(Exception):
    """Raised when an operation or step is cancelled at a safe boundary."""

    def __init__(self, message: str, boundary: SafeBoundary | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.boundary = boundary


class ExecutionOutcomeState(ContractModel):
    """Detailed database execution outcome and cancellation state (INV-13, D-23)."""

    step_id: str
    status: Literal["ok", "error", "cancelled", "outcome_unknown"]
    transaction_outcome: Literal["committed", "rolled_back", "non_transactional", "outcome_unknown"]
    cancellation_state: Literal[
        "not_cancelled", "cancel_requested", "driver_confirmed", "outcome_unknown"
    ]
    rows_affected: int = 0
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None


class CancellationCoordinator:
    """Coordinates cancellation checks and driver interruption (INV-13, D-23, D-93)."""

    def check_safe_boundary(
        self,
        token: CancellationToken | None,
        boundary: SafeBoundary,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Check cancellation token at a designated safe boundary; raise if cancelled."""
        if token is not None and token.is_cancelled:
            reason = token.reason or "Cancellation requested"
            msg = f"Operation cancelled at safe boundary {boundary.value}: {reason}"
            logger.info(msg, extra={"context": context})
            raise StepCancelledError(msg, boundary=boundary)

    def cancel_adapter(self, adapter: EngineAdapter) -> None:
        """Signal driver cancellation on the active engine adapter (INV-13)."""
        try:
            adapter.cancel()
        except Exception as exc:
            logger.warning(f"Error invoking adapter.cancel(): {exc}")

    def classify_outcome(
        self,
        *,
        driver_interrupted: bool,
        statement_committed: bool,
        connection_severed: bool,
        step_id: str = "stp_01ARZ3NDEKTSV4RRFFQ69G5FA0",
    ) -> ExecutionOutcomeState:
        """Classify execution and cancellation state (INV-13, D-23, Exit Criterion 5)."""
        if connection_severed:
            return ExecutionOutcomeState(
                step_id=step_id,
                status="outcome_unknown",
                transaction_outcome="outcome_unknown",
                cancellation_state="outcome_unknown",
                error_message="Connection severed during in-flight write; outcome unknown",
            )
        if driver_interrupted:
            return ExecutionOutcomeState(
                step_id=step_id,
                status="cancelled",
                transaction_outcome="rolled_back",
                cancellation_state="driver_confirmed",
                error_message="Interrupted by driver; query rolled back",
            )
        if statement_committed:
            return ExecutionOutcomeState(
                step_id=step_id,
                status="ok",
                transaction_outcome="committed",
                cancellation_state="cancel_requested",
            )
        return ExecutionOutcomeState(
            step_id=step_id,
            status="cancelled",
            transaction_outcome="rolled_back",
            cancellation_state="cancel_requested",
        )

    def execute_with_cancellation(  # noqa: PLR0911, PLR0913
        self,
        adapter: EngineAdapter,
        sql: str,
        token: CancellationToken | None = None,
        *,
        params: Any = None,
        step_id: str = "stp_01ARZ3NDEKTSV4RRFFQ69G5FA0",
        is_mutation: bool = False,
    ) -> ExecutionOutcomeState:
        """Execute statement on adapter with active cancellation monitoring (INV-13, D-23)."""
        # 1. Pre-execution safe boundary check
        if token is not None and token.is_cancelled:
            return ExecutionOutcomeState(
                step_id=step_id,
                status="cancelled",
                transaction_outcome="rolled_back" if is_mutation else "non_transactional",
                cancellation_state="cancel_requested",
                error_message="Execution cancelled before start at safe boundary",
            )

        try:
            res = adapter.execute_unit(sql, params=params, step_id=step_id, raise_on_error=True)

            # Execution succeeded!
            # Did cancellation occur after execution finished?
            if token is not None and token.is_cancelled:
                # Honestly report that execution finished and committed before cancel took effect
                return ExecutionOutcomeState(
                    step_id=step_id,
                    status="ok",
                    transaction_outcome="committed" if is_mutation else "non_transactional",
                    cancellation_state="cancel_requested",  # NOT driver_confirmed!
                    rows_affected=res.rows_affected,
                    columns=res.columns,
                    rows=res.rows,
                )

            return ExecutionOutcomeState(
                step_id=step_id,
                status="ok",
                transaction_outcome="committed" if is_mutation else "non_transactional",
                cancellation_state="not_cancelled",
                rows_affected=res.rows_affected,
                columns=res.columns,
                rows=res.rows,
            )

        except EngineError as eng_err:
            low_msg = eng_err.message.lower()
            # Check for driver interrupt confirmation
            if (
                (eng_err.error_code == ErrorCode.ENGINE_CANCELLED and "max_statement_time" not in low_msg and "sqlite statement timed out" not in low_msg)
                or ("interrupted" in low_msg and "max_statement_time" not in low_msg and "sqlite statement timed out" not in low_msg)
                or (token is not None and token.is_cancelled and "interrupt" in low_msg)
            ):
                return ExecutionOutcomeState(
                    step_id=step_id,
                    status="cancelled",
                    transaction_outcome="rolled_back" if is_mutation else "non_transactional",
                    cancellation_state="driver_confirmed",
                    error_code=eng_err.error_code.value,
                    error_message=eng_err.message,
                )

            # Check for severed connection during mutation
            conn_err_terms = (
                "closed",
                "disconnected",
                "not connected",
                "reset by peer",
                "connection lost",
            )
            if is_mutation and (
                eng_err.error_code == ErrorCode.ENGINE_CONNECT_FAILED
                or any(t in low_msg for t in conn_err_terms)
            ):
                return ExecutionOutcomeState(
                    step_id=step_id,
                    status="outcome_unknown",
                    transaction_outcome="outcome_unknown",
                    cancellation_state="outcome_unknown",
                    error_code=eng_err.error_code.value,
                    error_message=eng_err.message,
                )

            return ExecutionOutcomeState(
                step_id=step_id,
                status="error",
                transaction_outcome="rolled_back" if is_mutation else "non_transactional",
                cancellation_state="not_cancelled",
                error_code=eng_err.error_code.value,
                error_message=eng_err.message,
            )

        except Exception as exc:
            low_msg = str(exc).lower()
            conn_err_terms = (
                "closed",
                "disconnected",
                "not connected",
                "reset by peer",
                "connection lost",
            )
            if is_mutation and any(t in low_msg for t in conn_err_terms):
                return ExecutionOutcomeState(
                    step_id=step_id,
                    status="outcome_unknown",
                    transaction_outcome="outcome_unknown",
                    cancellation_state="outcome_unknown",
                    error_code=ErrorCode.ENGINE_CONNECT_FAILED.value,
                    error_message=str(exc),
                )

            if "interrupted" in low_msg:
                return ExecutionOutcomeState(
                    step_id=step_id,
                    status="cancelled",
                    transaction_outcome="rolled_back" if is_mutation else "non_transactional",
                    cancellation_state="driver_confirmed",
                    error_code=ErrorCode.ENGINE_CANCELLED.value,
                    error_message=str(exc),
                )

            return ExecutionOutcomeState(
                step_id=step_id,
                status="error",
                transaction_outcome="rolled_back" if is_mutation else "non_transactional",
                cancellation_state="not_cancelled",
                error_code=ErrorCode.INTERNAL_UNEXPECTED.value,
                error_message=str(exc),
            )
