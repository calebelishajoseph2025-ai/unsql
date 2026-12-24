"""DuckDB engine adapter implementation (Phase 24, D-165, D-167).

Implements:
- Embedded, single-file relational database engine using the official `duckdb` package.
- Mandatory security lockdown: `enable_external_access=false` and `lock_configuration=true`.
- Database-native read-only enforcement via read-only file open (`read_only=True`).
- Capability truth: transactional DDL rollback supported, savepoints unsupported.
- Single-writer file concurrency locking.
- Full catalog introspection using `duckdb_tables()`, `duckdb_columns()`, `duckdb_constraints()`,
  `duckdb_views()`, and `duckdb_indexes()` with deterministic SHA-256 fingerprinting.
"""

# ruff: noqa: S608, PLR0911

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    VerificationResult,
    ViewMetadata,
)
from unsql.domain.errors import (
    ConfigurationError,
    EngineError,
    ErrorCode,
    PolicyError,
)
from unsql.domain.ids import ConnectionID, StepID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import DUCKDB_CAPABILITIES
from unsql.engines.execution import ExecutionLimits

logger = logging.getLogger(__name__)

try:
    import duckdb

    DUCKDB_AVAILABLE = True
except ImportError:
    duckdb = None  # type: ignore[assignment]
    DUCKDB_AVAILABLE = False

_NAMED_PARAM_REGEX = re.compile(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)")


@dataclass(frozen=True)
class DuckDBDiagnostics:
    """DuckDB driver diagnostics."""

    driver_available: bool
    driver_name: str
    driver_version: str | None
    client_library: str
    healthy: bool = True
    notes: list[str] = field(default_factory=list)


def diagnose_duckdb_driver() -> DuckDBDiagnostics:
    """Inspect local Python environment for DuckDB driver support."""
    if not DUCKDB_AVAILABLE:
        return DuckDBDiagnostics(
            driver_available=False,
            healthy=False,
            driver_name="duckdb",
            driver_version=None,
            client_library="none",
            notes=["DuckDB python package not installed; install with 'uv add duckdb'."],
        )
    return DuckDBDiagnostics(
        driver_available=True,
        healthy=True,
        driver_name="duckdb",
        driver_version=getattr(duckdb, "__version__", "unknown"),
        client_library=f"duckdb-{getattr(duckdb, '__version__', 'unknown')}",
        notes=["DuckDB driver available with locked configuration and external access disabled."],
    )


@dataclass(frozen=True)
class DuckDBConnectionConfig:
    """Connection configuration for DuckDB embedded databases."""

    database: str
    read_only: bool = False
    config: dict[str, Any] = field(
        default_factory=lambda: {
            "enable_external_access": False,
            "lock_configuration": True,
        }
    )

    def to_connection_context(
        self,
        *,
        connection_id: str | None = None,
        policy_set_id: str = "pol_default",
    ) -> ConnectionContext:
        """Create a ConnectionContext from this configuration."""
        cid = connection_id or ConnectionID.generate().value
        caps = ConnectionCapabilities(
            transactional_ddl=DUCKDB_CAPABILITIES.ddl_transactions,
            savepoints=DUCKDB_CAPABILITIES.savepoints,
            cancellation=DUCKDB_CAPABILITIES.cancellation,
            preview_rollback_safe=DUCKDB_CAPABILITIES.preview_rollback_safe,
            write_observation=DUCKDB_CAPABILITIES.write_observation,
        )
        return ConnectionContext(
            connection_id=cid,
            engine="duckdb",
            server_version=getattr(duckdb, "__version__", "2.0.0") if DUCKDB_AVAILABLE else "2.0.0",
            database_name=self.database,
            schema_name="main",
            role_name="embedded",
            read_only=self.read_only,
            policy_set_id=policy_set_id,
            capabilities=caps,
            secret_references={},
        )


