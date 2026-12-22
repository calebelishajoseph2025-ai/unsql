"""Abstract base engine adapter contract (INV-02, INV-09, INV-13).

Defines the pure engine interface that all concrete database adapters
(SQLite, PostgreSQL, MySQL, etc.) must implement. Callers interact strictly
through this contract.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Self

from unsql.domain.contracts import ConnectionContext, ExecutionResult, SchemaSnapshot
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import ExecutionTicket, verify_execution_ticket
from unsql.engines.capabilities import EngineCapabilities
from unsql.engines.execution import ExecutionLimits


@dataclass(frozen=True)
class EngineHealth:
    """Outcome of an active engine health check probe."""

    ok: bool
    latency_ms: float
    message: str = "ok"
    server_version: str | None = None


class EngineAdapter(ABC):
    """Abstract database adapter defining mandatory engine lifecycle and execution operations."""

    def __init__(
        self,
        context: ConnectionContext,
        capabilities: EngineCapabilities,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        self._context = context
        self._capabilities = capabilities
        self.enforce_tickets = enforce_tickets

    @property
    def context(self) -> ConnectionContext:
        """Return the connection configuration context."""
        return self._context

    @property
    def capabilities(self) -> EngineCapabilities:
        """Return explicit engine capabilities (INV-09)."""
        return self._capabilities

    def verify_ticket(
        self,
        ticket: ExecutionTicket | None,
        *,
        statement_fingerprint: str,
        parameter_digest: str,
    ) -> bool:
        """Verify execution ticket against active connection and digests (D-70)."""
        if ticket is None:
            return False
        return verify_execution_ticket(
            ticket,
            statement_fingerprint=statement_fingerprint,
            parameter_digest=parameter_digest,
            connection_id=self.context.connection_id,
        )

    def execute(  # noqa: PLR0913
        self,
        sql: str,
        params: Any = None,
        *,
        ticket: ExecutionTicket,
        statement_fingerprint: str,
        parameter_digest: str,
        step_id: str | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: ExecutionLimits | None = None,
    ) -> ExecutionResult:
        """Execute with mandatory ExecutionTicket validation (D-70, INV-02)."""
        if ticket is None:
            raise EngineError(
                message="Adapter execute blocked: missing ExecutionTicket (D-70, INV-02)",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if not self.verify_ticket(
            ticket,
            statement_fingerprint=statement_fingerprint,
            parameter_digest=parameter_digest,
        ):
            raise EngineError(
                message=(
                    "Adapter execute blocked: invalid, replayed, or forged "
                    "ExecutionTicket (D-70, INV-02)"
                ),
                error_code=ErrorCode.POLICY_DENIED,
            )
        return self.execute_unit(
            sql,
            params,
            step_id=step_id,
            read_only=read_only,
            timeout_ms=timeout_ms,
            raise_on_error=raise_on_error,
            limits=limits,
            ticket=ticket,
            statement_fingerprint=statement_fingerprint,
            parameter_digest=parameter_digest,
            _ticket_verified=True,
        )

    def __enter__(self) -> Self:
        self.connect()
        return self

    def __exit__(self, _exc_type: Any, _exc_val: Any, _exc_tb: Any) -> None:
        self.disconnect()

    @abstractmethod
    def connect(self) -> None:
        """Establish native database connection and execute bootstrap statements (D-77)."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close native connection and free underlying resources."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if active connection is open and responsive."""

    @abstractmethod
    def health_check(self) -> EngineHealth:
        """Issue a minimal ping query and return connection responsiveness."""

    @abstractmethod
    def introspect(self) -> SchemaSnapshot:
        """Extract complete schema snapshot and compute canonical fingerprint (D-75)."""

    @abstractmethod
    def execute_unit(  # noqa: PLR0913
        self,
        sql: str,
        params: Any = None,
        *,
        step_id: str | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: ExecutionLimits | None = None,
        ticket: ExecutionTicket | None = None,
        statement_fingerprint: str | None = None,
        parameter_digest: str | None = None,
        _ticket_verified: bool = False,
    ) -> ExecutionResult:
        """Execute a single parameterized SQL unit with duration, bounds, and outcome tracking."""

    @abstractmethod
    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start a new transaction with optional read-only or immediate locking."""

    @abstractmethod
    def commit(self) -> None:
        """Commit the current active transaction."""

    @abstractmethod
    def rollback(self) -> None:
        """Roll back the current active transaction."""

    @abstractmethod
    def create_savepoint(self, name: str) -> None:
        """Establish a named savepoint within the current transaction."""

    @abstractmethod
    def rollback_savepoint(self, name: str) -> None:
        """Roll back to a named savepoint."""

    @abstractmethod
    def release_savepoint(self, name: str) -> None:
        """Release a named savepoint."""

    @abstractmethod
    def cancel(self) -> None:
        """Asynchronously cancel an in-flight executing statement (INV-13)."""

    @abstractmethod
    def normalize_error(self, exc: Exception) -> EngineError:
        """Map driver-specific exceptions into structured EngineError taxonomy."""
