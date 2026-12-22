"""Engine capability model and verification invariants (INV-09, PROMPT.md §10).

Capabilities must be explicit. Unknown or unverified capabilities are treated
as unsupported and fail closed.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from unsql.domain.contracts import EngineType
from unsql.domain.errors import ErrorCode, PolicyError

ParameterStyle = Literal["qmark", "named", "numeric", "format", "pyformat"]


class EngineCapabilities(BaseModel):
    """Explicit declarative capabilities for a database engine (INV-09)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    engine_type: EngineType
    transactions: bool
    savepoints: bool
    ddl_transactions: bool
    cancellation: bool
    parameter_styles: list[ParameterStyle]
    explain_supported: bool
    explain_formats: list[str]
    identifier_quote_char: str
    default_schema: str
    preview_rollback_safe: bool
    write_observation: bool
    read_only_transactions: bool
    server_side_cursors: bool
    supported_languages: list[str] = Field(min_length=1)
    engine_version: str | None = None
    is_managed_service: bool = False
    session_state_persistent: bool = True
    superuser_permitted: bool = True

    def supports(self, capability: str) -> bool:
        """Check whether a specific named capability is supported."""
        val = getattr(self, capability, None)
        if val is None or not isinstance(val, bool):
            return False
        return val

    def require(self, capability: str, operation_name: str | None = None) -> None:
        """Assert that a capability is supported, failing closed if not (INV-09)."""
        if not self.supports(capability):
            op = f" for '{operation_name}'" if operation_name else ""
            msg = (
                f"Engine '{self.engine_type}' does not support required capability "
                f"'{capability}'{op}. Fail closed per INV-09."
            )
            raise PolicyError(
                msg,
                error_code=ErrorCode.POLICY_DENIED,
                details={
                    "engine_type": self.engine_type,
                    "required_capability": capability,
                    "supported": False,
                },
            )


# Canonical capability profiles (INV-09, D-73, PROMPT.md §10)

SQLITE_CAPABILITIES = EngineCapabilities(
    engine_type="sqlite",
    transactions=True,
    savepoints=True,
    ddl_transactions=True,  # SQLite supports transactional DDL
    cancellation=True,  # Bounded via sqlite3_interrupt and busy_timeout
    parameter_styles=["qmark", "named"],
    explain_supported=True,
    explain_formats=["query_plan", "bytecode"],
    identifier_quote_char='"',
    default_schema="main",
    preview_rollback_safe=True,
    write_observation=True,
    read_only_transactions=True,  # PRAGMA query_only=ON / URI mode=ro
    server_side_cursors=False,
    supported_languages=["sql", "sqlite_trigger"],
)

POSTGRES_CAPABILITIES = EngineCapabilities(
    engine_type="postgres",
    transactions=True,
    savepoints=True,
    ddl_transactions=True,  # PostgreSQL supports transactional DDL
    cancellation=True,  # pg_cancel_backend
    parameter_styles=["numeric"],
    explain_supported=True,
    explain_formats=["text", "json", "yaml"],
    identifier_quote_char='"',
    default_schema="public",
    preview_rollback_safe=True,
    write_observation=True,
    read_only_transactions=True,  # BEGIN READ ONLY
    server_side_cursors=True,
    supported_languages=["sql", "plpgsql"],
)

MANAGED_POSTGRES_CAPABILITIES = EngineCapabilities(
    engine_type="postgres",
    transactions=True,
    savepoints=True,
    ddl_transactions=True,  # Transactional DDL preserved on managed PostgreSQL
    cancellation=True,  # Safe driver cancellation
    parameter_styles=["numeric"],
    explain_supported=True,
    explain_formats=["text", "json", "yaml"],
    identifier_quote_char='"',
    default_schema="public",
    preview_rollback_safe=True,
    write_observation=True,
    read_only_transactions=True,
    # Server-side cursors disabled for transaction poolers / idle suspension
    server_side_cursors=False,
    supported_languages=["sql", "plpgsql"],
    is_managed_service=True,
    session_state_persistent=False,  # Session settings fallback to per-transaction SET LOCAL
    superuser_permitted=False,  # Superuser strictly refused on managed services (D-165)
)

MYSQL_CAPABILITIES = EngineCapabilities(
    engine_type="mysql",
    transactions=True,
    savepoints=True,
    ddl_transactions=False,  # MySQL DDL triggers implicit commit!
    cancellation=True,  # KILL QUERY
    parameter_styles=["format", "pyformat"],
    explain_supported=True,
    explain_formats=["traditional", "json"],
    identifier_quote_char="`",
    default_schema="mysql",
    preview_rollback_safe=False,  # Unsafe to preview DDL
    write_observation=True,
    read_only_transactions=True,
    server_side_cursors=False,
    supported_languages=["sql", "mysql"],
)

