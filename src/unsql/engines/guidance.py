"""Deterministic native-client connection guidance.

Enforces INV-15, D-15, and D-161.
"""

from __future__ import annotations

import shlex
import urllib.parse
from dataclasses import dataclass, field
from typing import Literal

from unsql.domain.contracts import ConnectionContext
from unsql.domain.redaction import redact_secrets

ShellType = Literal["pwsh", "bash", "cmd"]


@dataclass(frozen=True)
class ConnectionGuidance:
    """Shell-appropriate native database client CLI guidance (INV-15)."""

    client_executable: str
    command_line: str
    environment_variables: dict[str, str] = field(default_factory=dict)
    shell_notes: list[str] = field(default_factory=list)
    is_redacted: bool = True


def _quote_arg(arg: str, shell_syntax: ShellType) -> str:
    """Quote an argument safely for the target shell syntax."""
    if not arg:
        return '""'
    if shell_syntax == "bash":
        return shlex.quote(arg)
    if any(c in arg for c in " \t\n\r\"'$;`&|<>*?"):
        escaped = arg.replace('"', '`"' if shell_syntax == "pwsh" else '""')
        return f'"{escaped}"'
    return arg


def _guidance_sqlite(context: ConnectionContext, shell_syntax: ShellType) -> ConnectionGuidance:
    client = "sqlite3"
    db = context.database_name.strip()
    args: list[str] = []
    notes: list[str] = []

    if context.read_only:
        args.append("-readonly")
        notes.append("Connecting in read-only mode (-readonly)")

    if not db or db == ":memory:":
        args.append(":memory:")
        notes.append("In-memory SQLite instance; data is volatile to session lifetime")
    else:
        args.append(db)

    quoted_args = " ".join(_quote_arg(a, shell_syntax) for a in args)
    cmd = f"{client} {quoted_args}" if quoted_args else client
    return ConnectionGuidance(
        client_executable=client,
        command_line=cmd,
        environment_variables={},
        shell_notes=notes,
        is_redacted=False,
    )


def _parse_postgres_conn_info(
    context: ConnectionContext,
) -> tuple[str, str, str, str, str | None]:
    """Parse (host, port, user, db, password) from context.database_name or context properties."""
    db_raw = context.database_name.strip()
    host = "127.0.0.1"
    port = "5432"
    user = context.role_name or "postgres"
    db = db_raw or "postgres"
    password = context.secret_references.get("password")

    if db_raw.startswith(("postgresql://", "postgres://")):
        parsed = urllib.parse.urlparse(db_raw)
        if parsed.hostname:
            host = parsed.hostname
        if parsed.port:
            port = str(parsed.port)
        if parsed.username:
            user = parsed.username
        if parsed.password:
            password = parsed.password
        db = parsed.path.lstrip("/") if parsed.path and parsed.path != "/" else "postgres"

    return host, port, user, db, password


def _guidance_postgres(
    context: ConnectionContext,
    shell_syntax: ShellType,
    reveal_secrets: bool,
) -> ConnectionGuidance:
    client = "psql"
    notes: list[str] = []
    host, port, user, db, password = _parse_postgres_conn_info(context)

    args = ["-h", host, "-p", port, "-U", user, "-d", db]

    if context.read_only:
        args.extend(["-v", "default_transaction_read_only=on"])
        notes.append("Connecting in read-only mode (default_transaction_read_only=on)")

    if context.schema_name and context.schema_name != "public":
        args.extend(["-c", f"SET search_path = {context.schema_name};"])
        notes.append(f"Configured search_path to '{context.schema_name}'")

    env_vars: dict[str, str] = {}
    if password:
        if reveal_secrets:
            env_vars["PGPASSWORD"] = password
            notes.append("WARNING: Plaintext credentials exposed via reveal_secrets")
            is_redacted = False
        else:
            env_vars["PGPASSWORD"] = "[REDACTED]"
            notes.append("Password withheld by default (INV-15)")
            is_redacted = True
    else:
        is_redacted = False

    quoted_args = " ".join(_quote_arg(a, shell_syntax) for a in args)
    cmd = f"{client} {quoted_args}"
    return ConnectionGuidance(
        client_executable=client,
        command_line=cmd,
        environment_variables=env_vars,
        shell_notes=notes,
        is_redacted=is_redacted,
    )


def generate_pgpass_entry(
    context: ConnectionContext,
    *,
    reveal_secrets: bool = False,
) -> str:
    """Generate a .pgpass formatted entry: hostname:port:database:username:password (D-161)."""
    host, port, user, db, password = _parse_postgres_conn_info(context)
    pw_str = password if (reveal_secrets and password) else "[REDACTED]"
    return f"{host}:{port}:{db}:{user}:{pw_str}"


