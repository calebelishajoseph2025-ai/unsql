"""Database engine capability models, adapters, and execution primitives (Rank 2)."""

from __future__ import annotations

from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import (
    DUCKDB_CAPABILITIES,
    MANAGED_POSTGRES_CAPABILITIES,
    MYSQL_CAPABILITIES,
    ORACLE_CAPABILITIES,
    POSTGRES_CAPABILITIES,
    SNOWFLAKE_CAPABILITIES,
    SQLITE_CAPABILITIES,
    EngineCapabilities,
    ParameterStyle,
)
from unsql.engines.drift import (
    ResourceDrift,
    SchemaDriftReport,
    detect_schema_drift,
)
from unsql.engines.duckdb import (
    DuckDBConnectionConfig,
    DuckDBDiagnostics,
    DuckDBEngineAdapter,
    diagnose_duckdb_driver,
    parse_duckdb_dsn,
)
from unsql.engines.execution import (
    DEFAULT_LIMITS,
    DEFAULT_MAX_CELL_BYTES,
    DEFAULT_MAX_ROWS,
    HARD_MAX_CELL_BYTES,
    HARD_MAX_ROWS,
    ExecutionLimits,
    format_cell_value,
    format_execution_rows,
)
from unsql.engines.guidance import (
    ConnectionGuidance,
    generate_connection_guidance,
    generate_pg_dump_guidance,
    generate_pg_restore_guidance,
    generate_pgpass_entry,
)
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.oracle import OracleEngineAdapter, parse_oracle_dsn
from unsql.engines.postgres import (
    POSTGRES_BOOTSTRAP_READONLY_STATEMENTS,
    POSTGRES_BOOTSTRAP_STATEMENTS,
    ManagedPostgresConnectionConfig,
    ManagedPostgresEngineAdapter,
    PostgresEngineAdapter,
    parse_managed_pg_dsn,
)
from unsql.engines.sqlite import SqliteEngineAdapter

__all__ = [
    "DEFAULT_LIMITS",
    "DEFAULT_MAX_CELL_BYTES",
    "DEFAULT_MAX_ROWS",
    "DUCKDB_CAPABILITIES",
    "HARD_MAX_CELL_BYTES",
    "HARD_MAX_ROWS",
    "MANAGED_POSTGRES_CAPABILITIES",
    "MYSQL_CAPABILITIES",
    "ORACLE_CAPABILITIES",
    "POSTGRES_BOOTSTRAP_READONLY_STATEMENTS",
    "POSTGRES_BOOTSTRAP_STATEMENTS",
    "POSTGRES_CAPABILITIES",
    "SNOWFLAKE_CAPABILITIES",
    "SQLITE_CAPABILITIES",
    "ConnectionGuidance",
    "DuckDBConnectionConfig",
    "DuckDBDiagnostics",
    "DuckDBEngineAdapter",
    "EngineAdapter",
    "EngineCapabilities",
    "EngineHealth",
    "ExecutionLimits",
    "ManagedPostgresConnectionConfig",
    "ManagedPostgresEngineAdapter",
    "OracleEngineAdapter",
    "ParameterStyle",
    "PostgresEngineAdapter",
    "ResourceDrift",
    "SchemaDriftReport",
    "SqliteEngineAdapter",
    "detect_schema_drift",
    "diagnose_duckdb_driver",
    "format_cell_value",
    "format_execution_rows",
    "generate_connection_guidance",
    "generate_pg_dump_guidance",
    "generate_pg_restore_guidance",
    "generate_pgpass_entry",
    "introspect_sqlite",
    "parse_duckdb_dsn",
    "parse_managed_pg_dsn",
    "parse_oracle_dsn",
]
