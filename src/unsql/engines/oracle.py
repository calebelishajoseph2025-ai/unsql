"""Oracle database engine adapter powered by python-oracledb in thin mode.

Implements EngineAdapter contract for Oracle Database:
(INV-02, INV-08, INV-09, D-131, D-132, D-133, D-134, D-145, D-163, D-165).
- Pure python thin mode (no instant client required).
- Honest capability matrix: ddl_rollback=False, preview_rollback_safe=False.
- Read enforcement via SET TRANSACTION READ ONLY (D-132).
- Session tagging with DBMS_APPLICATION_INFO (D-130, D-134).
- Safe parameter binding (:name) and plan inspection (EXPLAIN PLAN / PLAN_TABLE).
- Precludes DBMS_SQL.PARSE on DDL (which executes DDL in Oracle).
- Captures DBMS_OUTPUT with GET_LINES, capped and redacted (D-123).
- Full schema introspection across ALL_* catalog views.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
from typing import Any, Literal
from urllib.parse import unquote, urlparse

try:
    import oracledb
except ImportError:
    oracledb = None  # type: ignore[assignment]

from unsql.config.loader import resolve_secret_reference
from unsql.domain.contracts import (
    ConnectionContext,
    ExecutionResult,
    MaterializedViewMetadata,
    RoutineMetadata,
    SchemaSnapshot,
    SequenceMetadata,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
    TypeMetadata,
    VerificationResult,
    ViewMetadata,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.redaction import Redactor
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import ORACLE_CAPABILITIES
from unsql.engines.execution import (
    DEFAULT_LIMITS,
    ExecutionLimits,
    format_cell_value,
)

logger = logging.getLogger(__name__)

ORACLE_BOOTSTRAP_STATEMENTS: tuple[str, ...] = (
    "BEGIN DBMS_APPLICATION_INFO.SET_MODULE('UNSQL', 'core'); END;",
)

FORBIDDEN_ORACLE_USERS = {"SYS", "SYSTEM", "SYSDBA", "SYSOPER"}
_NAMED_PARAM_PATTERN = re.compile(r":([a-zA-Z0-9_]+)")
MAX_DBMS_OUTPUT_BYTES = 64 * 1024


def _parse_host_port(host_port: str) -> tuple[str, int]:
    if ":" in host_port:
        h, p = host_port.split(":", 1)
        host = h or "localhost"
        try:
            port = int(p)
        except ValueError:
            port = 1521
        return host, port
    return host_port or "localhost", 1521


def parse_oracle_dsn(  # noqa: PLR0912
    dsn: str,
    secret_references: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Parse Oracle Easy Connect or URL connection string and resolve secrets (D-131, D-33)."""
    clean_dsn = dsn.strip()
    user: str = ""
    password: str = ""
    host: str = "localhost"
    port: int = 1521
    service_name: str = "FREEPDB1"

    if clean_dsn.startswith("oracle://"):
        parsed = urlparse(clean_dsn)
        user = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
        host = parsed.hostname or "localhost"
        port = parsed.port or 1521
        path = parsed.path.lstrip("/")
        service_name = path or "FREEPDB1"
    elif "@" in clean_dsn:
        user_part, target_part = clean_dsn.split("@", 1)
        if ":" in user_part:
            user, password = user_part.split(":", 1)
        elif "/" in user_part:
            user, password = user_part.split("/", 1)
        else:
            user = user_part

        if "/" in target_part:
            host_port, service_name = target_part.split("/", 1)
        elif ":" in target_part and not target_part.split(":", 1)[1].isdigit():
            host_port, service_name = target_part.split(":", 1)
        else:
            host_port = target_part

        host, port = _parse_host_port(host_port)
    else:
        if "/" in clean_dsn:
            host_port, service_name = clean_dsn.split("/", 1)
        else:
            host_port = clean_dsn
        host, port = _parse_host_port(host_port)

    # Resolve password from secret reference if needed
    secret_refs = secret_references or {}
    if not password and "password" in secret_refs:
        password = resolve_secret_reference(secret_refs["password"])
    elif password.startswith(("env:", "keyring:")):
        password = resolve_secret_reference(password)

    # Reject privileged accounts fail-closed per D-163, D-165, AGENTS.md rule 8
    if user.upper() in FORBIDDEN_ORACLE_USERS:
        raise EngineError(
            f"Connection refused: Connecting as privileged user '{user}' is strictly forbidden "
            "(D-163, D-165, AGENTS.md rule 8). Connect as a dedicated non-privileged test user.",
            error_code=ErrorCode.POLICY_DENIED,
            details={"user": user, "forbidden": sorted(FORBIDDEN_ORACLE_USERS)},
        )

    return {
        "user": user,
        "password": password,
        "host": host,
        "port": port,
        "service_name": service_name,
    }