MARIADB_CAPABILITIES = EngineCapabilities(
    engine_type="mariadb",
    transactions=True,
    savepoints=True,
    ddl_transactions=False,  # MariaDB DDL triggers implicit commit!
    cancellation=True,  # KILL QUERY
    parameter_styles=["format", "pyformat"],
    explain_supported=True,
    explain_formats=["traditional", "json"],
    identifier_quote_char="`",
    default_schema="",
    preview_rollback_safe=False,  # Unsafe to preview DDL
    write_observation=True,
    read_only_transactions=True,
    server_side_cursors=False,
    supported_languages=["sql", "mariadb"],
)

ORACLE_CAPABILITIES = EngineCapabilities(
    engine_type="oracle",
    transactions=True,
    savepoints=True,
    ddl_transactions=False,  # Oracle DDL commits transaction!
    cancellation=False,  # No raw cancel permitted
    parameter_styles=["named"],
    explain_supported=True,
    explain_formats=["plan_table"],
    identifier_quote_char='"',
    default_schema="",
    preview_rollback_safe=False,  # Never preview on Oracle (D-131)
    write_observation=False,  # Label executions unobserved
    read_only_transactions=True,  # SET TRANSACTION READ ONLY
    server_side_cursors=True,
    supported_languages=["sql", "plsql"],
)

MSSQL_CAPABILITIES = EngineCapabilities(
    engine_type="mssql",
    transactions=True,
    savepoints=True,
    ddl_transactions=True,  # SQL Server natively supports transactional DDL
    cancellation=True,  # pyodbc cursor.cancel()
    parameter_styles=["qmark"],
    explain_supported=True,
    explain_formats=["text", "xml"],
    identifier_quote_char="[",
    default_schema="dbo",
    preview_rollback_safe=True,  # DDL rollback is safe in transactions
    write_observation=True,
    read_only_transactions=False,  # Enforced via user/login permissions
    server_side_cursors=False,
    supported_languages=["sql", "tsql"],
)

DB2_CAPABILITIES = EngineCapabilities(
    engine_type="db2",
    transactions=True,
    savepoints=True,
    ddl_transactions=True,  # Db2 LUW supports transactional DDL
    cancellation=True,
    parameter_styles=["qmark"],
    explain_supported=True,
    explain_formats=["text"],
    identifier_quote_char='"',
    default_schema="",
    preview_rollback_safe=True,
    write_observation=True,
    read_only_transactions=False,
    server_side_cursors=False,
    supported_languages=["sql"],
)

CLICKHOUSE_CAPABILITIES = EngineCapabilities(
    engine_type="clickhouse",
    transactions=False,  # No multi-statement transactions in ClickHouse
    savepoints=False,  # No savepoints in ClickHouse
    ddl_transactions=False,  # DDL executes immediately and cannot be rolled back
    cancellation=True,  # KILL QUERY
    parameter_styles=["named", "pyformat"],
    explain_supported=True,
    explain_formats=["text", "ast", "syntax", "pipeline"],
    identifier_quote_char="`",
    default_schema="default",
    preview_rollback_safe=False,  # ClickHouse cannot roll back mutations
    write_observation=True,  # Observed synchronously via mutations_sync=1
    read_only_transactions=False,  # Enforced via user readonly profile
    server_side_cursors=False,
    supported_languages=["sql"],
)

DUCKDB_CAPABILITIES = EngineCapabilities(
    engine_type="duckdb",
    transactions=True,
    savepoints=False,  # DuckDB does not support savepoints
    ddl_transactions=True,  # DuckDB natively supports transactional DDL rollback
    cancellation=True,  # conn.interrupt()
    parameter_styles=["qmark", "named", "numeric"],
    explain_supported=True,
    explain_formats=["text"],
    identifier_quote_char='"',
    default_schema="main",
    preview_rollback_safe=True,  # Transactional DDL + DML rollback is safe in transactions
    write_observation=True,
    read_only_transactions=True,  # Enforced natively via read_only file open
    server_side_cursors=False,
    supported_languages=["sql"],
)

ACCESS_CAPABILITIES = EngineCapabilities(
    engine_type="access",
    transactions=True,
    savepoints=False,  # Access does not support savepoints
    ddl_transactions=False,  # Access DDL is not transactional
    cancellation=True,  # pyodbc cursor.cancel() / query timeout
    parameter_styles=["qmark"],
    explain_supported=False,
    explain_formats=[],
    identifier_quote_char="[",
    default_schema="default",
    preview_rollback_safe=False,
    write_observation=True,
    read_only_transactions=False,
    server_side_cursors=False,
    supported_languages=["sql"],
)

SNOWFLAKE_CAPABILITIES = EngineCapabilities(
    engine_type="snowflake",
    transactions=True,
    savepoints=False,  # Snowflake does not support savepoints
    ddl_transactions=False,  # Snowflake DDL implicitly commits
    cancellation=True,  # SYSTEM$CANCEL_QUERY
    parameter_styles=["qmark", "numeric"],
    explain_supported=True,
    explain_formats=["text", "json"],
    identifier_quote_char='"',
    default_schema="PUBLIC",
    preview_rollback_safe=False,
    write_observation=True,
    read_only_transactions=False,
    server_side_cursors=False,
    supported_languages=["sql", "javascript", "python"],
    is_managed_service=True,
    session_state_persistent=True,
    superuser_permitted=False,
)

