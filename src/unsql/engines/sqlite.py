"""SQLite engine adapter implementing deterministic execution and safety controls.

Enforces INV-02, INV-09, INV-13, D-13, D-15, D-73, and D-77.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from unsql.domain.contracts import (
    ConnectionContext,
    ExecutionResult,
    SchemaSnapshot,
    VerificationResult,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import SQLITE_CAPABILITIES
from unsql.engines.execution import (
    DEFAULT_LIMITS,
    ExecutionLimits,
    format_execution_rows,
    unique_column_names,
)
from unsql.engines.introspection import introspect_sqlite

_IDENTIFIER_PATTERN = re.compile(r"^[a-zA-Z0-9_]+$")

# Bootstrap statements are constant and never derived from input (D-77, D-130)
BOOTSTRAP_STATEMENTS: tuple[str, ...] = (
    "PRAGMA foreign_keys = ON;",
    "PRAGMA busy_timeout = 5000;",
)
BOOTSTRAP_READONLY_STATEMENTS: tuple[str, ...] = (
    "PRAGMA foreign_keys = ON;",
    "PRAGMA busy_timeout = 5000;",
    "PRAGMA query_only = ON;",
)


class SqliteEngineAdapter(EngineAdapter):
    """Engine adapter for SQLite using standard library sqlite3."""

    def __init__(self, context: ConnectionContext, *, enforce_tickets: bool = False) -> None:
        super().__init__(context, SQLITE_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._conn: sqlite3.Connection | None = None
        self._in_transaction: bool = False
        self._savepoint_stack: list[str] = []

    @property
    def raw_connection(self) -> sqlite3.Connection | None:
        """Access underlying sqlite3 connection for introspection or testing."""
        return self._conn

    def _build_connection_target(self) -> tuple[str, bool]:
        """Resolve database path or URI and determine uri flag."""
        db_name = self.context.database_name.strip()
        if not db_name or db_name == ":memory:":
            if self.context.read_only:
                # In-memory read-only database
                return "file::memory:?mode=ro&cache=shared", True
            return ":memory:", False

        if db_name.startswith("file:"):
            parsed = urlparse(db_name)
            params = dict(parse_qsl(parsed.query))
            if self.context.read_only:
                params["mode"] = "ro"
            new_query = urlencode(params)
            new_url = urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    new_query,
                    parsed.fragment,
                )
            )
            return new_url, True

        if self.context.read_only:
            # Convert normal path to URI to enforce mode=ro at the VFS level
            normalized_path = db_name.replace("\\", "/")
            return f"file:{normalized_path}?mode=ro", True

        return db_name, False

    def connect(self) -> None:
        """Establish connection with bootstrap PRAGMAs and safety configuration."""
        if self._conn is not None:
            return

        target, is_uri = self._build_connection_target()
        try:
            conn = sqlite3.connect(
                target,
                uri=is_uri,
                isolation_level=None,  # Manual transaction management (D-73)
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row

            cursor = conn.cursor()
            statements = (
                BOOTSTRAP_READONLY_STATEMENTS if self.context.read_only else BOOTSTRAP_STATEMENTS
            )
            for stmt in statements:
                cursor.execute(stmt)
            cursor.close()
            self._conn = conn
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    def disconnect(self) -> None:
        """Close connection and reset transaction state."""
        if getattr(self, "_conn", None) is not None and self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None
            self._in_transaction = False
            self._savepoint_stack.clear()

    def __del__(self) -> None:
        """Ensure connection is closed on garbage collection."""
        with contextlib.suppress(Exception):
            self.disconnect()

    def is_connected(self) -> bool:
        """Return True if connection is established."""
        return self._conn is not None

    def health_check(self) -> EngineHealth:
        """Check connection health and responsiveness."""
        if self._conn is None:
            return EngineHealth(
                ok=False,
                latency_ms=0.0,
                server_version=sqlite3.sqlite_version,
                message="Not connected",
            )
        start = time.perf_counter()
        try:
            cursor = self._conn.cursor()
            cursor.execute("SELECT 1;")
            cursor.fetchone()
            cursor.close()
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                server_version=sqlite3.sqlite_version,
                message="ok",
            )
        except Exception as exc:
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=False,
                latency_ms=round(latency, 2),
                server_version=sqlite3.sqlite_version,
                message=str(exc),
            )

    def introspect(self) -> SchemaSnapshot:
        """Extract schema snapshot."""
        if self._conn is None:
            raise EngineError(
                message="Cannot introspect disconnected database",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        return introspect_sqlite(self)

    def begin(self, *, read_only: bool = False, immediate: bool = True) -> None:
        """Begin an explicit transaction.

        Uses BEGIN IMMEDIATE by default for non-read-only sessions to prevent
        lock-upgrade deadlocks.
        """
        if self._conn is None:
            raise EngineError(
                message="Cannot begin transaction: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if self._in_transaction:
            raise EngineError(
                message="Transaction already active",
                error_code=ErrorCode.INTERNAL_STATE_VIOLATION,
            )

        is_ro = read_only or self.context.read_only
        cmd = "BEGIN;" if (is_ro or not immediate) else "BEGIN IMMEDIATE;"
        try:
            self._conn.execute(cmd)
            self._in_transaction = True
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    @property
    def in_transaction(self) -> bool:
        """Return True if a transaction is currently in flight."""
        return self._in_transaction

    @property
    def is_in_transaction(self) -> bool:
        """Return True if a transaction is currently in flight."""
        return self._in_transaction

    def commit(self) -> None:
        """Commit the active transaction."""
        if self._conn is None:
            raise EngineError(
                message="Cannot commit: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if not self._in_transaction:
            raise EngineError(
                message="Cannot commit: no active transaction",
                error_code=ErrorCode.INTERNAL_STATE_VIOLATION,
            )
        try:
            self._conn.execute("COMMIT;")
            self._in_transaction = False
            self._savepoint_stack.clear()
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    def rollback(self) -> None:
        """Roll back the active transaction."""
        if self._conn is None:
            raise EngineError(
                message="Cannot rollback: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if not self._in_transaction:
            return
        try:
            self._conn.execute("ROLLBACK;")
        except Exception as exc:
            raise self.normalize_error(exc) from exc
        finally:
            self._in_transaction = False
            self._savepoint_stack.clear()

    begin_transaction = begin
    commit_transaction = commit
    rollback_transaction = rollback

    def create_savepoint(self, name: str) -> None:
        """Create a named savepoint within active transaction."""
        if self._conn is None:
            raise EngineError(
                message="Cannot create savepoint: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if not _IDENTIFIER_PATTERN.match(name):
            raise EngineError(
                message=f"Invalid savepoint identifier: {name!r}",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
            )
        try:
            self._conn.execute(f"SAVEPOINT {name};")
            self._savepoint_stack.append(name)
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    def rollback_savepoint(self, name: str) -> None:
        """Roll back to a named savepoint."""
        if self._conn is None:
            raise EngineError(
                message="Cannot rollback savepoint: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if not _IDENTIFIER_PATTERN.match(name):
            raise EngineError(
                message=f"Invalid savepoint identifier: {name!r}",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
            )
        try:
            self._conn.execute(f"ROLLBACK TO SAVEPOINT {name};")
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    def release_savepoint(self, name: str) -> None:
        """Release a named savepoint."""
        if self._conn is None:
            raise EngineError(
                message="Cannot release savepoint: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        if not _IDENTIFIER_PATTERN.match(name):
            raise EngineError(
                message=f"Invalid savepoint identifier: {name!r}",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
            )
        try:
            self._conn.execute(f"RELEASE SAVEPOINT {name};")
            if name in self._savepoint_stack:
                self._savepoint_stack.remove(name)
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    def explain(
        self,
        sql: str,
        params: Any = None,
        *,
        format_json: bool = False,
        analyze: bool = False,
    ) -> list[str]:
        """Execute SQLite EXPLAIN QUERY PLAN (INV-09)."""
        if self._conn is None:
            self.connect()
        if self._conn is None:
            msg = "Sqlite connection is not initialized"
            raise RuntimeError(msg)
        cur = self._conn.cursor()
        cur.execute(f"EXPLAIN QUERY PLAN {sql}", params or ())
        rows = cur.fetchall()
        return [f"{r[0]}|{r[1]}|{r[2]}|{r[3]}" for r in rows]

    def cancel(self) -> None:
        """Interrupt active query execution via SQLite interrupt API (INV-13)."""
        if self._conn is not None:
            self._conn.interrupt()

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
        """Execute a parameterized SQL statement with bounds and outcome tracking."""
        if self._conn is None:
            err = EngineError(
                message="Cannot execute statement: not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
            if raise_on_error:
                raise err
            return ExecutionResult(
                step_id=step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV",
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=0.0,
                transaction_outcome="outcome_unknown",
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details="Not connected"),
                error_code=err.error_code.value,
                error_message=err.message,
            )

        if self.enforce_tickets and not _ticket_verified:
            if ticket is None:
                raise EngineError(
                    message=(
                        "Direct adapter execution blocked: missing ExecutionTicket (D-70, INV-02)"
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                )
            sf = statement_fingerprint or ticket.statement_fingerprint
            pd = parameter_digest or ticket.parameter_digest
            if not self.verify_ticket(ticket, statement_fingerprint=sf, parameter_digest=pd):
                raise EngineError(
                    message=(
                        "Direct adapter execution blocked: invalid, replayed, or forged "
                        "ExecutionTicket (D-70, INV-02)"
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                )

        sid = step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"
        start_time = time.perf_counter()
        if isinstance(params, dict):
            from decimal import Decimal  # noqa: PLC0415

            normalized_params: Any = {
                k: float(v) if isinstance(v, Decimal) else v
                for k, v in params.items()
                if not k.startswith("_source_")
            }
        else:
            normalized_params = params if params is not None else ()

        restore_query_only = False
        timed_out = False
        deadline = start_time + timeout_ms / 1000 if timeout_ms is not None else None

        def check_deadline() -> int:
            nonlocal timed_out
            timed_out = deadline is not None and time.perf_counter() >= deadline
            return int(timed_out)

        if deadline is not None:
            self._conn.set_progress_handler(check_deadline, 1000)
        try:
            with contextlib.closing(self._conn.cursor()) as cursor:
                if read_only:
                    cursor.execute("PRAGMA query_only")
                    if not cursor.fetchone()[0]:
                        cursor.execute("PRAGMA query_only = ON")
                        restore_query_only = True

                cursor.execute(sql, normalized_params)
                columns = unique_column_names([d[0] for d in cursor.description or ()])
                rows_data: list[dict[str, Any]] = []
                truncated = False

                if cursor.description:
                    max_rows = (limits or DEFAULT_LIMITS).max_rows if read_only else None
                    raw_rows = (
                        cursor.fetchmany(max_rows + 1) if max_rows is not None else cursor.fetchall()
                    )
                    rows_data, truncated, _withheld = format_execution_rows(
                        columns, raw_rows, limits=limits
                    )
                rows_affected = max(cursor.rowcount, 0)
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0

            tx_outcome = (
                "non_transactional"
                if read_only
                else "outcome_unknown" if self._in_transaction else "committed"
            )

            return ExecutionResult(
                step_id=sid,
                status="ok",
                rows_affected=rows_affected,
                columns=columns,
                rows=rows_data,
                truncated=truncated,
                execution_time_ms=round(elapsed_ms, 2),
                transaction_outcome=tx_outcome,  # type: ignore[arg-type]
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="Execution ok"),
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            norm_err = (
                EngineError("SQLite statement timed out", error_code=ErrorCode.ENGINE_TIMEOUT)
                if timed_out
                else self.normalize_error(exc)
            )
            if raise_on_error:
                raise norm_err from exc

            tx_outcome = "rolled_back" if not self._in_transaction else "outcome_unknown"
            return ExecutionResult(
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=round(elapsed_ms, 2),
                transaction_outcome=tx_outcome,  # type: ignore[arg-type]
                cancellation_state=(
                    "driver_confirmed"
                    if norm_err.error_code == ErrorCode.ENGINE_CANCELLED
                    else "not_cancelled"
                ),
                verification_result=VerificationResult(passed=False, details=norm_err.message),
                error_code=norm_err.error_code.value,
                error_message=norm_err.message,
            )
        finally:
            if deadline is not None:
                self._conn.set_progress_handler(None, 0)
            if restore_query_only:
                self._conn.execute("PRAGMA query_only = OFF").close()

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map native SQLite exceptions to structured EngineError codes (D-13)."""
        msg = str(exc)
        native_code = getattr(exc, "sqlite_errorcode", None)
        native_name = getattr(exc, "sqlite_errorname", None)

        code = self._classify_sqlite_error(exc, msg)
        return EngineError(
            message=msg,
            error_code=code,
            native_code=native_code,
            native_message=native_name or msg,
        )

    @staticmethod
    def _classify_sqlite_error(exc: Exception, msg: str) -> ErrorCode:  # noqa: PLR0911
        """Classify SQLite exception type and message into ErrorCode."""
        if isinstance(exc, sqlite3.IntegrityError):
            return ErrorCode.ENGINE_CONSTRAINT_VIOLATION

        if isinstance(exc, sqlite3.OperationalError):
            low = msg.lower()
            if "database is locked" in low or "busy" in low:
                return ErrorCode.ENGINE_LOCK_TIMEOUT
            syntax_terms = (
                "syntax error",
                "incomplete input",
                "unrecognized token",
                "multiple recursive references",
                "circular reference",
                "recursive aggregate queries not supported",
            )
            if any(term in low for term in syntax_terms):
                return ErrorCode.ANALYSIS_UNPARSEABLE
            if "no such table" in low or "no such column" in low or "ambiguous column name" in low:
                return ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
            if "already exists" in low:
                return ErrorCode.INTERNAL_STATE_VIOLATION
            ro_terms = ("readonly", "query_only", "attempt to write a readonly database")
            if any(term in low for term in ro_terms):
                return ErrorCode.POLICY_DENIED
            if "interrupted" in low:
                return ErrorCode.ENGINE_CANCELLED

        if isinstance(exc, sqlite3.ProgrammingError):
            if "closed" in msg.lower():
                return ErrorCode.ENGINE_CONNECT_FAILED
            return ErrorCode.VALIDATION_PARAMETER_MISMATCH

        return ErrorCode.INTERNAL_UNEXPECTED
