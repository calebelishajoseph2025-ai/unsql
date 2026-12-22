"""Unit tests for PostgreSQL native client guidance (Packet 7.6, INV-15, D-161).

Tests deterministic, shell-safe command generation for psql, pg_dump, pg_restore,
and .pgpass with secret-safe defaults.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.guidance import (
    generate_connection_guidance,
    generate_pg_dump_guidance,
    generate_pg_restore_guidance,
    generate_pgpass_entry,
)


def make_pg_context(
    database: str = "unsql_test_db",
    *,
    user: str = "postgres",
    schema: str = "public",
    read_only: bool = False,
    secret_refs: dict[str, str] | None = None,
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="postgres",
        server_version="16.8",
        database_name=database,
        schema_name=schema,
        role_name=user,
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references=secret_refs or {},
    )


def test_postgres_guidance_from_dsn_redacts_password() -> None:
    """DSN containing embedded password is parsed and redacted by default (INV-15)."""
    dsn = "postgresql://app_user:super_secret_pw_999@pg-cluster.internal:5433/finance_prod"
    ctx = make_pg_context(database=dsn)

    guidance = generate_connection_guidance(ctx, shell_syntax="pwsh")
    assert guidance.client_executable == "psql"
    assert guidance.is_redacted is True
    # Password MUST NEVER be in command line arguments (ps aux protection)
    assert "super_secret_pw_999" not in guidance.command_line
    # Host, port, user, and database must be extracted correctly
    assert "-h pg-cluster.internal" in guidance.command_line
    assert "-p 5433" in guidance.command_line
    assert "-U app_user" in guidance.command_line
    assert "-d finance_prod" in guidance.command_line
    # Password environment variable is redacted by default
    assert guidance.environment_variables.get("PGPASSWORD") == "[REDACTED]"


def test_postgres_guidance_from_dsn_reveal_secrets() -> None:
    """DSN password is only surfaced in environment variable when reveal_secrets=True."""
    dsn = "postgresql://app_user:super_secret_pw_999@pg-cluster.internal:5433/finance_prod"
    ctx = make_pg_context(database=dsn)

    guidance = generate_connection_guidance(ctx, shell_syntax="pwsh", reveal_secrets=True)
    assert guidance.is_redacted is False
    assert "super_secret_pw_999" not in guidance.command_line
    assert guidance.environment_variables.get("PGPASSWORD") == "super_secret_pw_999"
    assert any("WARNING" in note for note in guidance.shell_notes)


def test_postgres_guidance_read_only_flag() -> None:
    """Read-only context sets default_transaction_read_only=on parameter."""
    ctx = make_pg_context(database="analytics_db", read_only=True)
    guidance = generate_connection_guidance(ctx, shell_syntax="pwsh")

    assert "-v default_transaction_read_only=on" in guidance.command_line
    assert any("read-only" in note.lower() for note in guidance.shell_notes)


def test_postgres_guidance_custom_schema() -> None:
    """Non-public schema adds search_path configuration."""
    ctx = make_pg_context(database="reporting", schema="reporting_v2")
    guidance = generate_connection_guidance(ctx, shell_syntax="pwsh")

    assert '-c "SET search_path = reporting_v2;"' in guidance.command_line or any(
        "search_path" in note for note in guidance.shell_notes
    )


@pytest.mark.parametrize("shell", ["pwsh", "bash", "cmd"])
def test_postgres_guidance_shell_quoting(shell: str) -> None:
    """Database and user with spaces or metacharacters are safely quoted across shells."""
    ctx = make_pg_context(
        database="sales report db",
        user="reporting user",
    )
    guidance = generate_connection_guidance(ctx, shell_syntax=shell)  # type: ignore[arg-type]

    if shell == "bash":
        assert "-U 'reporting user'" in guidance.command_line
        assert "-d 'sales report db'" in guidance.command_line
    else:
        assert '-U "reporting user"' in guidance.command_line
        assert '-d "sales report db"' in guidance.command_line


def test_generate_pgpass_entry() -> None:
    """Deterministic generation of .pgpass entry (hostname:port:database:username:password)."""
    dsn = "postgresql://db_admin:admin_secret_456@10.0.0.5:5432/corp_data"
    ctx = make_pg_context(database=dsn)

    entry_redacted = generate_pgpass_entry(ctx, reveal_secrets=False)
    assert entry_redacted == "10.0.0.5:5432:corp_data:db_admin:[REDACTED]"

    entry_revealed = generate_pgpass_entry(ctx, reveal_secrets=True)
    assert entry_revealed == "10.0.0.5:5432:corp_data:db_admin:admin_secret_456"


def test_generate_pg_dump_guidance() -> None:
    """pg_dump command generation is shell-safe and secret-safe."""
    dsn = "postgresql://backup_user:secret_bkp@127.0.0.1:5432/orders_db"
    ctx = make_pg_context(database=dsn)

    dump_guidance = generate_pg_dump_guidance(
        ctx,
        target_file="backup.dump",
        format_type="custom",
        schema_only=True,
        shell_syntax="pwsh",
    )
    assert dump_guidance.client_executable == "pg_dump"
    assert dump_guidance.is_redacted is True
    assert "secret_bkp" not in dump_guidance.command_line
    assert "-F c" in dump_guidance.command_line
    assert "-s" in dump_guidance.command_line
    assert "-f backup.dump" in dump_guidance.command_line
    assert dump_guidance.environment_variables.get("PGPASSWORD") == "[REDACTED]"


def test_generate_pg_restore_guidance() -> None:
    """pg_restore command generation is shell-safe and secret-safe."""
    dsn = "postgresql://restore_user:secret_rst@127.0.0.1:5432/orders_db"
    ctx = make_pg_context(database=dsn)

    restore_guidance = generate_pg_restore_guidance(
        ctx,
        source_file="backup.dump",
        clean=True,
        single_transaction=True,
        shell_syntax="bash",
    )
    assert restore_guidance.client_executable == "pg_restore"
    assert restore_guidance.is_redacted is True
    assert "secret_rst" not in restore_guidance.command_line
    assert "--clean" in restore_guidance.command_line
    assert "--single-transaction" in restore_guidance.command_line
    assert "backup.dump" in restore_guidance.command_line
    assert restore_guidance.environment_variables.get("PGPASSWORD") == "[REDACTED]"