def parse_duckdb_dsn(dsn: str, *, read_only: bool = False) -> DuckDBConnectionConfig:
    """Parse DuckDB DSN or file path into DuckDBConnectionConfig.

    Supported formats:
    - duckdb:///:memory:
    - duckdb:///path/to/database.duckdb
    - duckdb://path/to/database.duckdb
    - /path/to/database.duckdb or C:\\path\\to\\database.duckdb
    - :memory:
    """
    cleaned = dsn.strip()
    is_ro = read_only

    if cleaned.lower().startswith("duckdb://"):
        remainder = cleaned[len("duckdb://") :]
        if remainder.startswith("/"):
            remainder = remainder[1:]
        # Check query parameters
        if "?" in remainder:
            path_part, query_part = remainder.split("?", 1)
            params = urllib.parse.parse_qs(query_part)
            if "read_only" in params and params["read_only"][0].lower() in ("true", "1", "yes"):
                is_ro = True
            db_target = path_part
        else:
            db_target = remainder
    else:
        db_target = cleaned

    if not db_target or db_target == ":memory:":
        db_target = ":memory:"

    return DuckDBConnectionConfig(
        database=db_target,
        read_only=is_ro,
        config={
            "enable_external_access": False,
            "lock_configuration": True,
        },
    )


def _translate_named_to_positional(sql: str, params: dict[str, Any]) -> tuple[str, list[Any]]:
    """Translate named SQL parameters (:param) to positional (?) and extract ordered values."""
    param_list: list[Any] = []

    def replacer(match: re.Match[str]) -> str:
        param_name = match.group(1)
        if param_name in params:
            param_list.append(params[param_name])
            return "?"
        return match.group(0)

    translated_sql = _NAMED_PARAM_REGEX.sub(replacer, sql)
    return translated_sql, param_list


