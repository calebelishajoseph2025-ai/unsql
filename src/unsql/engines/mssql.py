"""Microsoft SQL Server engine adapter using pyodbc and ODBC Driver 18 (Packet 20.2, 20.3, D-165).

Enforces:
- pyodbc DB-API binding to Microsoft ODBC Driver 18 for SQL Server.
- mssql:// and odbc:// DSN parsing and secret reference resolution.
- Refusal of privileged 'sa' login unless explicitly authorized for tests (D-165).
- Transactional DDL support (ddl_transactions=True, preview_rollback_safe=True).
- Savepoints via SAVE TRANSACTION / ROLLBACK TRANSACTION.
- Query cancellation via cursor.cancel().
- Query timeout via conn.timeout.
- Session tagging with APP=unsql.
- Deterministic exception mapping to UNSQL EngineError taxonomy.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import parse_qs, unquote, urlparse

try:
    import pyodbc
except ImportError:
    pyodbc = None  # type: ignore[assignment]

from unsql.domain.contracts import (
    ConnectionContext,
    ExecutionResult,
    RoutineMetadata,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
    VerificationResult,
    ViewMetadata,
)
from unsql.domain.errors import ConfigurationError, EngineError, ErrorCode, PolicyError
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import MSSQL_CAPABILITIES, EngineCapabilities
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

try:
    import keyring
except ImportError:
    keyring = None  # type: ignore[assignment]

_NAMED_PARAM_PATTERN = re.compile(r":([a-zA-Z0-9_]+)")


@dataclass
class MSSQLConnectionConfig:
    """Structured connection parameters for Microsoft SQL Server."""

    host: str = "127.0.0.1"
    port: int = 1433
    user: str = "sa"
    password: str = ""
    database: str = "master"
    schema_name: str = "dbo"
    driver: str = "ODBC Driver 18 for SQL Server"
    trust_server_certificate: bool = True
    encrypt: bool = True
    connection_timeout: int = 10
    app_name: str = "unsql"

    def __repr__(self) -> str:
        masked_pw = "******" if self.password else ""
        return (
            f"MSSQLConnectionConfig(host={self.host!r}, port={self.port}, "
            f"user={self.user!r}, password={masked_pw!r}, database={self.database!r}, "
            f"driver={self.driver!r})"
        )

    def to_odbc_connection_string(self) -> str:
        """Construct standard ODBC connection string."""
        trust = "yes" if self.trust_server_certificate else "no"
        enc = "yes" if self.encrypt else "no"
        parts = [
            f"Driver={{{self.driver}}}",
            f"Server={self.host},{self.port}",
            f"Database={self.database}",
            f"UID={self.user}",
            f"PWD={self.password}",
            f"TrustServerCertificate={trust}",
            f"Encrypt={enc}",
            f"Connection Timeout={self.connection_timeout}",
            f"APP={self.app_name}",
        ]
        return ";".join(parts) + ";"


def parse_mssql_dsn(dsn: str, *, allow_sa: bool = False) -> MSSQLConnectionConfig:
    """Parse mssql:// or odbc:// URI into structured MSSQLConnectionConfig."""
    parsed = urlparse(dsn)
    scheme = parsed.scheme.lower()
    if scheme not in ("mssql", "odbc"):
        raise ConfigurationError(
            message=f"Unsupported scheme '{parsed.scheme}'. Expected 'mssql://' or 'odbc://'",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    user = unquote(parsed.username or "")
    raw_pass = unquote(parsed.password or "")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 1433
    db = parsed.path.lstrip("/").split("?")[0] or "master"

    # Query parameters
    driver = "ODBC Driver 18 for SQL Server"
    schema_name = "dbo"
    if parsed.query:
        params = parse_qs(parsed.query)
        if params.get("driver"):
            driver = params["driver"][0]
        if params.get("schema"):
            schema_name = params["schema"][0]

    # Resolve secret references
    password = raw_pass
    if raw_pass.startswith("env:"):
        env_var = raw_pass[4:]
        password = os.environ.get(env_var, "")
    elif raw_pass.startswith("keyring:") and keyring is not None:
        keyring_service = raw_pass[8:]
        try:
            password = keyring.get_password(keyring_service, user) or ""
        except Exception:
            password = ""

    # Refuse privileged 'sa' login (D-165)
    env_allow = os.environ.get("UNSQL_TEST_ALLOW_SA", "").strip().lower() in ("1", "true", "yes")
    if user.lower() == "sa" and not (allow_sa or env_allow):
        raise PolicyError(
            message="Refusing connection as privileged role 'sa' on SQL Server (D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    return MSSQLConnectionConfig(
        host=host,
        port=port,
        user=user,
        password=password,
        database=db,
        schema_name=schema_name,
        driver=driver,
    )


# Canonical SQLSTATE error codes
SQLSTATE_CANCELLED = "HY008"
SQLSTATE_TIMEOUT = "HYT00"
SQLSTATE_CONSTRAINT = "23000"
SQLSTATE_SYNTAX = "42000"
SQLSTATE_UNDEFINED_OBJECT = "42S02"
SQLSTATE_AUTH_FAILED = "28000"


def map_mssql_error(exc: Exception) -> EngineError:  # noqa: PLR0911
    """Map pyodbc exceptions to canonical UNSQL EngineError subtypes (D-13)."""
    sqlstate = str(exc.args[0]) if getattr(exc, "args", None) and len(exc.args) > 0 else ""
    msg = str(exc).lower()

    if sqlstate == SQLSTATE_CANCELLED or "operation canceled" in msg:
        return EngineError(
            message=f"SQL Server query cancelled: {exc}",
            error_code=ErrorCode.ENGINE_CANCELLED,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if sqlstate == SQLSTATE_TIMEOUT or "query timeout" in msg or "timeout expired" in msg:
        return EngineError(
            message=f"SQL Server query timed out: {exc}",
            error_code=ErrorCode.ENGINE_TIMEOUT,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if (
        "permission was denied" in msg
        or "permission denied" in msg
        or "(229)" in msg
        or "(230)" in msg
        or "(262)" in msg
    ):
        return EngineError(
            message=f"SQL Server permission denied: {exc}",
            error_code=ErrorCode.POLICY_DENIED,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if (
        sqlstate == SQLSTATE_CONSTRAINT
        or isinstance(exc, pyodbc.IntegrityError)
        or "violation of" in msg
        or "conflicted with the" in msg
        or "(2627)" in msg
        or "(547)" in msg
    ):
        return EngineError(
            message=f"SQL Server constraint violation: {exc}",
            error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if sqlstate == SQLSTATE_UNDEFINED_OBJECT or "invalid object name" in msg or "(208)" in msg:
        return EngineError(
            message=f"SQL Server object not found: {exc}",
            error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if (
        sqlstate == SQLSTATE_SYNTAX
        or "incorrect syntax" in msg
        or "could not find stored procedure" in msg
        or "(102)" in msg
        or "(2812)" in msg
    ):
        return EngineError(
            message=f"SQL Server syntax error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=sqlstate,
            native_message=str(exc),
        )

    if (
        sqlstate == SQLSTATE_AUTH_FAILED
        or "login failed" in msg
        or "cannot open database" in msg
        or "(18456)" in msg
        or "(4060)" in msg
    ):
        return EngineError(
            message=f"SQL Server connection failed: {exc}",
            error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            native_code=sqlstate,
            native_message=str(exc),
        )

    return EngineError(
        message=f"SQL Server error: {exc}",
        error_code=ErrorCode.ENGINE_CONNECT_FAILED,
        native_code=sqlstate if sqlstate else None,
        native_message=str(exc),
    )


class MSSQLEngineAdapter(EngineAdapter):
    """Engine adapter for Microsoft SQL Server using pyodbc (D-165)."""

    def __init__(
        self,
        context: ConnectionContext,
        config: MSSQLConnectionConfig | None = None,
        capabilities: EngineCapabilities | None = None,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        effective_caps = capabilities or MSSQL_CAPABILITIES
        super().__init__(context, effective_caps, enforce_tickets=enforce_tickets)
        self.config = config or MSSQLConnectionConfig()
        self._conn: pyodbc.Connection | None = None
        self._in_transaction = False
        self._active_cursor: pyodbc.Cursor | None = None

    @property
    def raw_connection(self) -> Any | None:
        """Return the underlying native connection."""
        return self._conn

    @property
    def conn(self) -> pyodbc.Connection:
        if self._conn is None:
            raise EngineError(
                message="SQL Server connection is not open",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        return self._conn

    def connect(self) -> None:
        """Establish connection to SQL Server via ODBC Driver 18."""
        user = self.config.user
        env_allow = os.environ.get("UNSQL_TEST_ALLOW_SA", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if user.lower() == "sa" and not env_allow:
            raise PolicyError(
                message="Refusing connection as privileged role 'sa' on SQL Server (D-165)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        if pyodbc is None:
            raise EngineError(
                message=(
                    "SQL Server driver 'pyodbc' is not installed. "
                    "Install with: pip install 'unsql[mssql]'"
                ),
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        try:
            conn_str = self.config.to_odbc_connection_string()
            self._conn = pyodbc.connect(conn_str, autocommit=True)
            self._in_transaction = False

            # Session tagging (D-130)
            if self.context and self.context.connection_id:
                with contextlib.suppress(Exception):
                    cur = self._conn.cursor()
                    cur.execute(
                        "EXEC sp_set_session_context @key=N'unsql_session', @value=?;",
                        [str(self.context.connection_id)],
                    )
                    cur.close()
        except Exception as exc:
            raise map_mssql_error(exc) from exc

    def disconnect(self) -> None:
        """Close active connection."""
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None
            self._in_transaction = False
            self._active_cursor = None

    def is_connected(self) -> bool:
        """Return True if active connection is open."""
        return self._conn is not None

    def health_check(self) -> EngineHealth:
        """Issue ping query and return connection responsiveness."""
        if self._conn is None:
            return EngineHealth(ok=False, latency_ms=0.0, message="Not connected")
        t0 = time.perf_counter()
        try:
            cur = self.conn.cursor()
            cur.execute("SELECT 1;")
            cur.fetchone()
            cur.close()
            dur = (time.perf_counter() - t0) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(dur, 2),
                message="Connected to SQL Server",
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            return EngineHealth(
                ok=False,
                latency_ms=round(dur, 2),
                message=f"SQL Server health check failed: {exc}",
            )

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Begin transaction."""
        if self._conn is not None:
            self._conn.autocommit = False
        self._in_transaction = True

    def commit(self) -> None:
        """Commit active transaction."""
        try:
            self.conn.commit()
            if self._conn is not None:
                self._conn.autocommit = True
            self._in_transaction = False
        except Exception as exc:
            raise map_mssql_error(exc) from exc

    def rollback(self) -> None:
        """Roll back active transaction."""
        try:
            self.conn.rollback()
            if self._conn is not None:
                self._conn.autocommit = True
            self._in_transaction = False
        except Exception as exc:
            raise map_mssql_error(exc) from exc

    def create_savepoint(self, name: str) -> None:
        """Establish named savepoint via SAVE TRANSACTION."""
        try:
            clean_name = name.replace("]", "]]")
            cur = self.conn.cursor()
            cur.execute(f"SAVE TRANSACTION [{clean_name}];")
        except Exception as exc:
            raise map_mssql_error(exc) from exc

    def savepoint(self, name: str) -> None:
        """Alias for create_savepoint."""
        self.create_savepoint(name)

    def rollback_savepoint(self, name: str) -> None:
        """Roll back to an existing savepoint."""
        try:
            clean_name = name.replace("]", "]]")
            cur = self.conn.cursor()
            cur.execute(f"ROLLBACK TRANSACTION [{clean_name}];")
        except Exception as exc:
            raise map_mssql_error(exc) from exc

    def rollback_to_savepoint(self, name: str) -> None:
        """Alias for rollback_savepoint."""
        self.rollback_savepoint(name)

    def release_savepoint(self, name: str) -> None:
        """Release a named savepoint (no-op on SQL Server)."""

    def cancel(self) -> None:
        """Asynchronously cancel an in-flight executing statement (INV-13)."""
        if self._active_cursor is not None:
            with contextlib.suppress(Exception):
                self._active_cursor.cancel()

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map pyodbc exceptions into structured EngineError taxonomy."""
        return map_mssql_error(exc)

    def execute_query(
        self,
        sql: str,
        params: Any = None,
        limits: ExecutionLimits | None = None,
    ) -> ExecutionResult:
        """Execute a read query and return ExecutionResult."""
        return self.execute_unit(sql, params, limits=limits, raise_on_error=True)

    def execute_unit(  # noqa: PLR0912, PLR0913, PLR0915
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
        """Execute statement with outcome tracking, bounds enforcement, and ticket verification."""
        sid = step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"
        t0 = time.perf_counter()

        if (
            self.enforce_tickets
            and not _ticket_verified
            and not self.verify_ticket(
                ticket,
                statement_fingerprint=statement_fingerprint or "",
                parameter_digest=parameter_digest or "",
            )
        ):
            raise EngineError(
                "Missing or invalid ExecutionTicket (D-70, INV-02)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # Parameter binding translation: convert :name to ? for pyodbc
        exec_sql = sql
        exec_params = params
        if isinstance(params, dict):
            sql_params = {k: v for k, v in params.items() if not k.startswith("_source_")}
            if sql_params and _NAMED_PARAM_PATTERN.search(sql):
                param_names: list[str] = []

                def _repl(m: re.Match[str]) -> str:
                    param_names.append(m.group(1))
                    return "?"

                exec_sql = _NAMED_PARAM_PATTERN.sub(_repl, sql)
                exec_params = [sql_params[name] for name in param_names if name in sql_params]
            else:
                exec_params = None
        elif isinstance(params, (list, tuple)):
            exec_params = list(params)

        if timeout_ms is not None:
            self.conn.timeout = max(1, int(timeout_ms / 1000.0))
        else:
            self.conn.timeout = 0

        cur = self.conn.cursor()
        self._active_cursor = cur

        try:
            if exec_params:
                cur.execute(exec_sql, exec_params)
            else:
                cur.execute(exec_sql)

            rows: list[dict[str, Any]] = []
            columns: list[str] = []
            truncated = False

            if cur.description is not None:
                columns = [c[0] for c in cur.description]
                max_rows = limits.max_rows if limits else None
                if max_rows is not None:
                    raw_rows = cur.fetchmany(max_rows + 1)
                    if len(raw_rows) > max_rows:
                        raw_rows = raw_rows[:max_rows]
                        truncated = True
                else:
                    raw_rows = cur.fetchall()

                for raw in raw_rows:
                    row_dict = {}
                    for col_name, val in zip(columns, raw, strict=False):
                        row_dict[col_name] = val
                    rows.append(row_dict)

            dur = (time.perf_counter() - t0) * 1000.0
            outcome: Literal["committed", "rolled_back", "non_transactional", "outcome_unknown"] = (
                "committed" if not self._in_transaction else "non_transactional"
            )
            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="ok",
                rows_affected=cur.rowcount if cur.rowcount >= 0 else len(rows),
                columns=columns,
                rows=rows,
                truncated=truncated,
                execution_time_ms=round(dur, 2),
                transaction_outcome=outcome,
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="Execution ok"),
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            eng_err = map_mssql_error(exc)
            if raise_on_error:
                raise eng_err from exc

            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                error_message=eng_err.message,
                error_code=eng_err.error_code,
                execution_time_ms=round(dur, 2),
                transaction_outcome="rolled_back" if self._in_transaction else "non_transactional",
                cancellation_state="driver_confirmed"
                if eng_err.error_code == ErrorCode.ENGINE_CANCELLED
                else "not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(exc)),
            )
        finally:
            self._active_cursor = None
            with contextlib.suppress(Exception):
                cur.close()
            with contextlib.suppress(Exception):
                self.conn.timeout = 0

    def introspect(self) -> SchemaSnapshot:
        """Extract complete schema snapshot and compute canonical fingerprint (D-75)."""
        schema_name = self.config.schema_name or "dbo"
        tables: list[TableMetadata] = []
        views: list[ViewMetadata] = []

        cur = self.conn.cursor()
        try:
            # 1. Tables in configured schema
            cur.execute(
                """
                SELECT t.name AS table_name, t.object_id
                FROM sys.tables t
                JOIN sys.schemas s ON t.schema_id = s.schema_id
                WHERE s.name = ?
                ORDER BY t.name;
                """,
                [schema_name],
            )
            raw_tables = cur.fetchall()

            for trow in raw_tables:
                tname = trow[0]
                t_obj_id = trow[1]

                # Columns
                cur.execute(
                    """
                    SELECT c.name, ty.name AS data_type, c.is_nullable,
                           OBJECT_DEFINITION(c.default_object_id) AS col_default
                    FROM sys.columns c
                    JOIN sys.types ty ON c.user_type_id = ty.user_type_id
                    WHERE c.object_id = ?
                    ORDER BY c.column_id;
                    """,
                    [t_obj_id],
                )
                cols_raw = cur.fetchall()
                columns = [
                    TableColumn(
                        name=c[0],
                        data_type=c[1],
                        nullable=bool(c[2]),
                        default_value=c[3],
                        sensitive=False,
                    )
                    for c in cols_raw
                ]

                # Key constraints (Primary Key, Unique)
                cur.execute(
                    """
                    SELECT kc.name, kc.type_desc,
                           COL_NAME(kc.parent_object_id, ic.column_id) AS col_name
                    FROM sys.key_constraints kc
                    JOIN sys.index_columns ic ON kc.parent_object_id = ic.object_id
                         AND kc.unique_index_id = ic.index_id
                    WHERE kc.parent_object_id = ?
                    ORDER BY kc.name, ic.key_ordinal;
                    """,
                    [t_obj_id],
                )
                kc_rows = cur.fetchall()
                kc_cols: dict[str, tuple[str, list[str]]] = {}
                for k in kc_rows:
                    kname, kdesc, cname = k[0], k[1], k[2]
                    ctype = "primary_key" if "PRIMARY" in kdesc else "unique"
                    if kname not in kc_cols:
                        kc_cols[kname] = (ctype, [])
                    kc_cols[kname][1].append(cname)

                constraints = [
                    TableConstraint(
                        name=kname,
                        type=ctype,  # type: ignore[arg-type]
                        columns=cols,
                    )
                    for kname, (ctype, cols) in kc_cols.items()
                ]

                # Indexes (excluding PK/Unique key constraints already captured)
                cur.execute(
                    """
                    SELECT i.name, c.name, i.is_unique, i.is_primary_key, i.has_filter
                    FROM sys.indexes i
                    JOIN sys.index_columns ic ON i.object_id = ic.object_id
                         AND i.index_id = ic.index_id
                    JOIN sys.columns c ON ic.object_id = c.object_id
                         AND ic.column_id = c.column_id
                    WHERE i.object_id = ? AND i.is_hypothetical = 0 AND i.type > 0
                    ORDER BY i.name, ic.key_ordinal;
                    """,
                    [t_obj_id],
                )
                idx_rows = cur.fetchall()
                idx_cols: dict[str, tuple[bool, bool, list[str]]] = {}
                for ir in idx_rows:
                    iname, cname, is_uniq, is_pk, is_filt = (
                        ir[0],
                        ir[1],
                        bool(ir[2]),
                        bool(ir[3]),
                        bool(ir[4]),
                    )
                    if not iname or is_pk:
                        continue
                    if iname not in idx_cols:
                        idx_cols[iname] = (is_uniq, is_filt, [])
                    idx_cols[iname][2].append(cname)

                indexes = [
                    TableIndex(
                        name=iname,
                        columns=cols,
                        unique=is_uniq,
                        partial=is_part,
                    )
                    for iname, (is_uniq, is_part, cols) in idx_cols.items()
                ]

                col_sig = ";".join(f"{c.name}:{c.data_type}" for c in columns)
                t_fp = compute_sha256(f"{schema_name}.{tname}:{col_sig}")

                tables.append(
                    TableMetadata(
                        name=tname,
                        row_level_security=False,
                        columns=columns,
                        constraints=constraints,
                        indexes=indexes,
                        object_fingerprint=t_fp,
                    )
                )

            # 2. Views in configured schema
            cur.execute(
                """
                SELECT v.name, v.object_id, OBJECT_DEFINITION(v.object_id)
                FROM sys.views v
                JOIN sys.schemas s ON v.schema_id = s.schema_id
                WHERE s.name = ?
                ORDER BY v.name;
                """,
                [schema_name],
            )
            vrows = cur.fetchall()
            for vr in vrows:
                vname, v_obj_id, vdef = vr[0], vr[1], vr[2] or ""
                # View columns
                cur.execute(
                    """
                    SELECT c.name, t.name, c.is_nullable
                    FROM sys.columns c
                    JOIN sys.types t ON c.user_type_id = t.user_type_id
                    WHERE c.object_id = ?
                    ORDER BY c.column_id;
                    """,
                    [v_obj_id],
                )
                v_cols = [
                    TableColumn(
                        name=row[0],
                        data_type=row[1],
                        nullable=bool(row[2]),
                        sensitive=False,
                    )
                    for row in cur.fetchall()
                ]
                v_fp = compute_sha256(f"{schema_name}.{vname}:{vdef}")
                views.append(
                    ViewMetadata(
                        name=vname,
                        columns=v_cols,
                        object_fingerprint=v_fp,
                    )
                )

            # 3. Triggers in configured schema
            cur.execute(
                """
                SELECT tr.name,
                       OBJECT_NAME(tr.parent_id) AS table_name,
                       CASE WHEN tr.is_instead_of_trigger = 1 THEN 'instead_of' ELSE 'after' END AS timing,
                       OBJECTPROPERTY(tr.object_id, 'ExecIsInsertTrigger') AS is_insert,
                       OBJECTPROPERTY(tr.object_id, 'ExecIsUpdateTrigger') AS is_update,
                       OBJECTPROPERTY(tr.object_id, 'ExecIsDeleteTrigger') AS is_delete,
                       OBJECT_DEFINITION(tr.object_id) AS trigger_def
                FROM sys.triggers tr
                JOIN sys.tables t ON tr.parent_id = t.object_id
                JOIN sys.schemas s ON t.schema_id = s.schema_id
                WHERE s.name = ?
                ORDER BY tr.name;
                """,
                [schema_name],
            )
            triggers: list[TriggerMetadata] = []
            for tr_row in cur.fetchall():
                tr_name = tr_row[0]
                tr_tbl = tr_row[1] or ""
                tr_timing = tr_row[2]
                events: list[Literal["insert", "update", "delete"]] = []
                if tr_row[3] == 1:
                    events.append("insert")
                if tr_row[4] == 1:
                    events.append("update")
                if tr_row[5] == 1:
                    events.append("delete")
                tr_def = tr_row[6] or ""
                tr_sh = compute_sha256(tr_def)
                tr_fp = compute_sha256(f"{schema_name}.{tr_name}:{tr_sh}")
                triggers.append(
                    TriggerMetadata(
                        name=tr_name,
                        table_name=tr_tbl,
                        timing=tr_timing,  # type: ignore[arg-type]
                        events=events,
                        source_hash=tr_sh,
                        object_fingerprint=tr_fp,
                    )
                )

            # 4. Routines (procedures & functions) in configured schema
            cur.execute(
                """
                SELECT o.name,
                       CASE WHEN o.type IN ('P', 'PC') THEN 'procedure' ELSE 'function' END AS kind,
                       OBJECT_DEFINITION(o.object_id) AS routine_def
                FROM sys.objects o
                JOIN sys.schemas s ON o.schema_id = s.schema_id
                WHERE s.name = ? AND o.type IN ('P', 'PC', 'FN', 'IF', 'TF')
                ORDER BY o.name;
                """,
                [schema_name],
            )
            routines: list[RoutineMetadata] = []
            for r_row in cur.fetchall():
                r_name = r_row[0]
                r_kind = r_row[1]
                r_def = r_row[2] or ""
                r_sh = compute_sha256(r_def)
                r_fp = compute_sha256(f"{schema_name}.{r_name}:{r_sh}")
                routines.append(
                    RoutineMetadata(
                        name=r_name,
                        kind=r_kind,  # type: ignore[arg-type]
                        language="tsql",
                        compile_status="valid",
                        source_hash=r_sh,
                        object_fingerprint=r_fp,
                    )
                )

            # Deterministic composite fingerprint
            sig_parts = [
                f"{self.context.connection_id}:{schema_name}:",
                "tables:" + ";".join(f"{t.name}:{t.object_fingerprint}" for t in tables),
                "views:" + ";".join(f"{v.name}:{v.object_fingerprint}" for v in views),
                "triggers:" + ";".join(f"{t.name}:{t.object_fingerprint}" for t in triggers),
                "routines:" + ";".join(f"{r.name}:{r.object_fingerprint}" for r in routines),
            ]
            composite_fp = compute_sha256("|".join(sig_parts))
            now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

            return SchemaSnapshot(
                connection_id=self.context.connection_id,
                capture_time=now_iso,
                schema_fingerprint=composite_fp,
                tables=tables,
                views=views,
                triggers=triggers,
                routines=routines,
                sequences=[],
                types=[],
                materialized_views=[],
            )
        finally:
            with contextlib.suppress(Exception):
                cur.close()


@dataclass
class MSSQLDiagnostics:
    """Diagnostic info for pyodbc driver and Microsoft ODBC Driver 18."""

    driver_available: bool
    pyodbc_version: str
    odbc_drivers: list[str]
    healthy: bool
    message: str


def diagnose_mssql_driver() -> MSSQLDiagnostics:
    """Diagnose pyodbc availability and installed ODBC system drivers."""
    ver = getattr(pyodbc, "version", "unknown")
    drivers = pyodbc.drivers()
    has_ms_driver = any("sql server" in d.lower() for d in drivers)
    msg = (
        f"pyodbc {ver} available with SQL Server ODBC drivers: {drivers}"
        if has_ms_driver
        else f"pyodbc {ver} available, but no SQL Server ODBC driver found in: {drivers}"
    )
    return MSSQLDiagnostics(
        driver_available=True,
        pyodbc_version=ver,
        odbc_drivers=drivers,
        healthy=has_ms_driver,
        message=msg,
    )


def diagnose_mssql_connection(config: MSSQLConnectionConfig) -> EngineHealth:
    """Test SQL Server connectivity and latency via SELECT @@VERSION."""
    t0 = time.perf_counter()
    try:
        conn = pyodbc.connect(config.to_odbc_connection_string(), autocommit=True)
        cur = conn.cursor()
        cur.execute("SELECT @@VERSION;")
        row = cur.fetchone()
        version_str = row[0] if row else "unknown"
        conn.close()
        dur = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=True,
            latency_ms=round(dur, 2),
            message=f"Connected to SQL Server: {version_str.splitlines()[0]}",
            server_version=version_str.splitlines()[0],
        )
    except Exception as exc:
        dur = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=False,
            latency_ms=round(dur, 2),
            message=f"SQL Server connection failed: {exc}",
        )