def generate_pg_dump_guidance(  # noqa: PLR0913
    context: ConnectionContext,
    *,
    target_file: str,
    format_type: Literal["custom", "plain", "directory", "tar"] = "custom",
    schema_only: bool = False,
    data_only: bool = False,
    table: str | None = None,
    shell_syntax: ShellType = "pwsh",
    reveal_secrets: bool = False,
) -> ConnectionGuidance:
    """Generate shell-safe, secret-safe pg_dump command guidance (INV-15, D-161)."""
    client = "pg_dump"
    host, port, user, db, password = _parse_postgres_conn_info(context)
    notes: list[str] = []
    args = ["-h", host, "-p", port, "-U", user]

    fmt_flag = {
        "custom": "-F c",
        "plain": "-F p",
        "directory": "-F d",
        "tar": "-F t",
    }.get(format_type, "-F c")
    args.extend(fmt_flag.split())

    if schema_only:
        args.append("-s")
        notes.append("Dumping schema definition only (-s)")
    elif data_only:
        args.append("-a")
        notes.append("Dumping data only (-a)")

    if table:
        args.extend(["-t", table])

    args.extend(["-f", target_file])
    args.append(db)

    env_vars: dict[str, str] = {}
    if password:
        if reveal_secrets:
            env_vars["PGPASSWORD"] = password
            notes.append("WARNING: Plaintext credentials exposed via reveal_secrets")
            is_redacted = False
        else:
            env_vars["PGPASSWORD"] = "[REDACTED]"
            notes.append("Password withheld by default (INV-15)")
            is_redacted = True
    else:
        is_redacted = False

    quoted_args = " ".join(_quote_arg(a, shell_syntax) for a in args)
    cmd = f"{client} {quoted_args}"
    return ConnectionGuidance(
        client_executable=client,
        command_line=cmd,
        environment_variables=env_vars,
        shell_notes=notes,
        is_redacted=is_redacted,
    )


def generate_pg_restore_guidance(  # noqa: PLR0913
    context: ConnectionContext,
    *,
    source_file: str,
    clean: bool = False,
    single_transaction: bool = False,
    table: str | None = None,
    shell_syntax: ShellType = "pwsh",
    reveal_secrets: bool = False,
) -> ConnectionGuidance:
    """Generate shell-safe, secret-safe pg_restore command guidance (INV-15, D-161)."""
    client = "pg_restore"
    host, port, user, db, password = _parse_postgres_conn_info(context)
    notes: list[str] = []
    args = ["-h", host, "-p", port, "-U", user, "-d", db]

    if clean:
        args.append("--clean")
        notes.append("Drop database objects before recreating them (--clean)")
    if single_transaction:
        args.append("--single-transaction")
        notes.append("Restore as a single atomic transaction (--single-transaction)")
    if table:
        args.extend(["-t", table])

    args.append(source_file)

    env_vars: dict[str, str] = {}
    if password:
        if reveal_secrets:
            env_vars["PGPASSWORD"] = password
            notes.append("WARNING: Plaintext credentials exposed via reveal_secrets")
            is_redacted = False
        else:
            env_vars["PGPASSWORD"] = "[REDACTED]"
            notes.append("Password withheld by default (INV-15)")
            is_redacted = True
    else:
        is_redacted = False

    quoted_args = " ".join(_quote_arg(a, shell_syntax) for a in args)
    cmd = f"{client} {quoted_args}"
    return ConnectionGuidance(
        client_executable=client,
        command_line=cmd,
        environment_variables=env_vars,
        shell_notes=notes,
        is_redacted=is_redacted,
    )


def _guidance_mysql(
    context: ConnectionContext,
    shell_syntax: ShellType,
    reveal_secrets: bool,
) -> ConnectionGuidance:
    client = "mysql"
    host = "127.0.0.1"
    port = "3306"
    user = context.role_name or "root"
    db = context.database_name

    args = ["-h", host, "-P", port, "-u", user]
    if context.secret_references:
        args.append("-p[REDACTED]" if not reveal_secrets else "-p")
        is_redacted = not reveal_secrets
    else:
        is_redacted = False
    if db:
        args.append(db)

    quoted_args = " ".join(_quote_arg(a, shell_syntax) for a in args)
    cmd = f"{client} {quoted_args}"
    return ConnectionGuidance(
        client_executable=client,
        command_line=redact_secrets(cmd) if not reveal_secrets else cmd,
        environment_variables={},
        shell_notes=[],
        is_redacted=is_redacted,
    )


def generate_connection_guidance(
    context: ConnectionContext,
    *,
    shell_syntax: ShellType = "pwsh",
    reveal_secrets: bool = False,
) -> ConnectionGuidance:
    """Generate shell-appropriate CLI command to connect to database without leaking credentials."""
    engine = context.engine

    if engine == "sqlite":
        return _guidance_sqlite(context, shell_syntax)
    if engine == "postgres":
        return _guidance_postgres(context, shell_syntax, reveal_secrets)
    if engine in ("mysql", "mariadb"):
        return _guidance_mysql(context, shell_syntax, reveal_secrets)

    client = str(engine)
    cmd = f"{client} --database {_quote_arg(context.database_name, shell_syntax)}"
    return ConnectionGuidance(
        client_executable=client,
        command_line=cmd,
        environment_variables={},
        shell_notes=[f"Generic CLI guidance for engine {engine}"],
        is_redacted=False,
    )