class DuckDBEngineAdapter(EngineAdapter):
    """Engine adapter for DuckDB embedded databases (Phase 24, D-165, D-167)."""

    def __init__(
        self,
        context: ConnectionContext,
        config: DuckDBConnectionConfig | None = None,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, DUCKDB_CAPABILITIES, enforce_tickets=enforce_tickets)
        if config is not None:
            self.config = config
        else:
            self.config = parse_duckdb_dsn(
                context.database_name,
                read_only=context.read_only,
            )
        self._conn: Any | None = None
        self._in_transaction: bool = False

    @property
    def raw_connection(self) -> Any | None:
        """Access underlying duckdb connection handle."""
        return self._conn

    def connect(self) -> None:
        """Connect to DuckDB database with mandatory locked security configuration."""
        if self._conn is not None:
            return

        if not DUCKDB_AVAILABLE:
            raise ConfigurationError(
                message="DuckDB Python driver is not installed. Install with 'uv add duckdb'.",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        try:
            effective_ro = self.config.read_only or self.context.read_only
            # In DuckDB, :memory: databases cannot be opened read-only
            if self.config.database == ":memory:":
                effective_ro = False

            conn_config = dict(self.config.config)
            # Enforce security baseline
            conn_config["enable_external_access"] = False
            conn_config["lock_configuration"] = True

            self._conn = duckdb.connect(
                database=self.config.database,
                read_only=effective_ro,
                config=conn_config,
            )
            self._in_transaction = False
        except Exception as exc:
            err_msg = str(exc)
            if (
                "The process cannot access the file because it is being used by another process"
                in err_msg
                or "Could not set lock" in err_msg
            ):
                raise EngineError(
                    message=f"DuckDB database file is exclusively locked by another process: {exc}",
                    error_code=ErrorCode.ENGINE_TIMEOUT,
                ) from exc
            raise EngineError(
                message=f"Failed to connect to DuckDB: {exc}",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            ) from exc

    def disconnect(self) -> None:
        """Close connection and release database locks."""
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None
            self._in_transaction = False

    def is_connected(self) -> bool:
        """Return True if connection is active."""
        return self._conn is not None

    def health_check(self) -> EngineHealth:
        """Check connection health and responsiveness."""
        if self._conn is None:
            return EngineHealth(
                ok=False,
                latency_ms=0.0,
                server_version=getattr(duckdb, "__version__", None) if DUCKDB_AVAILABLE else None,
                message="Not connected",
            )
        start = time.perf_counter()
        try:
            self._conn.execute("SELECT 1;").fetchone()
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                server_version=getattr(duckdb, "__version__", "2.0.0"),
                message="ok",
            )
        except Exception as exc:
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=False,
                latency_ms=round(latency, 2),
                server_version=getattr(duckdb, "__version__", None),
                message=str(exc),
            )

    def begin(self, *, read_only: bool = False, immediate: bool = True) -> None:
        """Begin an explicit multi-statement transaction."""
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
        try:
            self._conn.execute("BEGIN TRANSACTION;")
            self._in_transaction = True
        except Exception as exc:
            raise self.normalize_error(exc) from exc

    @property
    def in_transaction(self) -> bool:
        """Return True if transaction is active."""
        return self._in_transaction

    @property
    def is_in_transaction(self) -> bool:
        """Return True if transaction is active."""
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

    begin_transaction = begin
    commit_transaction = commit
    rollback_transaction = rollback

    def create_savepoint(self, name: str) -> None:
        """Savepoints are unsupported in DuckDB (D-165)."""
        raise PolicyError(
            "DuckDB does not support savepoints or nested transactions.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def rollback_savepoint(self, name: str) -> None:
        """Savepoints are unsupported in DuckDB (D-165)."""
        raise PolicyError(
            "DuckDB does not support savepoints or nested transactions.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def release_savepoint(self, name: str) -> None:
        """Savepoints are unsupported in DuckDB (D-165)."""
        raise PolicyError(
            "DuckDB does not support savepoints or nested transactions.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    savepoint = create_savepoint
    rollback_to_savepoint = rollback_savepoint

    def execute_unit(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        sql: str,
        params: Any = None,
        *,
        parameters: Any = None,
        step_id: str | StepID | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: ExecutionLimits | None = None,
        ticket: ExecutionTicket | None = None,
        statement_fingerprint: str | None = None,
        parameter_digest: str | None = None,
        _ticket_verified: bool = False,
        **kwargs: Any,
    ) -> ExecutionResult:
        """Execute a single statement or unit of work on DuckDB."""
        if isinstance(step_id, StepID):
            sid = step_id.value
        elif isinstance(step_id, str):
            sid = step_id
        else:
            sid = StepID.generate().value

        if self.enforce_tickets and not _ticket_verified:
            if ticket is None:
                raise PolicyError(
                    message="Execution ticket required",
                    error_code=ErrorCode.POLICY_DENIED,
                )
            sf = statement_fingerprint or ticket.statement_fingerprint
            pd = parameter_digest or ticket.parameter_digest
            if not self.verify_ticket(ticket, statement_fingerprint=sf, parameter_digest=pd):
                raise PolicyError(
                    message="Invalid execution ticket",
                    error_code=ErrorCode.POLICY_DENIED,
                )

        if self._conn is None:
            self.connect()

        # Check native read-only enforcement
        is_ro = read_only or self.context.read_only or self.config.read_only
        if is_ro and not self._is_read_query(sql):
            err = PolicyError(
                "Cannot execute modifying statement on DuckDB in read-only mode.",
                error_code=ErrorCode.POLICY_DENIED,
            )
            if raise_on_error:
                raise err
            return ExecutionResult(
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                error_code=ErrorCode.POLICY_DENIED,
                error_message=str(err),
                execution_time_ms=0.0,
                transaction_outcome="rolled_back"
                if not self._in_transaction
                else "outcome_unknown",
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(err)),
            )

        start_time = time.perf_counter()
        bound_sql = sql
        effective_params = params if params is not None else parameters
        bound_params: list[Any] | dict[str, Any] | None = None

        if effective_params:
            if isinstance(effective_params, dict):
                bound_sql, bound_params = _translate_named_to_positional(sql, effective_params)
            else:
                bound_params = list(effective_params)

        try:
            if bound_params is not None:
                cursor = self._conn.execute(bound_sql, bound_params)
            else:
                cursor = self._conn.execute(bound_sql)

            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

            description = cursor.description
            col_names = [d[0] for d in description] if description else []

            max_rows = limits.max_rows if limits else 1000
            rows: list[dict[str, Any]] = []

            if description:
                fetched_rows = cursor.fetchmany(max_rows + 1)
                for raw_row in fetched_rows[:max_rows]:
                    row_dict = {}
                    for idx, col_name in enumerate(col_names):
                        val = raw_row[idx]
                        row_dict[col_name] = val
                    rows.append(row_dict)
                rows_affected = len(rows)
            else:
                rows_affected = (
                    cursor.rowcount if hasattr(cursor, "rowcount") and cursor.rowcount >= 0 else 0
                )

            tx_outcome = "committed" if not self._in_transaction else "outcome_unknown"

            return ExecutionResult(
                step_id=sid,
                status="ok",
                rows_affected=rows_affected,
                columns=col_names,
                rows=rows,
                truncated=False,
                execution_time_ms=elapsed_ms,
                transaction_outcome=tx_outcome,
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="Execution ok"),
            )

        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            norm_err = self.normalize_error(exc)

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
                error_code=norm_err.error_code,
                error_message=norm_err.message,
                execution_time_ms=elapsed_ms,
                transaction_outcome=tx_outcome,
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details=norm_err.message),
            )

    def _is_read_query(self, sql: str) -> bool:
        """Identify if SQL query is purely a read operation."""
        cleaned = sql.strip().upper()
        # Strip comments
        while cleaned.startswith("--") or cleaned.startswith("/*"):
            if cleaned.startswith("--"):
                cleaned = cleaned.split("\n", 1)[1].strip() if "\n" in cleaned else ""
            elif cleaned.startswith("/*"):
                cleaned = cleaned.split("*/", 1)[1].strip() if "*/" in cleaned else ""

        for prefix in ("SELECT", "WITH", "EXPLAIN", "DESCRIBE", "SHOW", "PRAGMA TABLE_INFO"):
            if cleaned.startswith(prefix):
                return True
        return False

    def introspect(self, schema: str | None = None) -> SchemaSnapshot:
        """Perform catalog introspection on DuckDB with SHA-256 fingerprinting."""
        if self._conn is None:
            self.connect()

        target_schema = schema or "main"

        # 1. Fetch tables
        table_rows = self._conn.execute(
            "SELECT table_name FROM duckdb_tables() "
            "WHERE schema_name = ? AND NOT internal "
            "ORDER BY table_name;",
            (target_schema,),
        ).fetchall()
        table_names = [r[0] for r in table_rows]

        # 2. Fetch columns
        col_rows = self._conn.execute(
            "SELECT table_name, column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = ? "
            "ORDER BY table_name, ordinal_position;",
            (target_schema,),
        ).fetchall()

        table_columns_map: dict[str, list[TableColumn]] = {}
        for tname, cname, dtype, is_null, cdef in col_rows:
            table_columns_map.setdefault(tname, []).append(
                TableColumn(
                    name=cname,
                    data_type=dtype,
                    nullable=(is_null == "YES"),
                    default_value=cdef,
                    sensitive=False,
                )
            )

        # 3. Fetch constraints (primary keys, foreign keys)
        constraints_map: dict[str, list[TableConstraint]] = {}
        with contextlib.suppress(Exception):
            constraint_rows = self._conn.execute(
                "SELECT table_name, constraint_type, constraint_column_names "
                "FROM duckdb_constraints() WHERE schema_name = ?;",
                (target_schema,),
            ).fetchall()
            for tname, ctype, cols in constraint_rows:
                if cols:
                    c_type_str = (
                        "primary_key"
                        if ctype == "PRIMARY KEY"
                        else ("unique" if ctype == "UNIQUE" else "check")
                    )
                    constraints_map.setdefault(tname, []).append(
                        TableConstraint(
                            name=f"{tname}_{ctype.lower().replace(' ', '_')}",
                            type=c_type_str,
                            columns=list(cols),
                        )
                    )

        # 4. Fetch indexes
        indexes_map: dict[str, list[TableIndex]] = {}
        with contextlib.suppress(Exception):
            index_rows = self._conn.execute(
                "SELECT table_name, index_name, is_unique "
                "FROM duckdb_indexes() WHERE schema_name = ? ORDER BY table_name, index_name;",
                (target_schema,),
            ).fetchall()
            for tname, iname, is_uniq in index_rows:
                indexes_map.setdefault(tname, []).append(
                    TableIndex(
                        name=iname,
                        columns=[],
                        unique=bool(is_uniq),
                        partial=False,
                    )
                )

        table_specs: list[TableMetadata] = []
        for tname in table_names:
            cols = table_columns_map.get(tname, [])
            constrs = constraints_map.get(tname, [])
            idxs = indexes_map.get(tname, [])
            col_sig = ",".join(f"{c.name}:{c.data_type}:{c.nullable}" for c in cols)
            c_sig = ",".join(f"{c.name}:{c.type}:{c.columns}" for c in constrs)
            t_str = f"TABLE:{tname}:{col_sig}:{c_sig}"
            t_fp = hashlib.sha256(t_str.encode()).hexdigest()
            table_specs.append(
                TableMetadata(
                    name=tname,
                    columns=cols,
                    constraints=constrs,
                    indexes=idxs,
                    object_fingerprint=t_fp,
                    row_level_security=False,
                )
            )

        # 5. Fetch views
        view_specs: list[ViewMetadata] = []
        with contextlib.suppress(Exception):
            view_rows = self._conn.execute(
                "SELECT view_name FROM duckdb_views() "
                "WHERE schema_name = ? AND NOT internal "
                "ORDER BY view_name;",
                (target_schema,),
            ).fetchall()
            for (vname,) in view_rows:
                v_cols = table_columns_map.get(vname, [])
                v_fp = hashlib.sha256(f"VIEW:{vname}".encode()).hexdigest()
                view_specs.append(
                    ViewMetadata(
                        name=vname,
                        columns=v_cols,
                        object_fingerprint=v_fp,
                    )
                )

        # 6. Deterministic composite fingerprint
        sig_parts = [
            f"{self.context.connection_id}:{target_schema}:",
            "tables:" + ";".join(f"{t.name}:{t.object_fingerprint}" for t in table_specs),
            "views:" + ";".join(f"{v.name}:{v.object_fingerprint}" for v in view_specs),
        ]
        composite_fp = hashlib.sha256("|".join(sig_parts).encode("utf-8")).hexdigest()
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        return SchemaSnapshot(
            schema_version="1.0",
            connection_id=self.context.connection_id,
            capture_time=now_iso,
            schema_fingerprint=composite_fp,
            tables=table_specs,
            views=view_specs,
            triggers=[],
            routines=[],
            sequences=[],
            types=[],
            materialized_views=[],
        )

    def cancel(self) -> None:
        """Interrupt active query execution."""
        if self._conn is not None:
            self._conn.interrupt()

    def normalize_error(self, exc: Exception) -> EngineError:
        """Normalize DuckDB driver exceptions into standard EngineError hierarchy."""
        msg = str(exc)

        if "attached in read-only mode" in msg:
            return PolicyError(
                f"DuckDB native read-only violation: {msg}",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if "file system operations are disabled by configuration" in msg:
            return PolicyError(
                f"DuckDB security lockdown violation: {msg}",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if "the configuration has been locked" in msg:
            return PolicyError(
                f"DuckDB configuration tampering blocked: {msg}",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if "syntax error" in msg.lower() or "parser error" in msg.lower():
            return EngineError(
                f"DuckDB syntax error: {msg}",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            )
        if "does not exist" in msg.lower() or "not found" in msg.lower():
            return EngineError(
                f"DuckDB catalog object not found: {msg}",
                error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            )
        if (
            "Constraint Error" in msg
            or "duplicate key" in msg.lower()
            or "primary key" in msg.lower()
        ):
            return EngineError(
                f"DuckDB constraint violation: {msg}",
                error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            )
        if "interrupt" in msg.lower():
            return EngineError(
                "DuckDB query execution cancelled by operator.",
                error_code=ErrorCode.ENGINE_CANCELLED,
            )
        if "The process cannot access the file because it is being used by another process" in msg:
            return EngineError(
                f"DuckDB file concurrency lock error: {msg}",
                error_code=ErrorCode.ENGINE_LOCK_TIMEOUT,
            )
        return EngineError(
            f"DuckDB error: {msg}",
            error_code=ErrorCode.INTERNAL_UNEXPECTED,
        )

    def verify(self, step_id: StepID, verification_sql: str) -> VerificationResult:
        """Execute verification step post-mutation."""
        res = self.execute_unit(verification_sql, step_id=step_id)
        passed = (res.status == "ok") and (bool(res.rows))
        return VerificationResult(
            passed=passed,
            details="Verification passed"
            if passed
            else f"Verification failed: {res.error_message}",
        )
