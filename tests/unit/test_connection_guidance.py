"""Unit tests for deterministic connection guidance.

Enforces INV-15, D-15, and D-161.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.engines.guidance import generate_connection_guidance


def make_context(
    engine: str = "sqlite",
    database: str = ":memory:",
    *,
    read_only: bool = False,
    secret_refs: dict[str, str] | None = None,
) -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine=engine,  # type: ignore[arg-type]
        server_version="1.0.0",
        database_name=database,
        schema_name="main",
        role_name="test_user",
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references=secret_refs or {},
    )


def test_sqlite_in_memory_guidance() -> None:
    """SQLite in-memory generates sqlite3 :memory: command."""
    ctx = make_context("sqlite", ":memory:")
    g = generate_connection_guidance(ctx, shell_syntax="pwsh")

    assert g.client_executable == "sqlite3"
    assert g.command_line == "sqlite3 :memory:"
    assert g.is_redacted is False


def test_sqlite_file_and_read_only_guidance() -> None:
    """SQLite file database includes -readonly flag when configured."""
    ctx = make_context("sqlite", "C:/data/app test.db", read_only=True)

    g_pwsh = generate_connection_guidance(ctx, shell_syntax="pwsh")
    assert "-readonly" in g_pwsh.command_line
    assert '"C:/data/app test.db"' in g_pwsh.command_line

    g_bash = generate_connection_guidance(ctx, shell_syntax="bash")
    assert "-readonly" in g_bash.command_line
    assert "'C:/data/app test.db'" in g_bash.command_line


@pytest.mark.invariant("INV-15", "positive")
def test_postgres_guidance_redacts_credentials_by_default() -> None:
    """PostgreSQL guidance masks password by default (INV-15)."""
    ctx = make_context(
        "postgres",
        "analytics",
        secret_refs={"password": "env:PG_SECRET_PASS"},
    )

    guidance = generate_connection_guidance(ctx, shell_syntax="pwsh")
    assert guidance.client_executable == "psql"
    assert guidance.is_redacted is True
    assert guidance.environment_variables.get("PGPASSWORD") == "[REDACTED]"
    assert "PG_SECRET_PASS" not in guidance.command_line
    assert "PG_SECRET_PASS" not in str(guidance.environment_variables)


def test_postgres_guidance_reveal_secrets_opt_in() -> None:
    """PostgreSQL guidance only surfaces secret reference when explicitly requested."""
    ctx = make_context(
        "postgres",
        "analytics",
        secret_refs={"password": "env:PG_SECRET_PASS"},
    )

    guidance = generate_connection_guidance(ctx, reveal_secrets=True)
    assert guidance.is_redacted is False
    assert guidance.environment_variables.get("PGPASSWORD") == "env:PG_SECRET_PASS"
    assert any("WARNING" in note for note in guidance.shell_notes)


@pytest.mark.invariant("INV-15", "positive")
def test_mysql_guidance_redacts_password_flag() -> None:
    """MySQL guidance uses -p[REDACTED] by default."""
    ctx = make_context(
        "mysql",
        "shop_db",
        secret_refs={"password": "env:MYSQL_ROOT_PW"},
    )

    guidance = generate_connection_guidance(ctx, shell_syntax="bash")
    assert guidance.client_executable == "mysql"
    assert guidance.is_redacted is True
    assert "-p[REDACTED]" in guidance.command_line
    assert "MYSQL_ROOT_PW" not in guidance.command_line


@pytest.mark.invariant("INV-15", "negative")
def test_negative_control_naive_guidance_leaks_secret() -> None:
    """Negative control: naive formatting leaks credentials into command string."""
    raw_secret = "SuperSecretDbPassword123!"  # noqa: S105
    naive_cmd = f"psql -U admin -d db -W {raw_secret}"

    assert raw_secret in naive_cmd

    ctx = make_context("postgres", "db", secret_refs={"password": "env:SUPER_SECRET"})
    safe = generate_connection_guidance(ctx)
    assert raw_secret not in safe.command_line
    assert "SUPER_SECRET" not in safe.command_line
