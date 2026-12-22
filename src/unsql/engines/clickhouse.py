"""ClickHouse engine adapter implementation (Phase 22, D-104, D-131, D-163, D-165, D-167).

Implements:
- Connection handling via clickhouse-connect over HTTP (port 8123).
- Refusal of privileged 'default' user and non-test databases (D-165).
- Honest capability truth: no multi-statement transactions (ddl_transactions=False,
  preview_rollback_safe=False, savepoints=False).
- Synchronous mutation completion via 'SETTINGS mutations_sync = 1'.
- Non-enforced keys: primary keys are sparse sorting keys only, foreign keys do not exist.
- Statement timeouts and query cancellation via 'KILL QUERY WHERE query_id = ...'.
- Catalog introspection querying system.tables, system.columns with SHA-256 fingerprinting.
- Workload context tagging via 'log_comment' JSON tag on all requests (D-130).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from unsql.domain.contracts import (
    ConnectionContext,
    ExecutionResult,
    SchemaSnapshot,
    TableColumn,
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
from unsql.domain.ids import StepID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import CLICKHOUSE_CAPABILITIES, EngineCapabilities
from unsql.engines.execution import ExecutionLimits

logger = logging.getLogger(__name__)

try:
    import keyring
except ImportError:
    keyring = None  # type: ignore[assignment]

try:
    import clickhouse_connect
    from clickhouse_connect.driver.client import Client
    from clickhouse_connect.driver.exceptions import (
        ClickHouseError,
        DatabaseError,
        OperationalError,
        ProgrammingError,
    )

    CLICKHOUSE_CONNECT_AVAILABLE = True
except ImportError:
    clickhouse_connect = None  # type: ignore[assignment]
    Client = None  # type: ignore[assignment, misc]
    ClickHouseError = Exception  # type: ignore[assignment, misc]
    DatabaseError = Exception  # type: ignore[assignment, misc]
    OperationalError = Exception  # type: ignore[assignment, misc]
    ProgrammingError = Exception  # type: ignore[assignment, misc]
    CLICKHOUSE_CONNECT_AVAILABLE = False


@dataclass(frozen=True)
class ClickHouseDiagnostics:
    """ClickHouse driver and connection diagnostics."""

    driver_available: bool
    driver_name: str
    driver_version: str | None
    client_library: str
    healthy: bool = True
    supported_protocols: list[str] = field(default_factory=lambda: ["http", "https"])
    notes: list[str] = field(default_factory=list)


def diagnose_clickhouse_driver() -> ClickHouseDiagnostics:
    """Inspect local Python environment for clickhouse-connect support."""
    if not CLICKHOUSE_CONNECT_AVAILABLE:
        return ClickHouseDiagnostics(
            driver_available=False,
            healthy=False,
            driver_name="clickhouse-connect",
            driver_version=None,
            client_library="none",
            notes=[
                "clickhouse-connect package is not installed. "
                "Install with `uv add clickhouse-connect` or `pip install clickhouse-connect`."
            ],
        )

    version = getattr(clickhouse_connect, "__version__", "unknown")
    return ClickHouseDiagnostics(
        driver_available=True,
        healthy=True,
        driver_name="clickhouse-connect",
        driver_version=version,
        client_library="clickhouse_connect",
        notes=[
            "Official ClickHouse Python client using HTTP/HTTPS protocol.",
            "Supports native binary serialization and synchronous mutations.",
        ],
    )


@dataclass
class ClickHouseConnectionConfig:
    """Connection parameters for ClickHouse."""

    host: str = "127.0.0.1"
    port: int = 8123
    user: str = "default"
    password: str = ""
    database: str = "default"
    secure: bool = False
    connect_timeout: float = 10.0
    send_receive_timeout: float = 30.0
    compress: bool = True
    allow_default_user: bool = False
    allow_non_test_db: bool = False

    def __repr__(self) -> str:
        masked_pw = "******" if self.password else ""
        return (
            f"ClickHouseConnectionConfig(host={self.host!r}, port={self.port}, "
            f"user={self.user!r}, password={masked_pw!r}, database={self.database!r}, "
            f"secure={self.secure}, connect_timeout={self.connect_timeout}, "
            f"send_receive_timeout={self.send_receive_timeout}, compress={self.compress}, "
            f"allow_default_user={self.allow_default_user}, "
            f"allow_non_test_db={self.allow_non_test_db})"
        )

    def validate(self) -> None:
        """Validate safety constraints (D-165)."""
        # Refuse privileged 'default' user unless explicitly authorized
        if (
            self.user.lower() == "default"
            and not self.allow_default_user
            and not os.environ.get("UNSQL_TEST_ALLOW_DEFAULT_USER")
            and not os.environ.get("UNSQL_TEST_ALLOW_CLICKHOUSE_DEFAULT")
        ):
            raise PolicyError(
                "Direct connection as privileged ClickHouse user 'default' is prohibited (D-165). "
                "Specify a dedicated test user (e.g., unsql_admin).",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # Refuse non-test databases unless authorized
        is_test_db = self.database.lower().startswith("test") or "unsql" in self.database.lower()
        if (
            not is_test_db
            and not self.allow_non_test_db
            and not os.environ.get("UNSQL_TEST_ALLOW_NON_TEST_DB")
        ):
            raise PolicyError(
                f"Connection to database '{self.database}' is prohibited (D-165). "
                "Target must be a test database (name starting with 'test' or containing 'unsql').",
                error_code=ErrorCode.POLICY_DENIED,
            )


def diagnose_clickhouse_connection(config: ClickHouseConnectionConfig) -> EngineHealth:
    """Attempt a diagnostic ping against ClickHouse."""
    if not CLICKHOUSE_CONNECT_AVAILABLE:
        return EngineHealth(
            ok=False,
            server_version=None,
            latency_ms=0.0,
            message="clickhouse-connect driver is not installed",
        )

    start = time.perf_counter()
    try:
        client = clickhouse_connect.get_client(
            host=config.host,
            port=config.port,
            username=config.user,
            password=config.password,
            database=config.database,
            secure=config.secure,
            connect_timeout=config.connect_timeout,
            send_receive_timeout=config.send_receive_timeout,
            compress=config.compress,
        )
        ver = client.server_version
        latency = (time.perf_counter() - start) * 1000.0
        client.close()
        return EngineHealth(
            ok=True,
            server_version=ver,
            latency_ms=round(latency, 2),
            message=(
                f"Connected to ClickHouse {ver} on {config.host}:{config.port}/{config.database}"
            ),
        )
    except Exception as exc:
        latency = (time.perf_counter() - start) * 1000.0
        return EngineHealth(
            ok=False,
            server_version=None,
            latency_ms=round(latency, 2),
            message=f"ClickHouse ping failed: {exc}",
        )


def _resolve_secret_reference(val: str) -> str:
    """Resolve env: or keyring: secret indirection tokens."""
    if val.startswith("env:"):
        var_name = val[4:]
        return os.environ.get(var_name, "")
    if val.startswith("keyring:") and keyring is not None:
        try:
            parts = val[8:].split(":", 1)
            service = parts[0]
            username = parts[1] if len(parts) > 1 else "unsql"
            return keyring.get_password(service, username) or ""
        except Exception:
            return ""
    return val


def parse_clickhouse_dsn(
    dsn: str,
    *,
    allow_default: bool = False,
    allow_non_test_db: bool = False,
) -> ClickHouseConnectionConfig:
    """Parse clickhouse:// or clickhousedb:// DSN into ClickHouseConnectionConfig."""
    raw_dsn = dsn.strip()
    if not (raw_dsn.startswith("clickhouse://") or raw_dsn.startswith("clickhousedb://")):
        raise ConfigurationError(
            f"Invalid ClickHouse DSN scheme: {dsn}. Expected clickhouse:// or clickhousedb://",
            error_code=ErrorCode.CONFIG_INVALID,
        )

    # Standardize scheme for urllib.parse
    norm_dsn = (
        raw_dsn.replace("clickhousedb://", "http://", 1)
        if raw_dsn.startswith("clickhousedb://")
        else raw_dsn.replace("clickhouse://", "http://", 1)
    )

    parsed = urllib.parse.urlsplit(norm_dsn)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8123
    user = parsed.username or "default"
    raw_password = parsed.password or ""
    password = _resolve_secret_reference(raw_password)

    db_path = parsed.path.lstrip("/")
    database = db_path.split("?")[0] if db_path else "default"

    query_params = urllib.parse.parse_qs(parsed.query)
    secure = query_params.get("secure", ["false"])[0].lower() in ("true", "1", "yes")

    allow_def = allow_default or query_params.get("allow_default", ["0"])[0] in ("1", "true")
    allow_db = allow_non_test_db or query_params.get("allow_non_test_db", ["0"])[0] in ("1", "true")

    cfg = ClickHouseConnectionConfig(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        secure=secure,
        allow_default_user=allow_def,
        allow_non_test_db=allow_db,
    )
    cfg.validate()
    return cfg


