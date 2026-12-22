"""Microsoft Access (ACE/Jet SQL) engine adapter using pyodbc (D-165, D-167).

Enforces:
- 64-bit pyodbc DB-API binding to Microsoft Access Driver (*.mdb, *.accdb).
- Database-native read-only enforcement via ReadOnly=1 connection attribute.
- Capability truth: transactional DML supported via autocommit=False; savepoints unsupported.
- Single-statement-per-execution limitation.
- Full catalog introspection using ODBC tables(), columns(), statistics() with deterministic SHA-256 fingerprinting.
- Deterministic exception mapping to UNSQL EngineError taxonomy.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

try:
    import pyodbc
except ImportError:
    pyodbc = None  # type: ignore[assignment]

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
    ValidationError,
)
from unsql.domain.ids import ConnectionID, StepID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import ACCESS_CAPABILITIES
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

_NAMED_PARAM_REGEX = re.compile(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)")


def _translate_named_to_positional(sql: str, params: Any) -> tuple[str, list[Any]]:
    """Translate named SQL parameters (:param) to positional (?) and extract ordered values."""
    if not isinstance(params, dict):
        if params is None:
            return sql, []
        if isinstance(params, (list, tuple)):
            return sql, list(params)
        return sql, [params]

    param_list: list[Any] = []

    def replacer(match: re.Match[str]) -> str:
        param_name = match.group(1)
        if param_name in params:
            param_list.append(params[param_name])
            return "?"
        return match.group(0)

    translated_sql = _NAMED_PARAM_REGEX.sub(replacer, sql)
    return translated_sql, param_list


@dataclass(frozen=True)
class AccessConnectionConfig:
    """Connection configuration for Microsoft Access (.accdb / .mdb) databases."""

    database_path: str
    read_only: bool = False
    driver: str = "Microsoft Access Driver (*.mdb, *.accdb)"
    password: str = ""

    def to_odbc_connection_string(self) -> str:
        """Construct standard ODBC connection string for Microsoft Access."""
        abs_path = os.path.abspath(self.database_path)
        parts = [
            f"DRIVER={{{self.driver}}}",
            f"DBQ={abs_path}",
        ]
        if self.read_only:
            parts.append("ReadOnly=1")
        if self.password:
            parts.append(f"PWD={self.password}")
        return ";".join(parts) + ";"

    def to_connection_context(
        self,
        *,
        connection_id: str | None = None,
        policy_set_id: str = "pol_default",
    ) -> ConnectionContext:
        """Create a ConnectionContext from this configuration."""
        cid = connection_id or ConnectionID.generate().value
        caps = ConnectionCapabilities(
            transactional_ddl=ACCESS_CAPABILITIES.ddl_transactions,
            savepoints=ACCESS_CAPABILITIES.savepoints,
            cancellation=ACCESS_CAPABILITIES.cancellation,
            preview_rollback_safe=ACCESS_CAPABILITIES.preview_rollback_safe,
            write_observation=ACCESS_CAPABILITIES.write_observation,
        )
        return ConnectionContext(
            connection_id=cid,
            engine="access",
            server_version="16.0",
            database_name=self.database_path,
            schema_name="default",
            role_name="default",
            read_only=self.read_only,
            policy_set_id=policy_set_id,
            capabilities=caps,
            secret_references={},
        )


def parse_access_dsn(dsn: str, *, read_only: bool = False) -> AccessConnectionConfig:
    """Parse an Access connection string or file path into AccessConnectionConfig.

    Supported formats:
    - access:///path/to/database.accdb
    - access://path/to/database.accdb
    - /path/to/database.accdb or C:\\path\\to\\database.accdb
    - DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=...
    """
    cleaned = dsn.strip()
    is_ro = read_only
    password = ""

    if cleaned.lower().startswith("driver="):
        # Full ODBC connection string
        parts = dict(part.split("=", 1) for part in cleaned.split(";") if "=" in part)
        db_path = parts.get("DBQ", "").strip("\"'")
        if "ReadOnly" in parts and parts["ReadOnly"] in ("1", "True", "true"):
            is_ro = True
        if "PWD" in parts:
            password = parts["PWD"]
        return AccessConnectionConfig(database_path=db_path, read_only=is_ro, password=password)

    if cleaned.lower().startswith("access://"):
        remainder = cleaned[len("access://") :]
        if remainder.startswith("/"):
            remainder = remainder[1:]
        if "?" in remainder:
            path_part, query_part = remainder.split("?", 1)
            params = parse_qs(query_part)
            if "read_only" in params and params["read_only"][0].lower() in ("true", "1", "yes"):
                is_ro = True
            if "password" in params:
                password = params["password"][0]
            db_target = path_part
        else:
            db_target = remainder
    else:
        db_target = cleaned

    return AccessConnectionConfig(
        database_path=db_target,
        read_only=is_ro,
        password=password,
    )


class AccessEngineAdapter(EngineAdapter):
    """Engine adapter for Microsoft Access (ACE/Jet SQL) embedded databases."""

    def __init__(
        self,
        context: ConnectionContext,
        config: AccessConnectionConfig | None = None,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, ACCESS_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._config = config or parse_access_dsn(
            context.database_name, read_only=context.read_only
        )
        self._conn: pyodbc.Connection | None = None
        self._in_transaction: bool = False

    @property
    def raw_connection(self) -> pyodbc.Connection | None:
        """Access underlying pyodbc connection handle for tests."""
        return self._conn

    def connect(self) -> None:
        """Establish native ODBC connection to Microsoft Access database."""
        if self._conn is not None:
            return

        if pyodbc is None:
            raise ConfigurationError(
                message="pyodbc package is not installed; cannot connect to Microsoft Access.",
                error_code=ErrorCode.CONFIG_INVALID,
            )

        conn_str = self._config.to_odbc_connection_string()
        try:
            self._conn = pyodbc.connect(conn_str, autocommit=True)
        except pyodbc.Error as exc:
            err = self.normalize_error(exc)
            raise err from exc

    def disconnect(self) -> None:
        """Close native connection and free underlying file handles."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            finally:
                self._conn = None
                self._in_transaction = False

    def is_connected(self) -> bool:
        """Return True if connection is active and responsive."""
        if self._conn is None:
            return False
        try:
            cur = self._conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            return True
        except Exception:
            return False

    def health_check(self) -> EngineHealth:
        """Perform ping query and return connection latency."""
        t0 = time.perf_counter()
        try:
            cur = self._conn.cursor() if self._conn else None
            if cur is None:
                self.connect()
                cur = self._conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            latency = (time.perf_counter() - t0) * 1000
            return EngineHealth(ok=True, latency_ms=round(latency, 2), message="ok", server_version="16.0")
        except Exception as exc:
            latency = (time.perf_counter() - t0) * 1000
            return EngineHealth(ok=False, latency_ms=round(latency, 2), message=str(exc))

    def introspect(self) -> SchemaSnapshot:
        """Extract complete schema snapshot and compute canonical fingerprint (D-75)."""
        if self._conn is None:
            self.connect()
        assert self._conn is not None

        cur = self._conn.cursor()
        tables: dict[str, TableMetadata] = {}
        views: dict[str, ViewMetadata] = {}

        try:
            # 1. Fetch tables
            table_rows = cur.tables(tableType="TABLE").fetchall()
            for r in table_rows:
                tname = r.table_name
                # Ignore system tables
                if tname.startswith(("MSys", "~TMP")):
                    continue

                # Columns
                columns: list[TableColumn] = []
                col_rows = cur.columns(table=tname).fetchall()
                for c in col_rows:
                    col_name = c.column_name
                    is_sensitive = any(
                        s in col_name.lower()
                        for s in ("password", "secret", "token", "ssn", "credit")
                    )
                    columns.append(
                        TableColumn(
                            name=col_name,
                            data_type=c.type_name.upper(),
                            nullable=(c.is_nullable == "YES"),
                            default_value=None,
                            sensitive=is_sensitive,
                        )
                    )

                # Indexes and constraints via statistics
                indexes: list[TableIndex] = []
                constraints: list[TableConstraint] = []
                try:
                    stat_rows = cur.statistics(tname).fetchall()
                    seen_indexes: dict[str, list[str]] = {}
                    for s in stat_rows:
                        if s.index_name and s.column_name:
                            seen_indexes.setdefault(s.index_name, []).append(s.column_name)

                    for idx_name, cols in seen_indexes.items():
                        is_pk = "index" in idx_name.lower() or "pk" in idx_name.lower()
                        indexes.append(
                            TableIndex(
                                name=idx_name,
                                columns=cols,
                                unique=True,
                                partial=False,
                            )
                        )
                        if is_pk and not constraints:
                            constraints.append(
                                TableConstraint(
                                    name=idx_name,
                                    type="primary_key",
                                    columns=cols,
                                )
                            )
                except Exception:
                    pass

                t_fp = compute_sha256({"name": tname, "columns": [c.name for c in columns]})
                tables[tname] = TableMetadata(
                    name=tname,
                    columns=columns,
                    constraints=constraints,
                    indexes=indexes,
                    row_level_security=False,
                    object_fingerprint=t_fp,
                )

            # 2. Fetch views / queries
            try:
                view_rows = cur.tables(tableType="VIEW").fetchall()
                for v in view_rows:
                    vname = v.table_name
                    if vname.startswith(("MSys", "~TMP")):
                        continue
                    v_fp = compute_sha256({"name": vname})
                    views[vname] = ViewMetadata(
                        name=vname,
                        columns=[],
                        object_fingerprint=v_fp,
                    )
            except Exception:
                pass

        finally:
            cur.close()

        tables_list = list(tables.values())
        views_list = list(views.values())

        schema_dict = {
            "tables": [t.object_fingerprint for t in tables_list],
            "views": [v.object_fingerprint for v in views_list],
            "triggers": [],
            "routines": [],
            "sequences": [],
            "types": [],
            "materialized_views": [],
        }
        schema_fp = compute_sha256(schema_dict)
        capture_time = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        return SchemaSnapshot(
            connection_id=self.context.connection_id,
            capture_time=capture_time,
            schema_fingerprint=schema_fp,
            tables=tables_list,
            views=views_list,
            triggers=[],
            routines=[],
            sequences=[],
            types=[],
            materialized_views=[],
        )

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
        """Execute a single statement against Microsoft Access."""
        if self._conn is None:
            self.connect()
        assert self._conn is not None

        clean_sql = sql.strip().rstrip(";")
        if clean_sql.strip().upper().startswith("TRANSFORM"):
            # Strip forbidden alias on TRANSFORM clause: TRANSFORM expr AS [Total] SELECT -> TRANSFORM expr SELECT
            clean_sql = re.sub(
                r"^(TRANSFORM\s+.*?)\s+AS\s+\[?[a-zA-Z0-9_]+\]?\s+(SELECT\b)",
                r"\1 \2",
                clean_sql,
                flags=re.IGNORECASE | re.DOTALL,
            )
        sid = step_id if step_id and re.match(r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$", step_id) else str(StepID.generate())
        # Check single-statement execution invariant (PARAMETERS ...; query is a single statement in Access)
        is_param_stmt = clean_sql.strip().upper().startswith("PARAMETERS")
        if ";" in clean_sql:
            # Check if there are multiple statements
            parts = [p.strip() for p in clean_sql.split(";") if p.strip()]
            if len(parts) > 1 and not (is_param_stmt and len(parts) == 2):
                err = ValidationError(
                    "Access does not support multiple statements in a single execution.",
                    error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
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
                    execution_time_ms=0.0,
                    transaction_outcome="non_transactional",
                    cancellation_state="not_cancelled",
                    verification_result=VerificationResult(passed=False, details=str(err)),
                    error_code=ErrorCode.VALIDATION_MULTI_STATEMENT.value,
                    error_message=str(err),
                )

        translated_sql, pos_params = _translate_named_to_positional(clean_sql, params)
        cur = self._conn.cursor()
        t0 = time.perf_counter()

        if timeout_ms is not None:
            try:
                self._conn.timeout = max(1, timeout_ms // 1000)
            except Exception:
                pass

        try:
            if pos_params:
                cur.execute(translated_sql, pos_params)
            else:
                cur.execute(translated_sql)

            dur_ms = round((time.perf_counter() - t0) * 1000, 2)
            rows_data: list[dict[str, Any]] = []
            col_names: list[str] = []
            rows_affected = 0
            truncated = False

            if cur.description is not None:
                col_names = [d[0] for d in cur.description]
                max_rows = limits.max_rows if limits else 10000
                fetched = cur.fetchmany(max_rows + 1)
                truncated = len(fetched) > max_rows
                if truncated:
                    fetched = fetched[:max_rows]

                for row in fetched:
                    row_dict: dict[str, Any] = {}
                    for i, col in enumerate(col_names):
                        val = row[i]
                        row_dict[col] = val
                    rows_data.append(row_dict)
            else:
                rows_affected = cur.rowcount if cur.rowcount != -1 else 0

            tx_outcome = "committed" if not self._in_transaction else "outcome_unknown"
            return ExecutionResult(
                step_id=sid,
                status="ok",
                rows_affected=rows_affected,
                columns=col_names,
                rows=rows_data,
                truncated=truncated,
                execution_time_ms=dur_ms,
                transaction_outcome=tx_outcome,  # type: ignore[arg-type]
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="Execution ok"),
            )

        except Exception as exc:
            dur_ms = round((time.perf_counter() - t0) * 1000, 2)
            normalized = self.normalize_error(exc)
            if raise_on_error:
                raise normalized from exc
            tx_outcome = "rolled_back" if not self._in_transaction else "outcome_unknown"
            return ExecutionResult(
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=dur_ms,
                transaction_outcome=tx_outcome,  # type: ignore[arg-type]
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(normalized)),
                error_code=normalized.error_code.value,
                error_message=normalized.message,
            )
        finally:
            cur.close()

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start a transaction by setting autocommit = False."""
        if self._conn is None:
            self.connect()
        assert self._conn is not None
        self._conn.autocommit = False
        self._in_transaction = True

    def commit(self) -> None:
        """Commit the active transaction and restore autocommit."""
        if self._conn is not None and self._in_transaction:
            self._conn.commit()
            self._conn.autocommit = True
            self._in_transaction = False

    def rollback(self) -> None:
        """Roll back the active transaction and restore autocommit."""
        if self._conn is not None and self._in_transaction:
            self._conn.rollback()
            self._conn.autocommit = True
            self._in_transaction = False

    def create_savepoint(self, name: str) -> None:
        raise PolicyError(
            "Engine 'access' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def rollback_savepoint(self, name: str) -> None:
        raise PolicyError(
            "Engine 'access' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def release_savepoint(self, name: str) -> None:
        raise PolicyError(
            "Engine 'access' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def cancel(self) -> None:
        """Asynchronously cancel an in-flight executing statement."""
        if self._conn is not None:
            try:
                # pyodbc cursor cancellation
                cur = self._conn.cursor()
                cur.cancel()
            except Exception:
                pass

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map driver-specific exceptions into structured EngineError taxonomy."""
        msg = str(exc)
        low = msg.lower()
        sqlstate = getattr(exc, "args", [""])[0] if getattr(exc, "args", None) else ""
        if isinstance(sqlstate, tuple) and sqlstate:
            sqlstate = sqlstate[0]

        # Table not found (42S02)
        if "42s02" in low or "cannot find the input table or query" in low:
            return EngineError(
                message=f"Access table not found: {msg}",
                error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            )

        # Column not found / Too few parameters (07002 / 42S22)
        if "07002" in low or "too few parameters" in low or "42s22" in low:
            return EngineError(
                message=f"Access column not found or parameter missing: {msg}",
                error_code=ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
            )

        # Syntax error (42000) or undefined function
        if "42000" in low or "syntax error" in low or "undefined function" in low:
            return EngineError(
                message=f"Access syntax error: {msg}",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            )

        # Constraint / Primary Key violation
        if any(kw in low for kw in ("duplicate value", "primary key", "unique index", "integrity", "foreign key")):
            return EngineError(
                message=f"Access constraint violation: {msg}",
                error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            )

        # Lock / Concurrency conflict
        if any(kw in low for kw in ("locked", "already in use", "exclusive")):
            return EngineError(
                message=f"Access lock timeout or concurrency conflict: {msg}",
                error_code=ErrorCode.ENGINE_LOCK_TIMEOUT,
            )

        # Read only / permission denied
        if any(kw in low for kw in ("readonly", "read-only", "cannot update", "permission denied")):
            return EngineError(
                message=f"Access permission or read-only violation: {msg}",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # Connection drop / missing file
        if any(kw in low for kw in ("not a valid path", "could not find file", "cannot open")):
            return EngineError(
                message=f"Access connection failed: {msg}",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        return EngineError(
            message=f"Access execution failed: {msg}",
            error_code=ErrorCode.INTERNAL_UNEXPECTED,
        )