class OracleEngineAdapter(EngineAdapter):
    """Oracle Database engine adapter powered by python-oracledb in thin mode (D-131)."""

    def __init__(
        self,
        context: ConnectionContext,
        *,
        enforce_tickets: bool = False,
        config: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(context, ORACLE_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._conn: oracledb.Connection | None = None
        self._in_transaction: bool = False
        self._savepoint_stack: list[str] = []
        self._parsed_config = config

    @property
    def raw_connection(self) -> oracledb.Connection | None:
        """Return the underlying oracledb connection."""
        return self._conn

    def _get_config(self) -> dict[str, Any]:
        if self._parsed_config is None:
            self._parsed_config = parse_oracle_dsn(
                self.context.database_name,
                self.context.secret_references,
            )
        return self._parsed_config

    def connect(self) -> None:
        """Establish native Oracle thin connection and execute bootstrap statements."""
        if self._conn is not None:
            return

        if oracledb is None:
            raise EngineError(
                "Optional extra 'oracle' is required to connect to Oracle databases. "
                "Install it with: uv sync --extra oracle",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        cfg = self._get_config()
        try:
            self._conn = oracledb.connect(
                user=cfg["user"],
                password=cfg["password"],
                host=cfg["host"],
                port=cfg["port"],
                service_name=cfg["service_name"],
            )
            self._conn.autocommit = not self.context.read_only

            # Session tagging per D-130, D-134
            cur = self._conn.cursor()
            try:
                session_id = (
                    str(self.context.connection_id)
                    if getattr(self.context, "connection_id", None)
                    else "unsql"
                )
                cur.callproc("dbms_application_info.set_client_info", [session_id])
                cur.callproc("dbms_application_info.set_module", ["UNSQL", "core"])
            except Exception as exc:
                logger.debug("Failed to set session application info: %s", exc)

            # Enforce read-only transaction if configured
            if self.context.read_only:
                cur.execute("SET TRANSACTION READ ONLY")
            cur.close()

        except EngineError:
            self._conn = None
            raise
        except Exception as exc:
            self._conn = None
            raise EngineError(
                message=f"Oracle connection failed: {exc}",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
                details={
                    "host": cfg.get("host"),
                    "port": cfg.get("port"),
                    "service_name": cfg.get("service_name"),
                },
            ) from exc

    def disconnect(self) -> None:
        """Close native Oracle connection and reset transaction state."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception as exc:
                logger.warning("Error during Oracle disconnect: %s", exc)
            finally:
                self._conn = None
                self._in_transaction = False
                self._savepoint_stack.clear()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.disconnect()

    def is_connected(self) -> bool:
        """Return True if active connection is open."""
        return self._conn is not None

    def health_check(self) -> EngineHealth:
        """Issue ping query and return connection responsiveness."""
        if self._conn is None:
            return EngineHealth(ok=False, latency_ms=0.0, message="Not connected")
        start = time.perf_counter()
        try:
            cur = self._conn.cursor()
            cur.execute("SELECT 1 FROM dual")
            cur.fetchone()
            cur.close()
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                server_version=str(self._conn.version),
                message="ok",
            )
        except Exception as exc:
            return EngineHealth(ok=False, latency_ms=0.0, message=str(exc))

    def cancel(self) -> None:
        """Signal asynchronous driver cancellation (D-132)."""
        if self._conn is not None:
            try:
                self._conn.cancel()
            except Exception as exc:
                logger.warning("Error during Oracle cancellation: %s", exc)

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Begin an explicit database transaction."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.autocommit = False
        cur = self._conn.cursor()
        if read_only or self.context.read_only:
            cur.execute("SET TRANSACTION READ ONLY")
        cur.close()
        self._in_transaction = True

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    @property
    def is_in_transaction(self) -> bool:
        return self._in_transaction

    def commit(self) -> None:
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.commit()
        self._in_transaction = False
        self._conn.autocommit = True
        self._savepoint_stack.clear()

    def rollback(self) -> None:
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.rollback()
        self._in_transaction = False
        self._conn.autocommit = True
        self._savepoint_stack.clear()

    begin_transaction = begin
    commit_transaction = commit
    rollback_transaction = rollback

    def create_savepoint(self, savepoint_name: str) -> None:
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        cur = self._conn.cursor()
        cur.execute(f"SAVEPOINT {savepoint_name}")
        cur.close()
        self._savepoint_stack.append(savepoint_name)

    def rollback_savepoint(self, savepoint_name: str) -> None:
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        cur = self._conn.cursor()
        cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
        cur.close()
        if savepoint_name in self._savepoint_stack:
            idx = self._savepoint_stack.index(savepoint_name)
            self._savepoint_stack = self._savepoint_stack[: idx + 1]

    def release_savepoint(self, savepoint_name: str) -> None:
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        if savepoint_name in self._savepoint_stack:
            self._savepoint_stack.remove(savepoint_name)

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map native Oracle ORA error codes to canonical ErrorCode (D-131, D-132)."""
        msg = str(exc)
        code = self._map_oracle_error(exc)
        return EngineError(
            message=msg,
            error_code=code,
            native_code=None,
            native_message=msg,
        )

    def _map_oracle_error(self, exc: Exception) -> ErrorCode:  # noqa: PLR0911
        msg = str(exc)
        if "ORA-01456" in msg or "ORA-01031" in msg:
            return ErrorCode.POLICY_DENIED
        if "ORA-00942" in msg or "ORA-00904" in msg:
            return ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
        if any(f"ORA-009{i:02d}" in msg for i in range(40)) or any(
            diagnostic in msg
            for diagnostic in ("ORA-00979", "ORA-01436", "ORA-32039", "ORA-32041", "ORA-32044")
        ):
            return ErrorCode.ANALYSIS_UNPARSEABLE
        if "ORA-00001" in msg or "ORA-02291" in msg or "ORA-02292" in msg or "ORA-01400" in msg:
            return ErrorCode.ENGINE_CONSTRAINT_VIOLATION
        if "ORA-01013" in msg:
            return ErrorCode.ENGINE_CANCELLED
        if "ORA-00054" in msg:
            return ErrorCode.ENGINE_LOCK_TIMEOUT
        if "ORA-12154" in msg or "ORA-12541" in msg or "ORA-01017" in msg:
            return ErrorCode.ENGINE_CONNECT_FAILED
        return ErrorCode.ENGINE_UNKNOWN_OUTCOME

    def explain(self, sql: str, params: Any = None) -> str:
        """Execute EXPLAIN PLAN FOR query and return formatted execution plan (D-132)."""
        if self._conn is None:
            self.connect()
        if self._conn is None:
            raise EngineError(
                "Failed to connect to Oracle", error_code=ErrorCode.ENGINE_CONNECT_FAILED
            )

        clean_sql = sql.strip().rstrip(";")
        cur = self._conn.cursor()
        try:
            cur.execute(f"EXPLAIN PLAN FOR {clean_sql}")
            cur.execute("SELECT plan_table_output FROM table(dbms_xplan.display())")
            rows = cur.fetchall()
            lines = [r[0] for r in rows if r and r[0] is not None]
            return "\n".join(lines)
        finally:
            cur.close()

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
        """Execute a single statement or procedural unit on Oracle (D-70, D-131, D-132)."""
        sid = step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"
        start_time = time.perf_counter()

        if self._conn is None:
            self.connect()
        if self._conn is None:
            raise EngineError(
                "Failed to connect to Oracle", error_code=ErrorCode.ENGINE_CONNECT_FAILED
            )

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

        clean_sql = sql.strip()
        is_plsql = bool(
            re.search(
                r"^\s*(?:BEGIN|DECLARE|CREATE\s+(?:OR\s+REPLACE\s+)?(?:PROCEDURE|FUNCTION|PACKAGE|TRIGGER|TYPE))\b",
                clean_sql,
                re.IGNORECASE,
            )
        )
        # Strip trailing delimiters, SQL*Plus slashes, and whitespace
        clean_sql = re.sub(r"[;\s/]+$", "", clean_sql)
        if is_plsql:
            clean_sql = clean_sql + ";"

        is_block = clean_sql.upper().startswith(("BEGIN", "DECLARE"))

        own_read_transaction = read_only and not self._in_transaction and not self.context.read_only
        prev_call_timeout = getattr(self._conn, "call_timeout", 0)
        if timeout_ms is not None and timeout_ms > 0:
            self._conn.call_timeout = int(timeout_ms)
        cur = self._conn.cursor()
        effective_limits = limits or DEFAULT_LIMITS

        # Enable DBMS_OUTPUT for procedural blocks or calls (D-123)
        if is_block or clean_sql.upper().startswith("CALL"):
            try:
                cur.callproc("dbms_output.enable", [100000])
            except Exception as exc:
                logger.debug("Failed to enable dbms_output: %s", exc)

        try:
            if own_read_transaction:
                self.begin(read_only=True)
            exec_params: Any = params
            if isinstance(params, dict):
                exec_params = {}
                for k, v in params.items():
                    if not k.startswith("_source_"):
                        exec_params[k] = v
                        exec_params[k.upper()] = v
                        exec_params[k.lower()] = v

            if exec_params:
                cur.execute(clean_sql, exec_params)
            else:
                cur.execute(clean_sql)

            # Check for PL/SQL compilation errors on created procedural units
            create_prog_match = re.search(
                r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(PROCEDURE|FUNCTION|PACKAGE(?:\s+BODY)?|TRIGGER|TYPE)\s+(\w+)",
                clean_sql,
                re.IGNORECASE,
            )
            if create_prog_match:
                unit_kind = create_prog_match.group(1).upper()
                unit_name = create_prog_match.group(2).upper()
                chk_cur = self._conn.cursor()
                try:
                    chk_cur.execute(
                        "SELECT LINE, POSITION, TEXT FROM USER_ERRORS WHERE NAME = :name ORDER BY SEQUENCE",
                        {"name": unit_name},
                    )
                    err_rows = chk_cur.fetchall()
                    if err_rows:
                        err_text = "\n".join(f"Line {r[0]}:{r[1]} {r[2]}" for r in err_rows)
                        raise EngineError(
                            f"PL/SQL compilation error in {unit_kind} {unit_name}:\n{err_text}",
                            error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
                        )
                finally:
                    chk_cur.close()

            rows: list[dict[str, Any]] = []
            columns: list[str] = []
            truncated = False

            if cur.description is not None:
                columns = [col[0] for col in cur.description]
                max_rows = effective_limits.max_rows
                max_bytes = effective_limits.max_cell_bytes

                fetched = cur.fetchmany(max_rows + 1)
                if len(fetched) > max_rows:
                    truncated = True
                    fetched = fetched[:max_rows]

                for row_tuple in fetched:
                    row_dict: dict[str, Any] = {}
                    for col_name, val in zip(columns, row_tuple, strict=False):
                        formatted_val, cell_truncated = format_cell_value(val, max_bytes)
                        if cell_truncated:
                            truncated = True
                        row_dict[col_name] = formatted_val
                    rows.append(row_dict)

            rows_affected = cur.rowcount if cur.rowcount != -1 else len(rows)

            # Capture DBMS_OUTPUT lines
            notices: list[str] = []
            if is_block or clean_sql.upper().startswith("CALL"):
                redactor = Redactor()
                while True:
                    line_var = cur.var(str)
                    status_var = cur.var(int)
                    cur.callproc("dbms_output.get_line", [line_var, status_var])
                    if status_var.getvalue() != 0:
                        break
                    val = line_var.getvalue()
                    if val:
                        notices.append(redactor.scrub_string(val))
                    if sum(len(n) for n in notices) > MAX_DBMS_OUTPUT_BYTES:
                        break

            latency_ms = (time.perf_counter() - start_time) * 1000.0
            details_str = (
                f"Execution ok; notices: {'; '.join(notices)}" if notices else "Execution ok"
            )

            outcome: Literal["committed", "rolled_back", "non_transactional", "outcome_unknown"] = (
                "non_transactional" if read_only or self._in_transaction else "committed"
            )

            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="ok",
                rows_affected=rows_affected,
                columns=columns,
                rows=rows,
                truncated=truncated,
                execution_time_ms=round(latency_ms, 2),
                transaction_outcome=outcome,
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(
                    passed=True,
                    details=details_str,
                ),
            )

        except Exception as exc:
            latency_ms = (time.perf_counter() - start_time) * 1000.0
            norm_err = self.normalize_error(exc)

            if raise_on_error:
                raise norm_err from exc

            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=round(latency_ms, 2),
                transaction_outcome="rolled_back" if self._in_transaction else "non_transactional",
                cancellation_state="not_cancelled",
                error_code=norm_err.error_code.value,
                error_message=str(exc),
                verification_result=VerificationResult(
                    passed=False,
                    details=str(exc),
                ),
            )
        finally:
            if timeout_ms is not None and timeout_ms > 0:
                try:
                    self._conn.call_timeout = prev_call_timeout
                except Exception:
                    pass
            cur.close()
            if own_read_transaction and self._in_transaction:
                self.rollback()

    def introspect(self) -> SchemaSnapshot:
        """Extract schema metadata from ALL_* views limited to connected schema (D-132, D-145)."""
        if self._conn is None:
            self.connect()
        if self._conn is None:
            raise EngineError(
                "Failed to connect to Oracle", error_code=ErrorCode.ENGINE_CONNECT_FAILED
            )

        cfg = self._get_config()
        owner = (self.context.schema_name or cfg["user"]).upper()
        capture_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        cur = self._conn.cursor()

        try:
            tables = self._introspect_tables(cur, owner)
            views = self._introspect_views(cur, owner)
            triggers = self._introspect_triggers(cur, owner)
            routines = self._introspect_routines(cur, owner)
            sequences = self._introspect_sequences(cur, owner)
            types = self._introspect_types(cur, owner)
            mviews = self._introspect_mviews(cur, owner)

            schema_data = (
                f"{self.context.connection_id}:{owner}:"
                + "tables:"
                + ";".join(f"{t.name}:{t.object_fingerprint}" for t in tables)
                + "|views:"
                + ";".join(f"{v.name}:{v.object_fingerprint}" for v in views)
                + "|triggers:"
                + ";".join(f"{tr.name}:{tr.object_fingerprint}" for tr in triggers)
                + "|routines:"
                + ";".join(f"{r.name}:{r.object_fingerprint}" for r in routines)
                + "|sequences:"
                + ";".join(f"{s.name}:{s.object_fingerprint}" for s in sequences)
                + "|types:"
                + ";".join(f"{tp.name}:{tp.object_fingerprint}" for tp in types)
                + "|mviews:"
                + ";".join(f"{mv.name}:{mv.object_fingerprint}" for mv in mviews)
            )
            schema_fingerprint = hashlib.sha256(schema_data.encode()).hexdigest()

            return SchemaSnapshot(
                connection_id=self.context.connection_id,
                capture_time=capture_time,
                schema_fingerprint=schema_fingerprint,
                tables=tables,
                views=views,
                triggers=triggers,
                routines=routines,
                sequences=sequences,
                types=types,
                materialized_views=mviews,
            )
        finally:
            cur.close()

    def _introspect_tables(self, cur: oracledb.Cursor, owner: str) -> list[TableMetadata]:
        cur.execute(
            "SELECT table_name, column_name, data_type, nullable, data_default "
            "FROM all_tab_columns "
            "WHERE owner = :owner "
            "  AND table_name IN (SELECT table_name FROM all_tables WHERE owner = :owner) "
            "  AND table_name NOT IN (SELECT mview_name FROM all_mviews WHERE owner = :owner) "
            "ORDER BY table_name, column_id",
            owner=owner,
        )
        tables_map: dict[str, list[TableColumn]] = {}
        for t_name, c_name, d_type, nullable, d_default in cur.fetchall():
            tbl = t_name.upper()
            if tbl not in tables_map:
                tables_map[tbl] = []
            tables_map[tbl].append(
                TableColumn(
                    name=c_name,
                    data_type=d_type,
                    nullable=(nullable == "Y"),
                    default_value=str(d_default).strip() if d_default is not None else None,
                    sensitive=False,
                )
            )

        cur.execute(
            "SELECT c.table_name, c.constraint_name, c.constraint_type, "
            "       cc.column_name, r.table_name as ref_table "
            "FROM all_constraints c "
            "JOIN all_cons_columns cc ON c.owner = cc.owner "
            "  AND c.constraint_name = cc.constraint_name "
            "LEFT JOIN all_constraints r ON c.r_owner = r.owner "
            "  AND c.r_constraint_name = r.constraint_name "
            "WHERE c.owner = :owner "
            "ORDER BY c.table_name, c.constraint_name, cc.position",
            owner=owner,
        )
        cons_by_table: dict[str, list[TableConstraint]] = {}
        for t_name, c_name, c_type, col_name, ref_tbl in cur.fetchall():
            tbl = t_name.upper()
            if tbl not in cons_by_table:
                cons_by_table[tbl] = []
            type_label: Literal["primary_key", "unique", "foreign_key", "check"] = "check"
            if c_type == "P":
                type_label = "primary_key"
            elif c_type == "R":
                type_label = "foreign_key"
            elif c_type == "U":
                type_label = "unique"

            cons_by_table[tbl].append(
                TableConstraint(
                    name=c_name,
                    type=type_label,
                    columns=[col_name],
                    referenced_table=ref_tbl,
                )
            )

        cur.execute(
            "SELECT index_name, column_name "
            "FROM all_ind_columns "
            "WHERE index_owner = :owner "
            "ORDER BY index_name, column_position",
            owner=owner,
        )
        ind_cols: dict[str, list[str]] = {}
        for idx_name, col_name in cur.fetchall():
            ind_cols.setdefault(idx_name.upper(), []).append(col_name)

        cur.execute(
            "SELECT table_name, index_name, uniqueness "
            "FROM all_indexes "
            "WHERE owner = :owner "
            "ORDER BY table_name, index_name",
            owner=owner,
        )
        indexes_by_table: dict[str, list[TableIndex]] = {}
        for t_name, idx_name, uniq in cur.fetchall():
            tbl = t_name.upper()
            if tbl not in indexes_by_table:
                indexes_by_table[tbl] = []
            indexes_by_table[tbl].append(
                TableIndex(
                    name=idx_name,
                    columns=ind_cols.get(idx_name.upper(), []),
                    unique=(uniq == "UNIQUE"),
                    partial=False,
                )
            )

        table_metadata_list: list[TableMetadata] = []
        for t_name, cols in sorted(tables_map.items()):
            fp_data = f"{t_name}:" + ",".join(f"{c.name}:{c.data_type}:{c.nullable}" for c in cols)
            tbl_fp = hashlib.sha256(fp_data.encode()).hexdigest()
            table_metadata_list.append(
                TableMetadata(
                    name=t_name,
                    row_level_security=False,
                    columns=cols,
                    constraints=cons_by_table.get(t_name, []),
                    indexes=indexes_by_table.get(t_name, []),
                    object_fingerprint=tbl_fp,
                )
            )
        return table_metadata_list

    def _introspect_views(self, cur: oracledb.Cursor, owner: str) -> list[ViewMetadata]:
        cur.execute(
            "SELECT table_name, column_name, data_type, nullable "
            "FROM all_tab_columns "
            "WHERE owner = :owner "
            "  AND table_name IN (SELECT view_name FROM all_views WHERE owner = :owner) "
            "ORDER BY table_name, column_id",
            owner=owner,
        )
        view_cols_map: dict[str, list[TableColumn]] = {}
        for v_name, c_name, d_type, nullable in cur.fetchall():
            vn = v_name.upper()
            if vn not in view_cols_map:
                view_cols_map[vn] = []
            view_cols_map[vn].append(
                TableColumn(
                    name=c_name,
                    data_type=d_type,
                    nullable=(nullable == "Y"),
                    default_value=None,
                    sensitive=False,
                )
            )

        cur.execute(
            "SELECT view_name FROM all_views WHERE owner = :owner ORDER BY view_name",
            owner=owner,
        )
        views: list[ViewMetadata] = []
        for (v_name,) in cur.fetchall():
            cols = view_cols_map.get(v_name.upper(), [])
            fp_content = f"view:{v_name}:" + ",".join(f"{c.name}:{c.data_type}" for c in cols)
            v_fp = hashlib.sha256(fp_content.encode()).hexdigest()
            views.append(ViewMetadata(name=v_name, columns=cols, object_fingerprint=v_fp))
        return views

    def _introspect_triggers(self, cur: oracledb.Cursor, owner: str) -> list[TriggerMetadata]:
        cur.execute(
            "SELECT name, text FROM all_source "
            "WHERE owner = :owner AND type = 'TRIGGER' "
            "ORDER BY name, line",
            owner=owner,
        )
        trig_src: dict[str, list[str]] = {}
        for name, text in cur.fetchall():
            trig_src.setdefault(name.upper(), []).append(text or "")

        cur.execute(
            "SELECT trigger_name, table_name, trigger_type, triggering_event "
            "FROM all_triggers WHERE owner = :owner ORDER BY trigger_name",
            owner=owner,
        )
        triggers: list[TriggerMetadata] = []
        for tr_name, t_name, tr_type, tr_event in cur.fetchall():
            timing: Literal["before", "after", "instead_of"] = "after"
            if "BEFORE" in (tr_type or "").upper():
                timing = "before"
            elif "INSTEAD" in (tr_type or "").upper():
                timing = "instead_of"

            events: list[Literal["insert", "update", "delete"]] = []
            ev_str = (tr_event or "").upper()
            if "INSERT" in ev_str:
                events.append("insert")
            if "UPDATE" in ev_str:
                events.append("update")
            if "DELETE" in ev_str:
                events.append("delete")
            if not events:
                events = ["update"]

            lines = trig_src.get(tr_name.upper(), [])
            if lines:
                raw_src = "".join(lines)
                tr_src_hash = hashlib.sha256(raw_src.encode()).hexdigest()
            else:
                tr_src_hash = hashlib.sha256(f"{tr_name}:{t_name}:{timing}".encode()).hexdigest()

            tr_fp = hashlib.sha256(
                f"{tr_name}:{t_name}:{timing}:{tr_src_hash}".encode()
            ).hexdigest()
            triggers.append(
                TriggerMetadata(
                    name=tr_name,
                    table_name=t_name,
                    timing=timing,
                    events=events,
                    source_hash=tr_src_hash,
                    object_fingerprint=tr_fp,
                )
            )
        return triggers

    def _introspect_routines(self, cur: oracledb.Cursor, owner: str) -> list[RoutineMetadata]:
        cur.execute(
            "SELECT name, text FROM all_source "
            "WHERE owner = :owner "
            "  AND type IN ('PROCEDURE', 'FUNCTION', 'PACKAGE', 'PACKAGE BODY') "
            "ORDER BY name, type, line",
            owner=owner,
        )
        routine_src: dict[str, list[str]] = {}
        for name, text in cur.fetchall():
            routine_src.setdefault(name.upper(), []).append(text or "")

        cur.execute(
            "SELECT object_name, object_type, status "
            "FROM all_objects "
            "WHERE owner = :owner AND object_type IN ('PROCEDURE', 'FUNCTION', 'PACKAGE') "
            "ORDER BY object_name",
            owner=owner,
        )
        routines: list[RoutineMetadata] = []
        for obj_name, obj_type, status in cur.fetchall():
            kind: Literal["function", "procedure", "package"] = "procedure"
            if obj_type == "FUNCTION":
                kind = "function"
            elif obj_type == "PACKAGE":
                kind = "package"

            compile_status: Literal["valid", "invalid", "unknown"] = (
                "valid" if status == "VALID" else "invalid"
            )
            lines = routine_src.get(obj_name.upper(), [])
            src_combined = "".join(lines)
            if src_combined:
                r_src_hash = hashlib.sha256(src_combined.encode()).hexdigest()
                security_definer = "AUTHID CURRENT_USER" not in src_combined.upper()
            else:
                r_src_hash = hashlib.sha256(f"{obj_name}:{kind}:{status}".encode()).hexdigest()
                security_definer = True

            r_fp = hashlib.sha256(f"{obj_name}:{kind}:{status}:{r_src_hash}".encode()).hexdigest()
            routines.append(
                RoutineMetadata(
                    name=obj_name,
                    kind=kind,
                    language="plsql",
                    compile_status=compile_status,
                    security_definer=security_definer,
                    source_hash=r_src_hash,
                    object_fingerprint=r_fp,
                )
            )
        return routines

    def _introspect_sequences(self, cur: oracledb.Cursor, owner: str) -> list[SequenceMetadata]:
        cur.execute(
            "SELECT sequence_name, min_value, max_value, increment_by "
            "FROM all_sequences WHERE sequence_owner = :owner ORDER BY sequence_name",
            owner=owner,
        )
        sequences: list[SequenceMetadata] = []
        for s_name, min_val, max_val, inc_by in cur.fetchall():
            s_fp = hashlib.sha256(f"seq:{s_name}".encode()).hexdigest()
            sequences.append(
                SequenceMetadata(
                    name=s_name,
                    schema_name=owner.lower(),
                    data_type="number",
                    start_value=1,
                    increment_by=int(inc_by or 1),
                    min_value=int(min_val) if min_val is not None else None,
                    max_value=int(max_val) if max_val is not None else None,
                    object_fingerprint=s_fp,
                )
            )
        return sequences

    def _introspect_types(self, cur: oracledb.Cursor, owner: str) -> list[TypeMetadata]:
        cur.execute(
            "SELECT type_name FROM all_types WHERE owner = :owner ORDER BY type_name",
            owner=owner,
        )
        types: list[TypeMetadata] = []
        for (tp_name,) in cur.fetchall():
            tp_fp = hashlib.sha256(f"type:{tp_name}".encode()).hexdigest()
            types.append(
                TypeMetadata(
                    name=tp_name,
                    schema_name=owner.lower(),
                    kind="composite",
                    object_fingerprint=tp_fp,
                )
            )
        return types

    def _introspect_mviews(
        self, cur: oracledb.Cursor, owner: str
    ) -> list[MaterializedViewMetadata]:
        cur.execute(
            "SELECT mview_name FROM all_mviews WHERE owner = :owner ORDER BY mview_name",
            owner=owner,
        )
        mviews: list[MaterializedViewMetadata] = []
        for (mv_name,) in cur.fetchall():
            mv_fp = hashlib.sha256(f"mview:{mv_name}".encode()).hexdigest()
            mviews.append(
                MaterializedViewMetadata(
                    name=mv_name,
                    schema_name=owner.lower(),
                    source_hash=mv_fp,
                    object_fingerprint=mv_fp,
                )
            )
        return mviews