_CLICKHOUSE_ERROR_PATTERNS: list[tuple[tuple[str, ...], ErrorCode, str]] = [
    (("timeout", "timed out", "code: 159"), ErrorCode.ENGINE_TIMEOUT, "ClickHouse query timeout"),
    (
        ("query was cancelled", "code: 394"),
        ErrorCode.ENGINE_CANCELLED,
        "ClickHouse query was cancelled",
    ),
    (
        ("access denied", "code: 497", "not allowed"),
        ErrorCode.POLICY_DENIED,
        "ClickHouse policy or access denied",
    ),
    (
        ("syntax error", "code: 62", "cannot parse"),
        ErrorCode.ANALYSIS_UNPARSEABLE,
        "ClickHouse syntax error",
    ),
    (
        ("already exists", "code: 57"),
        ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
        "ClickHouse object already exists",
    ),
    (
        ("connection refused", "failed to connect", "authentication"),
        ErrorCode.ENGINE_CONNECT_FAILED,
        "ClickHouse connection error",
    ),
]


def map_clickhouse_error(exc: Exception) -> EngineError:
    """Normalize ClickHouse exceptions into UNSQL ErrorCode taxonomy."""
    msg = str(exc)
    msg_lower = msg.lower()

    for patterns, code, prefix in _CLICKHOUSE_ERROR_PATTERNS:
        if any(p in msg_lower for p in patterns):
            return EngineError(
                message=f"{prefix}: {msg}",
                error_code=code,
                details={"message": msg},
            )

    return EngineError(
        message=f"ClickHouse error: {msg}",
        error_code=ErrorCode.ENGINE_CONNECT_FAILED,
        details={"original_exception": type(exc).__name__, "message": msg},
    )


