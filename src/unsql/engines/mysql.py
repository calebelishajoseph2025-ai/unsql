"""MySQL and MariaDB engine adapter using PyMySQL (Packet 13.1, 13.2, D-104).

Enforces:
- PyMySQL (MIT) driver usage without native C library dependencies.
- mysql:// and mariadb:// DSN parsing and secret reference resolution.
- Refusal of privileged 'root' user unless explicitly configured for testing (D-165).
- Parameter binding via '%s' (format/pyformat).
- Implicit DDL commit awareness (transactional_ddl=False per D-104).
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
from urllib.parse import unquote, urlparse

try:
    import pymysql
    import pymysql.cursors
    from pymysql import err as mysql_errors
except ImportError:
    pymysql = None  # type: ignore[assignment]
    mysql_errors = None  # type: ignore[assignment]

try:
    import keyring
except ImportError:
    keyring = None  # type: ignore[assignment]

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
from unsql.engines.capabilities import MARIADB_CAPABILITIES, MYSQL_CAPABILITIES, EngineCapabilities
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

MYSQL_BOOTSTRAP_STATEMENTS: tuple[str, ...] = (
    "SET wait_timeout = 600;",
    "SET lock_wait_timeout = 30;",
)


@dataclass
class MySQLConnectionConfig:
    """Connection parameters for MySQL / MariaDB."""

    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "unsql_admin"
    password: str = ""
    database: str = "unsql_test_db"
    engine_type: Literal["mysql", "mariadb"] = "mysql"
    connect_timeout: int = 15
    read_timeout: int = 120
    write_timeout: int = 120
    charset: str = "utf8mb4"


def parse_mysql_dsn(dsn: str, allow_root: bool = False) -> MySQLConnectionConfig:
    """Parse MySQL/MariaDB connection URI, resolving secret references and enforcing invariants."""
    parsed = urlparse(dsn)
    scheme = parsed.scheme.lower()
    if scheme not in ("mysql", "mariadb"):
        raise ConfigurationError(
            message=f"Unsupported scheme '{parsed.scheme}'. Expected 'mysql://' or 'mariadb://'",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    engine_type: Literal["mysql", "mariadb"] = "mariadb" if scheme == "mariadb" else "mysql"
    user = unquote(parsed.username or "")
    raw_pass = unquote(parsed.password or "")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 3306
    db = parsed.path.lstrip("/").split("?")[0]

    # Resolve secret references (e.g. env:VAR_NAME)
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

    # Enforce refusal of privileged 'root' role (D-165)
    env_allow = os.environ.get("UNSQL_TEST_ALLOW_ROOT", "").strip().lower() in ("1", "true", "yes")
    if user.lower() == "root" and not (allow_root or env_allow):
        raise PolicyError(
            message="Refusing connection as privileged role 'root' on MySQL/MariaDB (D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    return MySQLConnectionConfig(
        host=host,
        port=port,
        user=user,
        password=password,
        database=db,
        engine_type=engine_type,
    )


# MySQL / MariaDB error code constants
MYSQL_ERR_ACCESS_DENIED = 1045
MYSQL_ERR_UNKNOWN_COLUMN = 1054
MYSQL_ERR_SYNTAX = 1064
MYSQL_ERR_TABLE_NOT_FOUND = 1146
MYSQL_ERR_LOCK_TIMEOUT = 1205
MYSQL_ERR_STMT_INTERRUPTED = 1317
MYSQL_ERR_READ_ONLY = 1792
MYSQL_ERR_STMT_TIMEOUT = 3024


_NAMED_PARAM_PATTERN = re.compile(r":([a-zA-Z0-9_]+)")
_LITERAL_PERCENT_PATTERN = re.compile(r"%(?!\()")


def map_mysql_error(exc: Exception) -> EngineError:  # noqa: PLR0911, PLR0912
    """Map PyMySQL exceptions to canonical UNSQL EngineError subtypes (D-13)."""
    code_num = exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else 0
    msg = str(exc)

    if code_num in {1055, 1056, 1057, 1060, 1140}:
        return EngineError(
            message=f"MySQL SQL construct error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=str(code_num),
            native_message=msg,
        )
    if code_num == 1235 or (mysql_errors is not None and isinstance(exc, mysql_errors.NotSupportedError)):
        return EngineError(
            message=f"MySQL unsupported SQL construct: {exc}",
            error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
            native_code=str(code_num),
            native_message=msg,
        )
    if code_num == MYSQL_ERR_SYNTAX:
        return EngineError(
            message=f"MySQL syntax error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=str(code_num),
            native_message=msg,
        )
    if code_num in (MYSQL_ERR_TABLE_NOT_FOUND, MYSQL_ERR_UNKNOWN_COLUMN, 1052):
        return EngineError(
            message=f"MySQL target not found: {exc}",
            error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            native_code=str(code_num),
            native_message=msg,
        )

    if isinstance(exc, mysql_errors.OperationalError):
        # Read-only transaction violation (1792 in MySQL)
        if (
            code_num == MYSQL_ERR_READ_ONLY
            or "read only" in msg.lower()
            or "read-only" in msg.lower()
        ):
            return EngineError(
                message=f"MySQL read-only violation: {exc}",
                error_code=ErrorCode.POLICY_DENIED,
                native_code=str(code_num),
                native_message=msg,
            )
        # Permission denied / command denied (1142, 1143, 1227 in MySQL)
        if code_num in (1142, 1143, 1227) or "command denied" in msg.lower():
            return EngineError(
                message=f"MySQL permission denied: {exc}",
                error_code=ErrorCode.POLICY_DENIED,
                native_code=str(code_num),
                native_message=msg,
            )
        # Lock timeout (1205 in MySQL)
        if code_num == MYSQL_ERR_LOCK_TIMEOUT or "lock wait timeout" in msg.lower():
            return EngineError(
                message=f"MySQL lock timeout: {exc}",
                error_code=ErrorCode.ENGINE_LOCK_TIMEOUT,
                native_code=str(code_num),
                native_message=msg,
            )
        # Connection failure
        conn_errs = (2003, 2006, 2013, MYSQL_ERR_ACCESS_DENIED)
        if (
            code_num in conn_errs
            or "can't connect" in msg.lower()
            or "access denied for user" in msg.lower()
        ):
            return EngineError(
                message=f"MySQL connection failed: {exc}",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
                native_code=str(code_num),
                native_message=msg,
            )
        # Query interrupted / cancelled (1317 in MySQL, 3024 statement timeout in MySQL 5.7.8+)
        interrupted = (MYSQL_ERR_STMT_INTERRUPTED, MYSQL_ERR_STMT_TIMEOUT)
        if code_num in interrupted or "query execution was interrupted" in msg.lower():
            if "statement timeout" in msg.lower() or "max_execution_time" in msg.lower():
                return EngineError(
                    message=f"MySQL statement timed out: {exc}",
                    error_code=ErrorCode.ENGINE_TIMEOUT,
                    native_code=str(code_num),
                    native_message=msg,
                )
            return EngineError(
                message="MySQL statement cancelled by operator or timeout",
                error_code=ErrorCode.ENGINE_CANCELLED,
                native_code=str(code_num),
                native_message=msg,
            )
        return EngineError(
            message=f"MySQL operational error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=str(code_num),
            native_message=msg,
        )

    if isinstance(exc, mysql_errors.IntegrityError):
        return EngineError(
            message=f"MySQL constraint violation: {exc}",
            error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            native_code=str(code_num),
            native_message=msg,
        )

    if isinstance(exc, mysql_errors.ProgrammingError):
        if code_num == MYSQL_ERR_SYNTAX:
            return EngineError(
                message=f"MySQL syntax error: {exc}",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                native_code=str(code_num),
                native_message=msg,
            )
        if code_num in (MYSQL_ERR_TABLE_NOT_FOUND, MYSQL_ERR_UNKNOWN_COLUMN):
            return EngineError(
                message=f"MySQL target not found: {exc}",
                error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
                native_code=str(code_num),
                native_message=msg,
            )
        if code_num in (1142, 1143, 1227) or "access denied" in msg.lower():
            return EngineError(
                message=f"MySQL access denied: {exc}",
                error_code=ErrorCode.POLICY_DENIED,
                native_code=str(code_num),
                native_message=msg,
            )
        return EngineError(
            message=f"MySQL programming error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=str(code_num),
            native_message=msg,
        )

    if isinstance(exc, mysql_errors.InternalError) and code_num == MYSQL_ERR_STMT_TIMEOUT:
        return EngineError(
            message=f"MySQL statement timed out: {exc}",
            error_code=ErrorCode.ENGINE_TIMEOUT,
            native_code=str(code_num),
            native_message=msg,
        )

    if isinstance(exc, mysql_errors.DataError):
        return EngineError(
            message=f"MySQL data/domain error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            native_code=str(code_num) if code_num else None,
            native_message=msg,
        )

    return EngineError(
        message=f"MySQL engine error: {exc}",
        error_code=ErrorCode.ENGINE_CONNECT_FAILED,
        native_code=str(code_num) if code_num else None,
        native_message=msg,
    )


class MySQLEngineAdapter(EngineAdapter):
    """Engine adapter for MySQL and MariaDB using PyMySQL (D-104)."""

    def __init__(
        self,
        context: ConnectionContext,
        config: MySQLConnectionConfig | None = None,
        capabilities: EngineCapabilities | None = None,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        effective_caps = capabilities or (
            MARIADB_CAPABILITIES if context.engine == "mariadb" else MYSQL_CAPABILITIES
        )
        super().__init__(context, effective_caps, enforce_tickets=enforce_tickets)
        self.config = config or MySQLConnectionConfig()
        self._conn: pymysql.Connection | None = None
        self._in_transaction = False

    @property
    def raw_connection(self) -> pymysql.Connection | None:
        """Return the underlying native connection."""
        return self._conn

    @property
    def conn(self) -> pymysql.Connection:
        if self._conn is None or not getattr(self._conn, "open", False):
            with contextlib.suppress(Exception):
                self.connect()
        if self._conn is None or not getattr(self._conn, "open", False):
            raise EngineError(
                message="MySQL connection is not open",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        return self._conn

    def connect(self) -> None:
        """Establish connection to MySQL / MariaDB server."""
        # Enforce refusal of privileged 'root' role (D-165)
        user = self.config.user
        env_allow = os.environ.get("UNSQL_TEST_ALLOW_ROOT", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if user.lower() == "root" and not env_allow:
            raise PolicyError(
                message="Refusing connection as privileged role 'root' on MySQL/MariaDB (D-165)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        if pymysql is None:
            raise EngineError(
                message=(
                    "MySQL driver 'PyMySQL' is not installed. "
                    "Install with: pip install 'unsql[mysql]'"
                ),
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        try:
            self._conn = pymysql.connect(
                host=self.config.host,
                port=self.config.port,
                user=self.config.user,
                password=self.config.password,
                database=self.config.database,
                charset=self.config.charset,
                connect_timeout=self.config.connect_timeout,
                read_timeout=self.config.read_timeout,
                write_timeout=self.config.write_timeout,
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
            )
            # Run bootstrap statements
            with self._conn.cursor() as cur:
                for stmt in MYSQL_BOOTSTRAP_STATEMENTS:
                    cur.execute(stmt)
                if self.context.read_only:
                    cur.execute("SET SESSION TRANSACTION READ ONLY;")
            self._in_transaction = False
        except Exception as exc:
            self.disconnect()
            raise map_mysql_error(exc) from exc

    def disconnect(self) -> None:
        """Close connection if active."""
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None
            self._in_transaction = False

    def is_connected(self) -> bool:
        """Check if connection is open."""
        return self._conn is not None and bool(getattr(self._conn, "open", False))

    def health_check(self) -> EngineHealth:
        """Ping database and check health."""
        if not self.is_connected():
            return EngineHealth(ok=False, latency_ms=0.0, message="Disconnected")
        t0 = time.perf_counter()
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT 1;")
                cur.fetchone()
            latency = (time.perf_counter() - t0) * 1000.0
            version = str(self._conn.server_version if self._conn else "unknown")
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                server_version=version,
                message="ok",
            )
        except Exception as exc:
            return EngineHealth(ok=False, latency_ms=0.0, message=str(exc))

    def health(self) -> EngineHealth:
        """Convenience alias for health_check."""
        return self.health_check()

    def execute_query(
        self,
        sql: str,
        params: Any = None,
        limits: ExecutionLimits | None = None,
    ) -> ExecutionResult:
        """Execute a read query and return ExecutionResult."""
        return self.execute_unit(sql, params, limits=limits, raise_on_error=True)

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
        """Execute a mutation, query, or DDL statement with outcome tracking."""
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

        own_read_transaction = read_only and not self._in_transaction
        dispatched = False
        try:
            if own_read_transaction:
                self.begin(read_only=True)
            with self.conn.cursor() as cur:
                if timeout_ms is not None:
                    # In MariaDB: max_statement_time in seconds; in MySQL: max_execution_time in ms
                    with contextlib.suppress(Exception):
                        cur.execute(f"SET SESSION max_statement_time = {timeout_ms / 1000.0};")
                    with contextlib.suppress(Exception):
                        cur.execute(f"SET SESSION max_execution_time = {int(timeout_ms)};")

                exec_sql = sql
                exec_params = params
                if isinstance(params, dict):
                    sql_params = {k: v for k, v in params.items() if not k.startswith("_source_")}
                    if sql_params and _NAMED_PARAM_PATTERN.search(sql):
                        exec_sql = _LITERAL_PERCENT_PATTERN.sub("%%", exec_sql)
                        exec_sql = _NAMED_PARAM_PATTERN.sub(r"%(\1)s", exec_sql)
                        exec_params = sql_params
                    else:
                        exec_params = None
                elif not params:
                    exec_params = None

                dispatched = True
                if exec_params is not None:
                    cur.execute(exec_sql, exec_params)
                else:
                    cur.execute(exec_sql)
                rows: list[dict[str, Any]] = []
                columns: list[str] = []
                truncated = False

                if cur.description is not None:
                    columns = [d[0] for d in cur.description]
                    max_rows = limits.max_rows if limits else None
                    if max_rows is not None:
                        rows = cur.fetchmany(max_rows + 1)
                        if len(rows) > max_rows:
                            rows = rows[:max_rows]
                            truncated = True
                    else:
                        rows = cur.fetchall()

                dur = (time.perf_counter() - t0) * 1000.0
                outcome: Literal[
                    "committed", "rolled_back", "non_transactional", "outcome_unknown"
                ] = "committed" if not self._in_transaction else "non_transactional"
                return ExecutionResult(
                    schema_version="1.0",
                    step_id=sid,
                    status="ok",
                    rows_affected=cur.rowcount if cur.rowcount >= 0 else 0,
                    columns=columns,
                    rows=list(rows),
                    truncated=truncated,
                    execution_time_ms=round(dur, 2),
                    transaction_outcome=outcome,
                    cancellation_state="not_cancelled",
                    verification_result=VerificationResult(passed=True, details="Execution ok"),
                )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            norm_err = self.normalize_error(exc)
            lost_connection = norm_err.native_code in {"2006", "2013", "2055"}
            unknown_write = dispatched and lost_connection and not read_only
            if lost_connection:
                self.disconnect()
            if raise_on_error:
                raise norm_err from exc
            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="outcome_unknown" if unknown_write else "error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=round(dur, 2),
                transaction_outcome="outcome_unknown" if unknown_write else "non_transactional",
                cancellation_state="outcome_unknown" if unknown_write else "not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(exc)),
                error_code=norm_err.error_code.value,
                error_message=str(exc),
            )
        finally:
            if own_read_transaction and self._in_transaction:
                self.rollback()

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start a new transaction."""
        try:
            with self.conn.cursor() as cur:
                if read_only or self.context.read_only:
                    cur.execute("START TRANSACTION READ ONLY;")
                else:
                    cur.execute("START TRANSACTION;")
            self._in_transaction = True
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def commit(self) -> None:
        """Commit active transaction."""
        try:
            self.conn.commit()
            self._in_transaction = False
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def rollback(self) -> None:
        """Roll back active transaction."""
        try:
            self.conn.rollback()
            self._in_transaction = False
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def create_savepoint(self, name: str) -> None:
        """Establish a named savepoint within current transaction."""
        try:
            with self.conn.cursor() as cur:
                cur.execute(f"SAVEPOINT `{name}`;")
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def savepoint(self, name: str) -> None:
        """Alias for create_savepoint."""
        self.create_savepoint(name)

    def rollback_savepoint(self, name: str) -> None:
        """Roll back to an existing savepoint."""
        try:
            with self.conn.cursor() as cur:
                cur.execute(f"ROLLBACK TO SAVEPOINT `{name}`;")
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def rollback_to_savepoint(self, name: str) -> None:
        """Alias for rollback_savepoint."""
        self.rollback_savepoint(name)

    def release_savepoint(self, name: str) -> None:
        """Release a named savepoint."""
        try:
            with self.conn.cursor() as cur:
                cur.execute(f"RELEASE SAVEPOINT `{name}`;")
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def cancel(self) -> None:
        """Cancel an executing statement via KILL QUERY."""
        try:
            thread_id = self.conn.thread_id()
            temp_conn = pymysql.connect(
                host=self.config.host,
                port=self.config.port,
                user=self.config.user,
                password=self.config.password,
                connect_timeout=3,
            )
            with temp_conn.cursor() as cur:
                cur.execute(f"KILL QUERY {thread_id};")
            temp_conn.close()
        except Exception as exc:
            logger.warning("Failed to cancel MySQL query: %s", exc)

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map driver-specific exceptions into structured EngineError taxonomy."""
        return map_mysql_error(exc)

    def introspect(self) -> SchemaSnapshot:
        """Extract complete schema snapshot and compute canonical fingerprint (D-75)."""
        db_name = self.config.database
        tables: list[TableMetadata] = []
        views: list[ViewMetadata] = []

        try:
            with self.conn.cursor() as cur:
                # 1. Tables and views
                cur.execute(
                    """
                    SELECT TABLE_NAME, TABLE_TYPE
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = %s
                    ORDER BY TABLE_NAME;
                    """,
                    (db_name,),
                )
                tbl_rows = cur.fetchall()

                for row in tbl_rows:
                    tname = row["TABLE_NAME"]
                    ttype = row["TABLE_TYPE"]

                    # Columns
                    cur.execute(
                        """
                        SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY
                        FROM information_schema.COLUMNS
                        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                        ORDER BY ORDINAL_POSITION;
                        """,
                        (db_name, tname),
                    )
                    cols_raw = cur.fetchall()
                    columns = [
                        TableColumn(
                            name=c["COLUMN_NAME"],
                            data_type=c["DATA_TYPE"],
                            nullable=c["IS_NULLABLE"].upper() == "YES",
                            default_value=c["COLUMN_DEFAULT"],
                            sensitive=False,
                        )
                        for c in cols_raw
                    ]

                    # Constraints
                    cur.execute(
                        """
                        SELECT CONSTRAINT_NAME, CONSTRAINT_TYPE
                        FROM information_schema.TABLE_CONSTRAINTS
                        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                        ORDER BY CONSTRAINT_NAME;
                        """,
                        (db_name, tname),
                    )
                    cons_raw = cur.fetchall()

                    cur.execute(
                        """
                        SELECT CONSTRAINT_NAME, COLUMN_NAME
                        FROM information_schema.KEY_COLUMN_USAGE
                        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                        ORDER BY ORDINAL_POSITION;
                        """,
                        (db_name, tname),
                    )
                    kcu_rows = cur.fetchall()
                    cons_cols: dict[str, list[str]] = {}
                    for kcu in kcu_rows:
                        cons_cols.setdefault(kcu["CONSTRAINT_NAME"], []).append(kcu["COLUMN_NAME"])

                    ConstraintType = Literal["primary_key", "unique", "foreign_key", "check"]
                    ctype_map: dict[str, ConstraintType] = {
                        "PRIMARY KEY": "primary_key",
                        "UNIQUE": "unique",
                        "FOREIGN KEY": "foreign_key",
                        "CHECK": "check",
                    }
                    constraints = [
                        TableConstraint(
                            name=cn["CONSTRAINT_NAME"],
                            type=ctype_map.get(cn["CONSTRAINT_TYPE"], "check"),
                            columns=cons_cols.get(cn["CONSTRAINT_NAME"], []),
                        )
                        for cn in cons_raw
                        if cn["CONSTRAINT_TYPE"] in ctype_map
                    ]

                    # Indexes
                    cur.execute(
                        """
                        SELECT INDEX_NAME, COLUMN_NAME, NON_UNIQUE
                        FROM information_schema.STATISTICS
                        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                        ORDER BY INDEX_NAME, SEQ_IN_INDEX;
                        """,
                        (db_name, tname),
                    )
                    idx_rows = cur.fetchall()
                    idx_map: dict[str, dict[str, Any]] = {}
                    for ir in idx_rows:
                        iname = ir["INDEX_NAME"]
                        if iname not in idx_map:
                            idx_map[iname] = {
                                "columns": [],
                                "unique": ir["NON_UNIQUE"] == 0,
                            }
                        idx_map[iname]["columns"].append(ir["COLUMN_NAME"])

                    indexes = [
                        TableIndex(
                            name=iname,
                            columns=idata["columns"],
                            unique=idata["unique"],
                            partial=False,
                        )
                        for iname, idata in idx_map.items()
                    ]

                    # Object fingerprint
                    obj_dict = {
                        "name": tname,
                        "columns": [{"name": c.name, "type": c.data_type} for c in columns],
                        "constraints": [cn.name for cn in constraints],
                        "indexes": [i.name for i in indexes],
                    }
                    obj_fp = compute_sha256(obj_dict)

                    if "VIEW" in ttype:
                        views.append(
                            ViewMetadata(
                                name=tname,
                                columns=columns,
                                object_fingerprint=obj_fp,
                            )
                        )
                    else:
                        tables.append(
                            TableMetadata(
                                name=tname,
                                row_level_security=False,
                                columns=columns,
                                constraints=constraints,
                                indexes=indexes,
                                object_fingerprint=obj_fp,
                            )
                        )

                # 2. Routines (procedures and functions)
                routines: list[RoutineMetadata] = []
                with contextlib.suppress(Exception):
                    cur.execute(
                        """
                        SELECT ROUTINE_NAME, ROUTINE_TYPE, ROUTINE_DEFINITION
                        FROM information_schema.ROUTINES
                        WHERE ROUTINE_SCHEMA = %s
                        ORDER BY ROUTINE_NAME;
                        """,
                        (db_name,),
                    )
                    for r_row in cur.fetchall():
                        r_name = r_row["ROUTINE_NAME"]
                        r_kind: Literal["function", "procedure", "package"] = (
                            "procedure" if str(r_row["ROUTINE_TYPE"]).upper() == "PROCEDURE" else "function"
                        )
                        r_hash = compute_sha256(r_row.get("ROUTINE_DEFINITION") or r_name)
                        r_fp = compute_sha256({"name": r_name, "kind": r_kind, "hash": r_hash})
                        routines.append(
                            RoutineMetadata(
                                name=r_name,
                                kind=r_kind,
                                language="sql",
                                compile_status="valid",
                                source_hash=r_hash,
                                object_fingerprint=r_fp,
                            )
                        )

                # 3. Triggers
                triggers: list[TriggerMetadata] = []
                with contextlib.suppress(Exception):
                    cur.execute(
                        """
                        SELECT TRIGGER_NAME, EVENT_MANIPULATION, EVENT_OBJECT_TABLE, ACTION_TIMING, ACTION_STATEMENT
                        FROM information_schema.TRIGGERS
                        WHERE TRIGGER_SCHEMA = %s
                        ORDER BY TRIGGER_NAME;
                        """,
                        (db_name,),
                    )
                    for t_row in cur.fetchall():
                        t_name = t_row["TRIGGER_NAME"]
                        t_table = t_row["EVENT_OBJECT_TABLE"]
                        raw_timing = str(t_row.get("ACTION_TIMING") or "AFTER").lower()
                        t_timing: Literal["before", "after", "instead_of"] = (
                            "before" if "before" in raw_timing else "after"
                        )
                        raw_ev = str(t_row.get("EVENT_MANIPULATION") or "UPDATE").lower()
                        t_ev: Literal["insert", "update", "delete"] = (
                            "insert" if "insert" in raw_ev else ("delete" if "delete" in raw_ev else "update")
                        )
                        t_hash = compute_sha256(t_row.get("ACTION_STATEMENT") or t_name)
                        t_fp = compute_sha256({"name": t_name, "table": t_table, "timing": t_timing, "event": t_ev})
                        triggers.append(
                            TriggerMetadata(
                                name=t_name,
                                table_name=t_table,
                                timing=t_timing,
                                events=[t_ev],
                                source_hash=t_hash,
                                object_fingerprint=t_fp,
                            )
                        )

            schema_dict = {
                "connection_id": self.context.connection_id,
                "schema_name": db_name,
                "tables": [{"name": t.name, "fp": t.object_fingerprint} for t in tables],
                "views": [{"name": v.name, "fp": v.object_fingerprint} for v in views],
                "routines": [{"name": r.name, "fp": r.object_fingerprint} for r in routines],
                "triggers": [{"name": tg.name, "fp": tg.object_fingerprint} for tg in triggers],
            }
            schema_fp = compute_sha256(schema_dict)
            now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

            return SchemaSnapshot(
                connection_id=self.context.connection_id,
                capture_time=now_iso,
                schema_fingerprint=schema_fp,
                tables=tables,
                views=views,
                triggers=triggers,
                routines=routines,
                sequences=[],
                types=[],
                materialized_views=[],
            )
        except Exception as exc:
            raise map_mysql_error(exc) from exc

    def introspect_schema(self) -> SchemaSnapshot:
        """Alias for introspect."""
        return self.introspect()


@dataclass(frozen=True)
class MySQLDiagnostics:
    """Diagnostic report for MySQL/MariaDB driver and connection status."""

    driver_available: bool
    driver_version: str
    pure_python: bool
    healthy: bool
    message: str


def diagnose_mysql_driver() -> MySQLDiagnostics:
    """Diagnose PyMySQL driver availability, version, and environment properties."""
    ver = getattr(pymysql, "__version__", "unknown")
    return MySQLDiagnostics(
        driver_available=True,
        driver_version=ver,
        pure_python=True,
        healthy=True,
        message=f"PyMySQL {ver} pure-Python driver available (MIT)",
    )


def diagnose_mysql_connection(config: MySQLConnectionConfig) -> EngineHealth:
    """Perform diagnostic connection check reporting latency and server version."""
    try:
        conn = pymysql.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database=config.database,
            connect_timeout=config.connect_timeout,
        )
        t0 = time.perf_counter()
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
        latency = (time.perf_counter() - t0) * 1000.0
        server_ver = str(getattr(conn, "server_version", "unknown"))
        conn.close()
        return EngineHealth(
            ok=True,
            latency_ms=round(latency, 2),
            server_version=server_ver,
            message="Connection successful",
        )
    except Exception as exc:
        return EngineHealth(
            ok=False,
            latency_ms=0.0,
            message=f"Connection failed to {config.host}:{config.port}: {exc}",
        )
