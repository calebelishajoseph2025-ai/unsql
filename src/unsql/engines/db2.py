"""IBM Db2 engine adapter using ibm_db and ibm_db_dbi (Packet 21.2, 21.3, 21.4, D-165).

Enforces:
- ibm_db DB-API binding to IBM Db2 (LUW Community Edition).
- db2:// and ibm_db:// DSN parsing and secret reference resolution (env:, keyring:).
- Refusal of privileged 'db2inst1' role unless explicitly authorized for tests (D-165).
- Transactional DDL support (ddl_transactions=True, preview_rollback_safe=True).
- Savepoints via SAVEPOINT ... ON ROLLBACK RETAIN CURSORS / ROLLBACK TO SAVEPOINT.
- Query cancellation and query timeout via ibm_db.SQL_ATTR_QUERY_TIMEOUT.
- Session tagging with SYSPROC.WLM_SET_CLIENT_INFO.
- Deterministic exception mapping to UNSQL EngineError taxonomy.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, unquote, urlparse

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
from unsql.engines.capabilities import DB2_CAPABILITIES, EngineCapabilities
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

try:
    import keyring
except ImportError:
    keyring = None  # type: ignore[assignment]

_NAMED_PARAM_PATTERN = re.compile(r":([a-zA-Z0-9_]+)")


def _ensure_clidriver_paths() -> None:
    """Register IBM clidriver DLL search paths on Windows."""
    if sys.platform != "win32":
        return

    # Check potential clidriver locations
    candidates = []
    venv_site = Path(sys.executable).parent.parent / "Lib" / "site-packages" / "clidriver"
    if venv_site.is_dir():
        candidates.append(venv_site)

    # Check env variables
    env_home = os.environ.get("IBM_DB_HOME")
    if env_home and Path(env_home).is_dir():
        candidates.append(Path(env_home))

    for clidriver_path in candidates:
        if clidriver_path.is_dir():
            dll_dirs = {x.parent for x in clidriver_path.rglob("*.dll")}
            for d in dll_dirs:
                if hasattr(os, "add_dll_directory"):
                    with contextlib.suppress(Exception):
                        os.add_dll_directory(str(d))
            current_path = os.environ.get("PATH", "")
            added_path = ";".join(str(d) for d in dll_dirs)
            if added_path not in current_path:
                os.environ["PATH"] = f"{added_path};{current_path}"
            os.environ["DB2_CLI_DRIVER_INSTALL_PATH"] = str(clidriver_path)
            os.environ["IBM_DB_HOME"] = str(clidriver_path)
            break


# Ensure clidriver is registered before importing ibm_db
_ensure_clidriver_paths()

try:
    import ibm_db
    import ibm_db_dbi
except ImportError:
    ibm_db = None  # type: ignore[assignment]
    ibm_db_dbi = None  # type: ignore[assignment]


@dataclass
class Db2ConnectionConfig:
    """Structured connection parameters for IBM Db2."""

    host: str = "127.0.0.1"
    port: int = 50000
    user: str = "db2inst1"
    password: str = ""
    database: str = "unsqldb"
    schema_name: str = "DB2INST1"
    app_name: str = "unsql"
    connection_timeout: int = 15

    def __repr__(self) -> str:
        masked_pw = "******" if self.password else ""
        return (
            f"Db2ConnectionConfig(host={self.host!r}, port={self.port}, "
            f"user={self.user!r}, password={masked_pw!r}, database={self.database!r}, "
            f"schema_name={self.schema_name!r})"
        )

    def to_connection_string(self) -> str:
        """Construct standard IBM Db2 CLI connection string."""
        if any(
            ";" in value or "\x00" in value
            for value in (self.database, self.host, self.user, self.password)
        ):
            raise ConfigurationError(
                "Db2 connection fields contain an unsupported delimiter.",
                error_code=ErrorCode.CONFIG_INVALID,
            )
        return (
            f"DATABASE={self.database};"
            f"HOSTNAME={self.host};"
            f"PORT={self.port};"
            f"PROTOCOL=TCPIP;"
            f"UID={self.user};"
            f"PWD={self.password};"
        )


def parse_db2_dsn(dsn: str, *, allow_db2inst1: bool = False) -> Db2ConnectionConfig:
    """Parse db2:// or ibm_db:// URI into structured Db2ConnectionConfig."""
    orig_scheme = ""
    parse_target = dsn
    if dsn.lower().startswith("ibm_db://"):
        orig_scheme = "ibm_db"
        parse_target = "db2://" + dsn[len("ibm_db://") :]

    parsed = urlparse(parse_target)
    scheme = orig_scheme or parsed.scheme.lower()
    if scheme not in ("db2", "ibm_db"):
        raise ConfigurationError(
            message=f"Unsupported scheme '{parsed.scheme}'. Expected 'db2://' or 'ibm_db://'",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    user = unquote(parsed.username or "")
    raw_pass = unquote(parsed.password or "")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 50000
    db = parsed.path.lstrip("/").split("?")[0] or "unsqldb"

    # Query parameters
    schema_name = user.upper() if user else "DB2INST1"
    if parsed.query:
        params = parse_qs(parsed.query)
        if params.get("schema"):
            schema_name = params["schema"][0].upper()
    if not re.fullmatch(r"[A-Z_][A-Z0-9_$#@]*", schema_name):
        raise ConfigurationError(
            "Db2 schema must be a single ordinary identifier.",
            error_code=ErrorCode.CONFIG_INVALID,
        )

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

    # Refuse privileged 'db2inst1' login (D-165)
    env_allow = os.environ.get("UNSQL_TEST_ALLOW_DB2INST1", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if user.lower() == "db2inst1" and not (allow_db2inst1 or env_allow):
        raise PolicyError(
            message="Refusing connection as privileged role 'db2inst1' on IBM Db2 (D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    return Db2ConnectionConfig(
        host=host,
        port=port,
        user=user,
        password=password,
        database=db,
        schema_name=schema_name,
    )


def map_db2_error(exc: Exception) -> EngineError:  # noqa: PLR0911
    """Map ibm_db/ibm_db_dbi exceptions to canonical UNSQL EngineError subtypes (D-13)."""
    msg = str(exc)
    msg_lower = msg.lower()

    # Extract SQLSTATE or SQLCODE if present
    sqlstate = ""
    state_match = re.search(r"SQLSTATE=([0-9A-Z]{5})", msg)
    if state_match:
        sqlstate = state_match.group(1)

    if (
        sqlstate in ("HY008", "57014")
        or "operation canceled" in msg_lower
        or "cancelled" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 query cancelled: {exc}",
            error_code=ErrorCode.ENGINE_CANCELLED,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate in ("HYT00", "57014") and ("timeout" in msg_lower or "timed out" in msg_lower)
    ) or "query timeout" in msg_lower:
        return EngineError(
            message=f"IBM Db2 query timed out: {exc}",
            error_code=ErrorCode.ENGINE_TIMEOUT,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate == "42501"
        or "permission denied" in msg_lower
        or "does not have the privilege" in msg_lower
        or "authorization failure" in msg_lower
        or "sql0551n" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 permission denied: {exc}",
            error_code=ErrorCode.POLICY_DENIED,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate.startswith("23")
        or "unique constraint" in msg_lower
        or "foreign key" in msg_lower
        or "check constraint" in msg_lower
        or "sql0803n" in msg_lower
        or "sql0530n" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 constraint violation: {exc}",
            error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate in ("42704", "42703")
        or "undefined name" in msg_lower
        or "sql0204n" in msg_lower
        or "sql0206n" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 object not found: {exc}",
            error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate == "42601"
        or "syntax error" in msg_lower
        or "unexpected token" in msg_lower
        or "sql0104n" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 syntax error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=sqlstate or None,
            native_message=msg,
        )

    if (
        sqlstate.startswith("08")
        or sqlstate == "28000"
        or "connection failed" in msg_lower
        or "connection does not exist" in msg_lower
        or "sql30081n" in msg_lower
        or "sql1042c" in msg_lower
    ):
        return EngineError(
            message=f"IBM Db2 connection failed: {exc}",
            error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            native_code=sqlstate or None,
            native_message=msg,
        )

    return EngineError(
        message=f"IBM Db2 error: {exc}",
        error_code=ErrorCode.ENGINE_CONNECT_FAILED,
        native_code=sqlstate if sqlstate else None,
        native_message=msg,
    )


class Db2EngineAdapter(EngineAdapter):
    """Engine adapter for IBM Db2 using ibm_db and ibm_db_dbi (D-165)."""

    def __init__(
        self,
        context: ConnectionContext,
        config: Db2ConnectionConfig | None = None,
        capabilities: EngineCapabilities | None = None,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        effective_caps = capabilities or DB2_CAPABILITIES
        super().__init__(context, effective_caps, enforce_tickets=enforce_tickets)
        self.config = config or Db2ConnectionConfig()
        self._conn: Any = None
        self._in_transaction = False
        self._active_cursor: Any = None

    @property
    def conn(self) -> Any:
        if self._conn is None:
            raise EngineError(
                message="IBM Db2 connection is not open",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        return self._conn

    @property
    def raw_connection(self) -> Any:
        return self.conn


    def connect(self) -> None:
        """Establish connection to IBM Db2."""
        if ibm_db_dbi is None:
            raise EngineError(
                message="ibm_db / ibm_db_dbi driver is not installed",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        user = self.config.user
        env_allow = os.environ.get("UNSQL_TEST_ALLOW_DB2INST1", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if user.lower() == "db2inst1" and not env_allow:
            raise PolicyError(
                message="Refusing connection as privileged role 'db2inst1' on IBM Db2 (D-165)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        try:
            conn_str = self.config.to_connection_string()
            self._conn = ibm_db_dbi.connect(conn_str, "", "")

            # Set current schema if requested
            if self.config.schema_name:
                with contextlib.suppress(Exception):
                    cur = self._conn.cursor()
                    schema = self.config.schema_name.replace("'", "''")
                    cur.execute(f"SET CURRENT SCHEMA = '{schema}'")
                    self._conn.commit()

            # Session context tagging via WLM_SET_CLIENT_INFO
            with contextlib.suppress(Exception):
                cur = self._conn.cursor()
                session_tag = str(getattr(self.context, "connection_id", "unsql"))
                cur.callproc(
                    "SYSPROC.WLM_SET_CLIENT_INFO",
                    (self.config.user, "localhost", self.config.app_name, session_tag, None),
                )
                self._conn.commit()

        except Exception as e:
            raise map_db2_error(e) from e

    def disconnect(self) -> None:
        """Close connection to IBM Db2."""
        if self._conn is not None:
            try:
                with contextlib.suppress(Exception):
                    self._conn.close()
            finally:
                self._conn = None
                self._in_transaction = False
                self._active_cursor = None

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map exception to canonical UNSQL EngineError taxonomy."""
        return map_db2_error(exc)

    def is_connected(self) -> bool:
        """Return True if connection is established and healthy."""
        if self._conn is None:
            return False
        try:
            cur = self._conn.cursor()
            cur.execute("SELECT 1 FROM SYSIBM.SYSDUMMY1")
            return bool(cur.fetchone())
        except Exception:
            return False

    def health_check(self) -> EngineHealth:
        """Execute light probe query to verify server health."""
        if not self.is_connected():
            return EngineHealth(
                ok=False,
                latency_ms=0.0,
                message="Connection is closed",
                server_version=None,
            )
        start = time.perf_counter()
        try:
            cur = self.conn.cursor()
            cur.execute("SELECT SERVICE_LEVEL FROM TABLE(SYSPROC.ENV_GET_INST_INFO())")
            row = cur.fetchone()
            version_str = str(row[0]) if row else "IBM Db2"
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                message="Healthy",
                server_version=version_str,
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=False,
                latency_ms=round(latency, 2),
                message=str(e),
                server_version=None,
            )

    def begin(self) -> None:
        """Begin transaction."""
        self._in_transaction = True

    def commit(self) -> None:
        """Commit current transaction."""
        try:
            self.conn.commit()
            self._in_transaction = False
        except Exception as e:
            raise map_db2_error(e) from e

    def rollback(self) -> None:
        """Roll back current transaction."""
        try:
            self.conn.rollback()
            self._in_transaction = False
        except Exception as e:
            raise map_db2_error(e) from e

    def create_savepoint(self, name: str) -> None:
        """Create named savepoint."""
        try:
            cur = self.conn.cursor()
            cur.execute(f"SAVEPOINT {name} ON ROLLBACK RETAIN CURSORS")
        except Exception as e:
            raise map_db2_error(e) from e

    def rollback_savepoint(self, name: str) -> None:
        """Roll back to named savepoint."""
        try:
            cur = self.conn.cursor()
            cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
        except Exception as e:
            raise map_db2_error(e) from e

    def release_savepoint(self, name: str) -> None:
        """Release named savepoint."""
        try:
            cur = self.conn.cursor()
            cur.execute(f"RELEASE SAVEPOINT {name}")
        except Exception as e:
            raise map_db2_error(e) from e

    def cancel(self) -> None:
        """Cancel active query."""
        if self._active_cursor is not None:
            with contextlib.suppress(Exception):
                # ibm_db interrupt on connection
                if ibm_db is not None and hasattr(self.conn, "conn_handler"):
                    ibm_db.interrupt(self.conn.conn_handler)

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
        parameters: Any = None,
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
        """Execute a single SQL statement with parameter binding and limits."""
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

        lim = limits or ExecutionLimits()
        effective_params = params if params is not None else parameters

        # Translate named :name parameters to positional ? parameters
        pos_sql, pos_params = self._translate_params(sql, effective_params)

        cur = None
        try:
            # Set query timeout on connection if requested
            if timeout_ms is not None and timeout_ms > 0 and ibm_db is not None:
                timeout_sec = max(1, int(timeout_ms / 1000.0))
                with contextlib.suppress(Exception):
                    ibm_db.set_option(
                        self.conn.conn_handler,
                        {ibm_db.SQL_ATTR_QUERY_TIMEOUT: timeout_sec},
                        1,
                    )

            cur = self.conn.cursor()
            self._active_cursor = cur

            if pos_params:
                cur.execute(pos_sql, pos_params)
            else:
                cur.execute(pos_sql)
            latency = (time.perf_counter() - t0) * 1000.0

            rows: list[dict[str, Any]] = []
            columns: list[str] = []
            truncated = False

            if cur.description is not None:
                columns = [col[0] for col in cur.description]
                max_rows = lim.max_rows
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

            rows_aff = cur.rowcount if cur.rowcount >= 0 else len(rows)
            if not self._in_transaction:
                self.conn.commit()

            outcome: Literal["committed", "rolled_back", "non_transactional", "outcome_unknown"] = (
                "committed" if not self._in_transaction else "non_transactional"
            )
            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="ok",
                rows_affected=rows_aff,
                columns=columns,
                rows=rows,
                truncated=truncated,
                execution_time_ms=round(latency, 2),
                transaction_outcome=outcome,
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="Execution ok"),
            )

        except Exception as e:
            latency = (time.perf_counter() - t0) * 1000.0
            if not self._in_transaction:
                with contextlib.suppress(Exception):
                    self.conn.rollback()
            mapped = map_db2_error(e)
            if raise_on_error:
                raise mapped from e

            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                error_message=mapped.message,
                error_code=mapped.error_code,
                execution_time_ms=round(latency, 2),
                transaction_outcome="rolled_back" if self._in_transaction else "non_transactional",
                cancellation_state="driver_confirmed"
                if mapped.error_code == ErrorCode.ENGINE_CANCELLED
                else "not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(e)),
            )

        finally:
            self._active_cursor = None
            if cur is not None:
                with contextlib.suppress(Exception):
                    cur.close()

    def _translate_params(self, sql: str, params: Any) -> tuple[str, tuple[Any, ...]]:
        """Translate :name placeholders to ? placeholders."""
        if not params:
            return sql, ()

        if isinstance(params, (list, tuple)):
            return sql, tuple(params)

        if isinstance(params, dict):
            sql_params = {k: v for k, v in params.items() if not k.startswith("_source_")}
            if sql_params and _NAMED_PARAM_PATTERN.search(sql):
                param_names: list[str] = []

                def _repl(m: re.Match[str]) -> str:
                    param_names.append(m.group(1))
                    return "?"

                exec_sql = _NAMED_PARAM_PATTERN.sub(_repl, sql)
                exec_vals = [sql_params[name] for name in param_names if name in sql_params]
                return exec_sql, tuple(exec_vals)

        return sql, ()

    def preview(
        self,
        sql: str,
        parameters: dict[str, Any] | None = None,
        limits: ExecutionLimits | None = None,
        *,
        ticket: ExecutionTicket | None = None,
    ) -> ExecutionResult:
        """Preview statement inside transaction rolled back to savepoint."""
        was_in_tx = self._in_transaction
        self._in_transaction = True
        sp_name = "unsql_prev_sp"
        self.create_savepoint(sp_name)
        try:
            return self.execute_unit(sql, parameters, limits=limits, ticket=ticket)
        finally:
            self.rollback_savepoint(sp_name)
            self._in_transaction = was_in_tx

    def apply(
        self,
        sql: str,
        parameters: dict[str, Any] | None = None,
        limits: ExecutionLimits | None = None,
        *,
        ticket: ExecutionTicket | None = None,
    ) -> ExecutionResult:
        """Execute statement and commit if outside transaction."""
        return self.execute_unit(sql, parameters, limits, ticket=ticket)

    def verify(
        self,
        sql: str,
        expected_rows_affected: int | None = None,
        *,
        ticket: ExecutionTicket | None = None,
    ) -> VerificationResult:
        """Verify postcondition query or state."""
        res = self.execute_unit(sql, None, ExecutionLimits(max_rows=10), ticket=ticket)
        passed = True
        if expected_rows_affected is not None and res.rows_affected != expected_rows_affected:
            passed = False
        return VerificationResult(
            passed=passed,
            observed_rows=len(res.rows),
            details=f"Verification returned {len(res.rows)} rows",
        )

    def introspect(self) -> SchemaSnapshot:  # noqa: PLR0915
        """Introspect tables, columns, constraints, indexes, and views from SYSCAT."""
        schema = self.config.schema_name or "DB2INST1"
        cur = self.conn.cursor()

        # 1. Fetch tables
        cur.execute(
            """
            SELECT TABSCHEMA, TABNAME, TYPE, REMARKS
            FROM SYSCAT.TABLES
            WHERE TABSCHEMA = ? AND TYPE = 'T'
            ORDER BY TABNAME
            """,
            (schema,),
        )
        t_rows = cur.fetchall()

        # 2. Fetch columns
        cur.execute(
            """
            SELECT TABNAME, COLNAME, TYPENAME, LENGTH, SCALE, NULLS, DEFAULT,
                   REMARKS, COLNO, IDENTITY
            FROM SYSCAT.COLUMNS
            WHERE TABSCHEMA = ?
            ORDER BY TABNAME, COLNO
            """,
            (schema,),
        )
        c_rows = cur.fetchall()
        cols_by_table: dict[str, list[TableColumn]] = {}
        for r in c_rows:
            tname, cname, dtype, _len, _sc, nulls, default_val, _comm, _colno, _id = r
            col = TableColumn(
                name=cname,
                data_type=dtype.lower(),
                nullable=nulls == "Y",
                default_value=str(default_val) if default_val is not None else None,
                sensitive=False,
            )
            cols_by_table.setdefault(tname, []).append(col)

        # 3. Fetch foreign keys
        cur.execute(
            """
            SELECT CONSTNAME, TABNAME, REFTABNAME, FK_COLNAMES, PK_COLNAMES, DELETERULE, UPDATERULE
            FROM SYSCAT.REFERENCES
            WHERE TABSCHEMA = ?
            ORDER BY TABNAME, CONSTNAME
            """,
            (schema,),
        )
        fk_rows = cur.fetchall()
        fks_by_table: dict[str, list[TableConstraint]] = {}
        for r in fk_rows:
            cname, tname, reftab, fk_cols, pk_cols, _del_rule, _up_rule = r
            fk_cols_list = [c.strip("+ ") for c in fk_cols.split() if c.strip("+ ")]
            pk_cols_list = [c.strip("+ ") for c in pk_cols.split() if c.strip("+ ")]
            tc = TableConstraint(
                name=cname,
                type="foreign_key",
                columns=fk_cols_list,
                referenced_table=reftab,
                referenced_columns=pk_cols_list,
            )
            fks_by_table.setdefault(tname, []).append(tc)

        # 4. Fetch primary keys & unique constraints
        cur.execute(
            """
            SELECT tc.CONSTNAME, tc.TABNAME, tc.TYPE, kcu.COLNAME
            FROM SYSCAT.TABCONST tc
            JOIN SYSCAT.KEYCOLUSE kcu
              ON tc.TABSCHEMA = kcu.TABSCHEMA AND tc.CONSTNAME = kcu.CONSTNAME
            WHERE tc.TABSCHEMA = ? AND tc.TYPE IN ('P', 'U')
            ORDER BY tc.TABNAME, tc.CONSTNAME, kcu.COLSEQ
            """,
            (schema,),
        )
        pk_rows = cur.fetchall()
        pks_by_table: dict[str, dict[str, tuple[str, list[str]]]] = {}
        for r in pk_rows:
            cname, tname, ctype, colname = r
            entry = pks_by_table.setdefault(tname, {}).setdefault(cname, (ctype, []))
            entry[1].append(colname)

        constraints_by_table: dict[str, list[TableConstraint]] = {}
        for tname, c_dict in pks_by_table.items():
            for cname, (ctype, cols) in c_dict.items():
                ctype_str: Literal["primary_key", "unique"] = (
                    "primary_key" if ctype == "P" else "unique"
                )
                constraints_by_table.setdefault(tname, []).append(
                    TableConstraint(
                        name=cname,
                        type=ctype_str,
                        columns=cols,
                    )
                )
        for tname, fks in fks_by_table.items():
            constraints_by_table.setdefault(tname, []).extend(fks)

        # 5. Fetch indexes
        cur.execute(
            """
            SELECT INDNAME, TABNAME, UNIQUERULE, COLNAMES
            FROM SYSCAT.INDEXES
            WHERE TABSCHEMA = ?
            ORDER BY TABNAME, INDNAME
            """,
            (schema,),
        )
        idx_rows = cur.fetchall()
        indexes_by_table: dict[str, list[TableIndex]] = {}
        for r in idx_rows:
            indname, tname, unique_rule, colnames = r
            cols = [c.strip("+ ") for c in colnames.split() if c.strip("+ ")]
            idx = TableIndex(
                name=indname,
                columns=cols,
                unique=unique_rule in ("P", "U"),
                partial=False,
            )
            indexes_by_table.setdefault(tname, []).append(idx)

        # Build TableMetadata
        tables: list[TableMetadata] = []
        for r in t_rows:
            _tschema, tname, _ttype, _comment = r
            tbl_cols = cols_by_table.get(tname, [])
            tbl_cons = constraints_by_table.get(tname, [])
            tbl_idxs = indexes_by_table.get(tname, [])
            t_fp = compute_sha256(
                f"{schema}.{tname}:"
                + ";".join(c.name for c in tbl_cols)
                + ":"
                + ";".join(c.name for c in tbl_cons)
                + ":"
                + ";".join(i.name for i in tbl_idxs)
            )
            tm = TableMetadata(
                name=tname,
                columns=tbl_cols,
                constraints=tbl_cons,
                indexes=tbl_idxs,
                object_fingerprint=t_fp,
                row_level_security=False,
            )
            tables.append(tm)

        # 6. Fetch views
        cur.execute(
            """
            SELECT VIEWNAME, TEXT
            FROM SYSCAT.VIEWS
            WHERE VIEWSCHEMA = ?
            ORDER BY VIEWNAME
            """,
            (schema,),
        )
        v_rows = cur.fetchall()
        views: list[ViewMetadata] = []
        for r in v_rows:
            vname, vtext = r
            v_fp = compute_sha256(f"{schema}.{vname}:{vtext}")
            vm = ViewMetadata(
                name=vname,
                columns=cols_by_table.get(vname, []),
                object_fingerprint=v_fp,
            )
            views.append(vm)

        # 7. Fetch routines
        routines: list[RoutineMetadata] = []
        with contextlib.suppress(Exception):
            cur.execute(
                """
                SELECT ROUTINENAME, ROUTINETYPE, TEXT
                FROM SYSCAT.ROUTINES
                WHERE ROUTINESCHEMA = ?
                ORDER BY ROUTINENAME
                """,
                (schema,),
            )
            for r in cur.fetchall():
                rname, rtype, rtext = r
                rkind: Literal["function", "procedure", "package"] = (
                    "procedure" if str(rtype).strip().upper() == "P" else "function"
                )
                r_src = rtext or rname
                r_hash = compute_sha256(r_src)
                r_fp = compute_sha256(f"{schema}.{rname}:{rkind}:{r_hash}")
                routines.append(
                    RoutineMetadata(
                        name=rname.strip(),
                        kind=rkind,
                        language="sql",
                        compile_status="valid",
                        source_hash=r_hash,
                        object_fingerprint=r_fp,
                    )
                )

        # 8. Fetch triggers
        triggers: list[TriggerMetadata] = []
        with contextlib.suppress(Exception):
            cur.execute(
                """
                SELECT TRIGNAME, TABNAME, TRIGTIME, TRIGEVENT, TEXT
                FROM SYSCAT.TRIGGERS
                WHERE TRIGSCHEMA = ?
                ORDER BY TRIGNAME
                """,
                (schema,),
            )
            for r in cur.fetchall():
                trigname, tabname, trigtime, trigevent, text = r
                ttime_str = str(trigtime).strip().upper()
                timing: Literal["before", "after", "instead_of"] = (
                    "before" if ttime_str == "B" else ("instead_of" if ttime_str == "I" else "after")
                )
                tev_str = str(trigevent).strip().upper()
                ev: Literal["insert", "update", "delete"] = (
                    "insert" if tev_str == "I" else ("delete" if tev_str == "D" else "update")
                )
                t_src = text or trigname
                t_hash = compute_sha256(t_src)
                t_fp = compute_sha256(f"{schema}.{trigname}:{tabname}:{timing}:{ev}:{t_hash}")
                triggers.append(
                    TriggerMetadata(
                        name=trigname.strip(),
                        table_name=tabname.strip(),
                        timing=timing,
                        events=[ev],
                        source_hash=t_hash,
                        object_fingerprint=t_fp,
                    )
                )

        # Deterministic SHA-256 composite fingerprint
        sig_parts = [
            f"{self.context.connection_id}:{schema}:",
            "tables:" + ";".join(f"{t.name}:{t.object_fingerprint}" for t in tables),
            "views:" + ";".join(f"{v.name}:{v.object_fingerprint}" for v in views),
            "routines:" + ";".join(f"{r.name}:{r.object_fingerprint}" for r in routines),
            "triggers:" + ";".join(f"{tr.name}:{tr.object_fingerprint}" for tr in triggers),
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


@dataclass
class Db2Diagnostics:
    """Diagnostic info for ibm_db and Db2 CLI driver."""

    driver_available: bool
    ibm_db_version: str
    healthy: bool
    message: str


def diagnose_db2_driver() -> Db2Diagnostics:
    """Diagnose ibm_db availability and embedded clidriver."""
    if ibm_db is None or ibm_db_dbi is None:
        return Db2Diagnostics(
            driver_available=False,
            ibm_db_version="not installed",
            healthy=False,
            message="ibm_db and ibm_db_dbi modules are not installed",
        )
    ver = getattr(ibm_db, "__version__", "3.3.0")
    return Db2Diagnostics(
        driver_available=True,
        ibm_db_version=ver,
        healthy=True,
        message=f"ibm_db {ver} installed and functional",
    )


def diagnose_db2_connection(config: Db2ConnectionConfig) -> EngineHealth:
    """Test Db2 connectivity and latency via lightweight probe query."""
    t0 = time.perf_counter()
    try:
        conn = ibm_db_dbi.connect(config.to_connection_string(), "", "")
        cur = conn.cursor()
        cur.execute("SELECT SERVICE_LEVEL FROM TABLE(SYSPROC.ENV_GET_INST_INFO())")
        row = cur.fetchone()
        version_str = str(row[0]) if row else "IBM Db2"
        conn.close()
        dur = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=True,
            latency_ms=round(dur, 2),
            message=f"Connected to IBM Db2: {version_str}",
            server_version=version_str,
        )
    except Exception as exc:
        dur = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=False,
            latency_ms=round(dur, 2),
            message=f"IBM Db2 connection failed: {exc}",
        )