class ClickHouseEngineAdapter(EngineAdapter):
    """Engine adapter for ClickHouse over clickhouse-connect."""

    def __init__(
        self,
        context: ConnectionContext,
        config: ClickHouseConnectionConfig,
        capabilities: EngineCapabilities = CLICKHOUSE_CAPABILITIES,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, capabilities, enforce_tickets=enforce_tickets)
        self.config = config
        self._capabilities = capabilities
        self.client: Client | None = None
        self._in_transaction: bool = False
        self._current_query_id: str | None = None

    @property
    def capabilities(self) -> EngineCapabilities:
        """Return declared engine capabilities."""
        return self._capabilities

    def connect(self) -> None:
        """Establish HTTP connection to ClickHouse."""
        if not CLICKHOUSE_CONNECT_AVAILABLE:
            raise ConfigurationError(
                "clickhouse-connect driver is not installed. "
                "Install with `uv add clickhouse-connect`.",
                error_code=ErrorCode.ENGINE_DRIVER_MISSING,
            )

        self.config.validate()

        # Build workload tag comment (D-130)
        tag_dict = {
            "app": "unsql",
            "conn_id": self.context.connection_id,
            "session_id": getattr(self.context, "session_id", "default"),
        }
        log_comment = json.dumps(tag_dict, separators=(",", ":"))

        conn_settings = {}
        if not getattr(self.context, "read_only", False):
            conn_settings["log_comment"] = log_comment

        try:
            self.client = clickhouse_connect.get_client(
                host=self.config.host,
                port=self.config.port,
                username=self.config.user,
                password=self.config.password,
                database=self.config.database,
                secure=self.config.secure,
                connect_timeout=self.config.connect_timeout,
                send_receive_timeout=self.config.send_receive_timeout,
                compress=self.config.compress,
                settings=conn_settings if conn_settings else None,
            )
        except Exception as exc:
            mapped = map_clickhouse_error(exc)
            raise mapped from exc

    def disconnect(self) -> None:
        """Close client connection."""
        if self.client:
            with contextlib.suppress(Exception):
                self.client.close()
            self.client = None
        self._in_transaction = False

    def is_connected(self) -> bool:
        """Return True if connection is alive."""
        if not self.client:
            return False
        try:
            return bool(self.client.server_version)
        except Exception:
            return False

    def health_check(self) -> EngineHealth:
        """Run health check against ClickHouse."""
        if not self.is_connected():
            return diagnose_clickhouse_connection(self.config)
        start_time = time.perf_counter()
        try:
            if self.client is None:
                raise EngineError(
                    "ClickHouse client is not connected",
                    error_code=ErrorCode.ENGINE_CONNECT_FAILED,
                )
            ver = self.client.server_version
            latency = (time.perf_counter() - start_time) * 1000.0
            return EngineHealth(
                ok=True,
                server_version=ver,
                latency_ms=round(latency, 2),
                message=f"ClickHouse operational ({ver})",
            )
        except Exception as exc:
            latency = (time.perf_counter() - start_time) * 1000.0
            return EngineHealth(
                ok=False,
                server_version=None,
                latency_ms=round(latency, 2),
                message=f"Health check failed: {exc}",
            )

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map exception to standard EngineError."""
        return map_clickhouse_error(exc)

    def _translate_named_parameters(self, sql: str, params: Any) -> tuple[str, dict[str, Any]]:
        """Translate :name placeholders to %(name)s placeholders for ClickHouse."""
        if not isinstance(params, dict) or not params:
            return sql, {}
        # Replace :param_name with %(param_name)s
        translated = re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)", r"%(\1)s", sql)
        return translated, params

    def _is_query_statement(self, sql: str) -> bool:
        """Return True if statement expects row results (SELECT, SHOW, DESCRIBE, EXPLAIN)."""
        clean = sql.strip().upper()
        return clean.startswith(("SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN", "WITH"))

    def execute_unit(  # noqa: PLR0913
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
        """Execute a single ClickHouse statement."""
        if not self.is_connected():
            self.connect()
        if self.client is None:
            raise EngineError(
                "ClickHouse client is not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        effective_params = params if params is not None else parameters
        clean_sql = sql.strip().rstrip(";")
        exec_sql, exec_params = self._translate_named_parameters(clean_sql, effective_params)

        # Generate unique query ID for tracing and cancellation
        sid = step_id or StepID.generate().value
        sql_hash = hashlib.sha256(clean_sql.encode()).hexdigest()[:8]
        query_id = f"unsql_{int(time.time() * 1000)}_{sql_hash}"
        self._current_query_id = query_id

        # Settings
        settings: dict[str, Any] = {}
        if not getattr(self.context, "read_only", False):
            settings["join_use_nulls"] = "1"
            settings["mutations_sync"] = "1"
            settings["query_id"] = query_id
            if timeout_ms:
                settings["max_execution_time"] = round(timeout_ms / 1000.0, 3)

        start_time = time.perf_counter()
        try:
            if self._is_query_statement(clean_sql):
                query_result = self.client.query(
                    exec_sql,
                    parameters=exec_params if exec_params else None,
                    settings=settings if settings else None,
                )
                duration_ms = (time.perf_counter() - start_time) * 1000.0
                col_names = list(query_result.column_names)
                raw_rows = query_result.result_rows
                truncated = False
                if limits and limits.max_rows and len(raw_rows) > limits.max_rows:
                    raw_rows = raw_rows[: limits.max_rows]
                    truncated = True

                dict_rows = [dict(zip(col_names, row, strict=False)) for row in raw_rows]
                return ExecutionResult(
                    step_id=sid,
                    schema_version="1.0",
                    status="ok",
                    rows_affected=len(dict_rows),
                    columns=col_names,
                    rows=dict_rows,
                    truncated=truncated,
                    error_message=None,
                    error_code=None,
                    execution_time_ms=round(duration_ms, 2),
                    transaction_outcome="non_transactional",
                    cancellation_state="not_cancelled",
                    verification_result=VerificationResult(passed=True, details="Execution ok"),
                )
            else:
                self.client.command(
                    exec_sql,
                    parameters=exec_params if exec_params else None,
                    settings=settings if settings else None,
                )
                duration_ms = (time.perf_counter() - start_time) * 1000.0
                return ExecutionResult(
                    step_id=sid,
                    schema_version="1.0",
                    status="ok",
                    rows_affected=0,
                    columns=[],
                    rows=[],
                    truncated=False,
                    error_message=None,
                    error_code=None,
                    execution_time_ms=round(duration_ms, 2),
                    transaction_outcome="non_transactional",
                    cancellation_state="not_cancelled",
                    verification_result=VerificationResult(passed=True, details="Execution ok"),
                )
        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            mapped = map_clickhouse_error(exc)
            if raise_on_error:
                raise mapped from exc
            err_code_val = (
                mapped.error_code.value
                if hasattr(mapped.error_code, "value")
                else str(mapped.error_code)
            )
            return ExecutionResult(
                step_id=sid,
                schema_version="1.0",
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                error_message=mapped.message,
                error_code=err_code_val,
                execution_time_ms=round(duration_ms, 2),
                transaction_outcome="non_transactional",
                cancellation_state="driver_confirmed"
                if mapped.error_code == ErrorCode.ENGINE_CANCELLED
                else "not_cancelled",
                verification_result=VerificationResult(passed=False, details=mapped.message),
            )
        finally:
            self._current_query_id = None

    def execute_query(
        self,
        sql: str,
        parameters: Any = None,
        limits: ExecutionLimits | None = None,
    ) -> ExecutionResult:
        """Execute a query returning rows."""
        return self.execute_unit(sql, parameters=parameters, limits=limits, raise_on_error=True)

    def cancel(self) -> bool:
        """Cancel the currently executing query via KILL QUERY."""
        if not self._current_query_id:
            return False
        try:
            # Connect a lightweight client to execute KILL QUERY
            admin_client = clickhouse_connect.get_client(
                host=self.config.host,
                port=self.config.port,
                username=self.config.user,
                password=self.config.password,
                database=self.config.database,
                connect_timeout=3.0,
            )
            admin_client.command(f"KILL QUERY WHERE query_id = '{self._current_query_id}' SYNC")
            admin_client.close()
            return True
        except Exception:
            return False

    def begin(self) -> None:
        """ClickHouse does not support multi-statement transactions; flag transaction mode."""
        self._in_transaction = True

    def commit(self) -> None:
        """No-op on ClickHouse: mutations take effect immediately."""
        self._in_transaction = False

    def rollback(self) -> None:
        """No-op on ClickHouse: transactions are not supported."""
        self._in_transaction = False

    def create_savepoint(self, name: str) -> None:
        """ClickHouse does not support savepoints."""
        raise PolicyError(
            "ClickHouse does not support savepoints (D-104, D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def rollback_savepoint(self, name: str) -> None:
        """ClickHouse does not support savepoints."""
        raise PolicyError(
            "ClickHouse does not support savepoints (D-104, D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def release_savepoint(self, name: str) -> None:
        """ClickHouse does not support savepoints."""
        raise PolicyError(
            "ClickHouse does not support savepoints (D-104, D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def introspect(self, schema: str | None = None) -> SchemaSnapshot:
        """Introspect tables and columns from system.tables and system.columns."""
        if not self.is_connected():
            self.connect()
        if self.client is None:
            raise EngineError(
                "ClickHouse client is not connected",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        target_db = schema or self.config.database

        # Query system.tables
        tables_res = self.execute_unit(
            f"SELECT name, engine, is_temporary, primary_key, sorting_key "  # noqa: S608
            f"FROM system.tables WHERE database = '{target_db}' ORDER BY name ASC"
        )
        # Query system.columns
        cols_res = self.execute_unit(
            f"SELECT table, name, type, default_kind, default_expression, "  # noqa: S608
            f"is_in_primary_key, is_in_sorting_key "
            f"FROM system.columns WHERE database = '{target_db}' ORDER BY table ASC, position ASC"
        )

        cols_by_table: dict[str, list[TableColumn]] = {}
        for r in cols_res.rows:
            t_name = r["table"]
            col_name = r["name"]
            c_type = r["type"]
            nullable = "Nullable" in c_type

            cols_by_table.setdefault(t_name, []).append(
                TableColumn(
                    name=col_name,
                    data_type=c_type,
                    nullable=nullable,
                    default_value=r["default_expression"] if r["default_kind"] else None,
                    sensitive=False,
                )
            )

        table_specs: list[TableMetadata] = []
        view_specs: list[ViewMetadata] = []
        fingerprint_lines: list[str] = []

        for r in tables_res.rows:
            t_name = r["name"]
            engine = r["engine"]
            pk_expr = r.get("primary_key", "")
            sort_expr = r.get("sorting_key", "")
            cols = cols_by_table.get(t_name, [])

            if "View" in engine:
                v_fp = hashlib.sha256(f"VIEW:{t_name}:{engine}".encode()).hexdigest()
                view_specs.append(
                    ViewMetadata(
                        name=t_name,
                        columns=cols,
                        object_fingerprint=v_fp,
                    )
                )
                fingerprint_lines.append(f"VIEW:{t_name}:{engine}")
            else:
                col_sig = ",".join(f"{c.name}:{c.data_type}:{c.nullable}" for c in cols)
                table_str = f"TABLE:{t_name}:{engine}:{pk_expr}:{sort_expr}:{col_sig}"
                t_fp = hashlib.sha256(table_str.encode()).hexdigest()
                table_specs.append(
                    TableMetadata(
                        name=t_name,
                        columns=cols,
                        constraints=[],
                        indexes=[],
                        object_fingerprint=t_fp,
                        row_level_security=False,
                    )
                )
                fingerprint_lines.append(table_str)

        # Deterministic SHA-256 composite fingerprint
        sig_parts = [
            f"{self.context.connection_id}:{target_db}:",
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
