"""Engine-native command equivalents and deterministic introspection (D-89, D-127, D-128).

Implements deterministic introspection commands that replace native client commands:
- /describe <object> (psql \\d, SQL*Plus DESC)
- /tables
- /triggers [table]
- /routines
- /sequences
- /source <object>
- /errors (compile errors; Oracle USER_ERRORS, PostgreSQL error position)
- /explain <statement>
- /more and /prev (cursor paging with 60s idle timeout and 100,000-row ceiling per D-74, D-127)

Strictly denies native client commands that run programs or scripts:
- \\!, \\i, HOST, @script, .shell, /run, /exec, /shell (D-128)
Unknown slash commands are errors and are never forwarded to a model (D-89).
"""

from __future__ import annotations

import contextlib
import hashlib
import re
import shlex
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from unsql.domain.contracts import (
    SchemaSnapshot,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.base import EngineAdapter
from unsql.runtime.grounding import GroundingSnapshot
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from unsql.sql.validator import ensure_valid_for_execution


def compute_sha256(text: str) -> str:
    """Compute hex SHA-256 digest of normalized text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_explain_query(sql: str, snapshot: SchemaSnapshot, dialect: str) -> None:
    """Validate the single read that will be passed to native estimated-plan tooling."""
    parsed = parse_statement(sql, dialect=dialect)
    analyzed = analyze_statement(parsed, schema_snapshot=snapshot, dialect=dialect)
    if analyzed.risk_class != "read":
        raise PolicyError(
            "Explain requires a single read-only query.", error_code=ErrorCode.POLICY_DENIED
        )
    ensure_valid_for_execution(analyzed, snapshot, parsed_statement=parsed)


# Strictly prohibited script-running or host-executing commands (D-128)
PROHIBITED_COMMANDS: frozenset[str] = frozenset(
    {
        "\\!",
        "\\i",
        "host",
        "@",
        ".shell",
        "/run",
        "/exec",
        "/shell",
        "/sh",
        "/bash",
        "/spawn",
        "\\run",
        "\\exec",
    }
)

# Allowed slash and dot commands table (D-89, D-115, D-116, D-124, D-127, D-128)
ALLOWED_COMMANDS: frozenset[str] = frozenset(
    {
        "/describe",
        "/tables",
        "/triggers",
        "/routines",
        "/sequences",
        "/source",
        "/errors",
        "/explain",
        "/more",
        "/prev",
        "/trust-function",
        "/help",
        "/schema",
        "/connections",
        "/use",
        "/mode",
        "/model",
        "/audit",
        "/plan",
        "/undo",
        "/report",
        "/resume",
        "/init",
        "/export",
        "/to_csv",
        ".help",
        ".tables",
        ".schema",
        ".quit",
    }
)


@dataclass
class ErrorRecord:
    """Record of a recent compile or execution error."""

    message: str
    error_code: str | None = None
    engine_code: str | None = None
    line: int | None = None
    position: int | None = None
    hint: str | None = None
    detail: str | None = None
    sql: str | None = None
    timestamp: float = field(default_factory=time.time)


class ErrorTracker:
    """Session-scoped error recorder for /errors inspection."""

    def __init__(self) -> None:
        self._last_error: ErrorRecord | None = None

    def record_error(  # noqa: PLR0913
        self,
        message: str,
        *,
        error_code: str | None = None,
        engine_code: str | None = None,
        line: int | None = None,
        position: int | None = None,
        hint: str | None = None,
        detail: str | None = None,
        sql: str | None = None,
    ) -> None:
        self._last_error = ErrorRecord(
            message=message,
            error_code=error_code,
            engine_code=engine_code,
            line=line,
            position=position,
            hint=hint,
            detail=detail,
            sql=sql,
        )

    def get_last_error(self) -> ErrorRecord | None:
        return self._last_error

    def clear(self) -> None:
        self._last_error = None


@dataclass
class PagingSession:
    """State of an active paging result set (D-74, D-127)."""

    query: str
    columns: list[str]
    rows: list[Sequence[Any]]
    page_size: int = 20
    current_offset: int = 0
    last_accessed_at: float = field(default_factory=time.monotonic)
    closed: bool = False
    expired: bool = False
    max_rows_ceiling: int = 100_000
    idle_timeout_seconds: float = 60.0


class PagingManager:
    """Manages adapter-level cursor paging with 60s idle limit and 100,000-row ceiling (D-127)."""

    def __init__(
        self,
        page_size: int = 20,
        idle_timeout_seconds: float = 60.0,
        max_rows_ceiling: int = 100_000,
    ) -> None:
        self.page_size = page_size
        self.idle_timeout_seconds = idle_timeout_seconds
        self.max_rows_ceiling = max_rows_ceiling
        self._session: PagingSession | None = None

    @property
    def is_active(self) -> bool:
        if self._session is None or self._session.closed:
            return False
        if time.monotonic() - self._session.last_accessed_at > self.idle_timeout_seconds:
            self._session.closed = True
            self._session.expired = True
            return False
        return True

    def start_session(
        self,
        query: str,
        columns: list[str],
        rows: Sequence[Sequence[Any]],
        page_size: int | None = None,
    ) -> str:
        """Start a new paging session with the given rows up to ceiling."""
        size = page_size or self.page_size
        capped_rows = list(rows[: self.max_rows_ceiling])
        self._session = PagingSession(
            query=query,
            columns=columns,
            rows=capped_rows,
            page_size=size,
            current_offset=0,
            last_accessed_at=time.monotonic(),
            closed=False,
            expired=False,
            max_rows_ceiling=self.max_rows_ceiling,
            idle_timeout_seconds=self.idle_timeout_seconds,
        )
        return self._render_page(self._session, 0, size)

    def next_page(self) -> str:
        """Fetch next page (/more)."""
        if self._session is None:
            return "No active paging session. Run a query first (D-127)."
        if self._session.expired:
            return (
                "Paging session expired after 60 seconds of idle time (D-127). "
                "Please re-run your query."
            )
        if self._session.closed:
            return "No active paging session. Run a query first (D-127)."

        now = time.monotonic()
        if now - self._session.last_accessed_at > self._session.idle_timeout_seconds:
            self._session.closed = True
            self._session.expired = True
            return (
                "Paging session expired after 60 seconds of idle time (D-127). "
                "Please re-run your query."
            )

        total_rows = len(self._session.rows)
        next_offset = self._session.current_offset + self._session.page_size
        if next_offset >= total_rows:
            self._session.last_accessed_at = now
            return f"End of result set reached ({total_rows} total rows)."

        self._session.current_offset = next_offset
        self._session.last_accessed_at = now
        return self._render_page(self._session, next_offset, self._session.page_size)

    def prev_page(self) -> str:
        """Fetch previous page (/prev)."""
        if self._session is None:
            return "No active paging session. Run a query first (D-127)."
        if self._session.expired:
            return (
                "Paging session expired after 60 seconds of idle time (D-127). "
                "Please re-run your query."
            )
        if self._session.closed:
            return "No active paging session. Run a query first (D-127)."

        now = time.monotonic()
        if now - self._session.last_accessed_at > self._session.idle_timeout_seconds:
            self._session.closed = True
            self._session.expired = True
            return (
                "Paging session expired after 60 seconds of idle time (D-127). "
                "Please re-run your query."
            )

        if self._session.current_offset <= 0:
            self._session.last_accessed_at = now
            return "Already at the beginning of the result set."

        prev_offset = max(0, self._session.current_offset - self._session.page_size)
        self._session.current_offset = prev_offset
        self._session.last_accessed_at = now
        return self._render_page(self._session, prev_offset, self._session.page_size)

    def close(self) -> None:
        if self._session:
            self._session.closed = True
            self._session = None

    def _render_page(self, session: PagingSession, offset: int, size: int) -> str:
        page_rows = session.rows[offset : offset + size]
        total = len(session.rows)
        ceiling_note = (
            f" [Ceiling reached at {session.max_rows_ceiling} rows (D-74)]"
            if total >= session.max_rows_ceiling
            else ""
        )
        header = f"Page: rows {offset + 1}-{offset + len(page_rows)} of {total}{ceiling_note}"
        table = format_table(session.columns, [[str(c) for c in r] for r in page_rows])
        return f"{header}\n\n{table}\n\n(Use /more for next page, /prev for previous page)"


def format_table(headers: list[str], rows: list[list[str]]) -> str:
    """Format data into a neat aligned text table."""
    if not headers and not rows:
        return "(empty)"
    col_widths = [len(h) for h in headers]
    for row in rows:
        for idx, val in enumerate(row):
            if idx < len(col_widths):
                col_widths[idx] = max(col_widths[idx], len(val))
            else:
                col_widths.append(len(val))

    header_line = " | ".join(h.ljust(col_widths[i]) for i, h in enumerate(headers))
    separator_line = "-+-".join("-" * col_widths[i] for i in range(len(headers)))
    data_lines = [
        " | ".join(
            row[i].ljust(col_widths[i]) if i < len(row) else "".ljust(col_widths[i])
            for i in range(len(headers))
        )
        for row in rows
    ]
    return f"{header_line}\n{separator_line}\n" + "\n".join(data_lines)


@dataclass
class CommandResult:
    """Result of executing an engine-native introspection command."""

    success: bool
    output: str
    command_name: str
    args: list[str] = field(default_factory=list)


class CommandHandler:
    """Executes deterministic slash and dot introspection commands (D-89, D-127, D-128)."""

    def __init__(
        self,
        paging_manager: PagingManager | None = None,
        error_tracker: ErrorTracker | None = None,
    ) -> None:
        self.paging = paging_manager or PagingManager()
        self.error_tracker = error_tracker or ErrorTracker()

    def handle(  # noqa: PLR0911, PLR0912
        self,
        command_str: str,
        adapter: EngineAdapter,
        grounding: GroundingSnapshot | None = None,
    ) -> CommandResult:
        """Parse and execute a slash or dot command.

        Strictly enforces:
        1. Script and host execution commands (\\!, \\i, HOST, @, .shell) are prohibited (D-128).
        2. Unknown commands fail closed and are NEVER forwarded to an AI model (D-89).
        3. Deterministic introspection commands execute strictly in read-only mode.
        """
        raw = command_str.strip()
        if not raw:
            return CommandResult(success=True, output=self._get_help(), command_name="/help")

        # Check for prohibited prefixes before shlex parsing
        raw_lower = raw.lower()
        if (
            raw_lower.startswith("\\!")
            or raw_lower.startswith("\\i")
            or raw_lower.startswith("@")
            or re.match(r"^host\b", raw_lower)
        ):
            msg = (
                f"Command '{raw.split()[0]}' is prohibited. "
                "Native client commands that run programs or scripts "
                "(\\!, \\i, HOST, @script, .shell) never exist in UNSQL (D-128)."
            )
            raise PolicyError(msg, error_code=ErrorCode.POLICY_DENIED)

        # Parse command arguments with shlex (D-89)
        try:
            tokens = shlex.split(raw)
        except ValueError as err:
            return CommandResult(
                success=False,
                output=f"Command syntax error: {err}",
                command_name="unknown",
            )

        if not tokens:
            return CommandResult(success=True, output=self._get_help(), command_name="/help")

        cmd = tokens[0]
        args = tokens[1:]
        cmd_lower = cmd.lower()

        # Check prohibited set
        if cmd_lower in PROHIBITED_COMMANDS or cmd_lower.startswith("@"):
            msg = (
                f"Command '{cmd}' is prohibited. "
                "Native client commands that run programs or scripts "
                "(\\!, \\i, HOST, @script, .shell) never exist in UNSQL (D-128)."
            )
            raise PolicyError(msg, error_code=ErrorCode.POLICY_DENIED)

        # Check allowed table (D-89, D-128)
        if cmd_lower not in ALLOWED_COMMANDS:
            allowed_list = ", ".join(sorted(ALLOWED_COMMANDS))
            msg = (
                f"Unknown command '{cmd}'. Available commands: {allowed_list}. "
                "Unknown slash commands are an error and are never forwarded "
                "to AI models (D-89, D-128)."
            )
            raise PolicyError(msg, error_code=ErrorCode.POLICY_DENIED)

        # Dispatch command
        snapshot = grounding.schema_snapshot if grounding else adapter.introspect()

        if cmd_lower in ("/tables", ".tables"):
            return self._handle_tables(snapshot, cmd)
        if cmd_lower in ("/describe",):
            return self._handle_describe(snapshot, args, cmd)
        if cmd_lower in ("/schema", ".schema"):
            return self._handle_schema(snapshot, args, cmd)
        if cmd_lower == "/triggers":
            return self._handle_triggers(snapshot, args, cmd)
        if cmd_lower == "/routines":
            return self._handle_routines(snapshot, args, cmd)
        if cmd_lower == "/sequences":
            return self._handle_sequences(snapshot, args, cmd)
        if cmd_lower == "/source":
            return self._handle_source(snapshot, adapter, args, cmd)
        if cmd_lower == "/errors":
            return self._handle_errors(cmd)
        if cmd_lower == "/explain":
            return self._handle_explain(adapter, raw[len(cmd) :].strip(), cmd, snapshot)
        if cmd_lower == "/more":
            return CommandResult(success=True, output=self.paging.next_page(), command_name=cmd)
        if cmd_lower == "/prev":
            return CommandResult(success=True, output=self.paging.prev_page(), command_name=cmd)
        if cmd_lower in ("/help", ".help"):
            return CommandResult(success=True, output=self._get_help(), command_name=cmd)
        if cmd_lower == "/resume":
            return CommandResult(
                success=True,
                output="Resume command dispatched to workflow manager.",
                command_name=cmd,
            )
        if cmd_lower in ("/export", "/to_csv"):
            return CommandResult(
                success=True,
                output=(
                    "Usage: /export [output_file.csv] <SELECT query>\n"
                    "Note: In the TUI, typing /export opens the interactive export query popup."
                ),
                command_name=cmd,
                args=args,
            )
        if cmd_lower == ".quit":
            return CommandResult(success=True, output="Session ended.", command_name=cmd)
        if cmd_lower == "/trust-function":
            if adapter.context.engine == "oracle":
                return CommandResult(
                    success=False,
                    output="Pinning Oracle functions is unavailable under the current policy.",
                    command_name=cmd,
                )
            return CommandResult(
                success=True,
                output=(
                    "Use /trust-function <schema.name> to pin a function "
                    "in user-global config (D-124)."
                ),
                command_name=cmd,
                args=args,
            )

        return CommandResult(
            success=True,
            output=f"Command {cmd} acknowledged.",
            command_name=cmd,
            args=args,
        )

    def _handle_tables(self, snapshot: SchemaSnapshot, cmd: str) -> CommandResult:
        rows: list[list[str]] = []
        for t in sorted(snapshot.tables, key=lambda x: x.name):
            pk_cols = [
                c.name
                for c in t.columns
                if any(ct.type == "primary_key" and c.name in ct.columns for ct in t.constraints)
            ]
            pk_str = ", ".join(pk_cols) if pk_cols else "-"
            rows.append([t.name, "TABLE", str(len(t.columns)), pk_str])
        for v in sorted(snapshot.views, key=lambda x: x.name):
            rows.append([v.name, "VIEW", str(len(v.columns)), "-"])
        for mv in sorted(snapshot.materialized_views, key=lambda x: x.name):
            rows.append([mv.name, "MATERIALIZED VIEW", str(len(mv.columns)), "-"])

        if not rows:
            return CommandResult(success=True, output="No tables or views found.", command_name=cmd)

        out = format_table(["Name", "Type", "Columns", "Primary Key"], rows)
        return CommandResult(success=True, output=out, command_name=cmd)

    def _handle_describe(  # noqa: PLR0911, PLR0912
        self, snapshot: SchemaSnapshot, args: list[str], cmd: str
    ) -> CommandResult:
        if not args:
            return CommandResult(
                success=False,
                output="Usage: /describe <object_name> (e.g. /describe accounts)",
                command_name=cmd,
            )
        target = args[0].strip().lower()

        # 1. Search Tables
        for t in snapshot.tables:
            if t.name.lower() == target:
                lines = [f"Table: {t.name}", f"Row-Level Security: {t.row_level_security}", ""]
                col_rows = []
                for c in t.columns:
                    col_rows.append(
                        [
                            c.name,
                            c.data_type,
                            "YES" if c.nullable else "NO",
                            c.default_value or "-",
                            "YES" if c.sensitive else "NO",
                        ]
                    )
                lines.append("COLUMNS:")
                lines.append(
                    format_table(["Name", "Type", "Nullable", "Default", "Sensitive"], col_rows)
                )

                if t.constraints:
                    lines.append("\nCONSTRAINTS:")
                    c_rows = [
                        [ct.name, ct.type, ", ".join(ct.columns), ct.referenced_table or "-"]
                        for ct in t.constraints
                    ]
                    lines.append(format_table(["Name", "Type", "Columns", "Ref Table"], c_rows))

                if t.indexes:
                    lines.append("\nINDEXES:")
                    i_rows = [
                        [idx.name, ", ".join(idx.columns), "YES" if idx.unique else "NO"]
                        for idx in t.indexes
                    ]
                    lines.append(format_table(["Name", "Columns", "Unique"], i_rows))

                triggers = [tr for tr in snapshot.triggers if tr.table_name.lower() == target]
                if triggers:
                    lines.append("\nTRIGGERS:")
                    tr_rows = [
                        [tr.name, tr.timing.upper(), ", ".join(e.upper() for e in tr.events)]
                        for tr in triggers
                    ]
                    lines.append(format_table(["Name", "Timing", "Events"], tr_rows))

                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        # 2. Search Views & Materialized Views
        for v in snapshot.views:
            if v.name.lower() == target:
                lines = [f"View: {v.name}", "\nCOLUMNS:"]
                col_rows = [[c.name, c.data_type, "YES" if c.nullable else "NO"] for c in v.columns]
                lines.append(format_table(["Name", "Type", "Nullable"], col_rows))
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        for mv in snapshot.materialized_views:
            if mv.name.lower() == target:
                lines = [
                    f"Materialized View: {mv.name}",
                    f"Populated: {mv.populated}",
                    f"Source Hash: {mv.source_hash or '-'}",
                    "\nCOLUMNS:",
                ]
                col_rows = [
                    [c.name, c.data_type, "YES" if c.nullable else "NO"] for c in mv.columns
                ]
                lines.append(format_table(["Name", "Type", "Nullable"], col_rows))
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        # 3. Search Routines
        for r in snapshot.routines:
            if r.name.lower() == target:
                sec = "DEFINER" if r.security_definer else "INVOKER"
                lines = [
                    f"Routine: {r.name}",
                    f"Kind: {r.kind.upper()}",
                    f"Language: {r.language}",
                    f"Security: {sec}",
                    f"Volatility: {r.volatility or '-'}",
                    f"Compile Status: {r.compile_status}",
                    f"Source Hash: {r.source_hash or '-'}",
                ]
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        # 4. Search Triggers
        for tr in snapshot.triggers:
            if tr.name.lower() == target:
                lines = [
                    f"Trigger: {tr.name}",
                    f"Table: {tr.table_name}",
                    f"Timing: {tr.timing.upper()}",
                    f"Events: {', '.join(e.upper() for e in tr.events)}",
                    f"When: {tr.when_clause or '-'}",
                    f"Source Hash: {tr.source_hash or '-'}",
                ]
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        # 5. Search Sequences
        for s in snapshot.sequences:
            if s.name.lower() == target:
                lines = [
                    f"Sequence: {s.name}",
                    f"Data Type: {s.data_type}",
                    f"Start Value: {s.start_value}",
                    f"Increment By: {s.increment_by}",
                    f"Min: {s.min_value}",
                    f"Max: {s.max_value}",
                ]
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        # 6. Search Types
        for tp in snapshot.types:
            if tp.name.lower() == target:
                lines = [
                    f"Type: {tp.name}",
                    f"Kind: {tp.kind}",
                    f"Base Type: {tp.base_type or '-'}",
                    f"Values: {', '.join(tp.values) if tp.values else '-'}",
                ]
                return CommandResult(
                    success=True, output="\n".join(lines), command_name=cmd, args=args
                )

        return CommandResult(
            success=False,
            output=f"Object '{target}' not found in current schema snapshot.",
            command_name=cmd,
            args=args,
        )

    def _handle_schema(self, snapshot: SchemaSnapshot, args: list[str], cmd: str) -> CommandResult:
        table_filter = args[0].lower() if args else None
        lines = []
        for t in snapshot.tables:
            if table_filter and t.name.lower() != table_filter:
                continue
            cols = ", ".join(f"{c.name} {c.data_type}" for c in t.columns)
            lines.append(f"CREATE TABLE {t.name} ({cols});")

        if not lines:
            msg = f"Table '{table_filter}' not found." if table_filter else "No tables found."
            return CommandResult(success=False, output=msg, command_name=cmd, args=args)

        return CommandResult(success=True, output="\n".join(lines), command_name=cmd, args=args)

    def _handle_triggers(
        self, snapshot: SchemaSnapshot, args: list[str], cmd: str
    ) -> CommandResult:
        table_filter = args[0].lower() if args else None
        triggers = snapshot.triggers
        if table_filter:
            triggers = [t for t in triggers if t.table_name.lower() == table_filter]

        if not triggers:
            msg = (
                f"No triggers found on table '{args[0]}'."
                if table_filter
                else "No triggers found in database."
            )
            return CommandResult(success=True, output=msg, command_name=cmd, args=args)

        rows = [
            [
                t.name,
                t.table_name,
                t.timing.upper(),
                ", ".join(e.upper() for e in t.events),
                (t.source_hash or "-")[:8],
            ]
            for t in sorted(triggers, key=lambda x: x.name)
        ]
        out = format_table(["Trigger Name", "Table", "Timing", "Events", "Hash"], rows)
        return CommandResult(success=True, output=out, command_name=cmd, args=args)

    def _handle_routines(
        self, snapshot: SchemaSnapshot, _args: list[str], cmd: str
    ) -> CommandResult:
        if not snapshot.routines:
            return CommandResult(
                success=True, output="No routines found in database.", command_name=cmd
            )

        rows = [
            [
                r.name,
                r.kind.upper(),
                r.language,
                "DEFINER" if r.security_definer else "INVOKER",
                (r.source_hash or "-")[:8],
            ]
            for r in sorted(snapshot.routines, key=lambda x: x.name)
        ]
        out = format_table(["Routine Name", "Kind", "Language", "Security", "Hash"], rows)
        return CommandResult(success=True, output=out, command_name=cmd)

    def _handle_sequences(
        self, snapshot: SchemaSnapshot, _args: list[str], cmd: str
    ) -> CommandResult:
        if not snapshot.sequences:
            return CommandResult(
                success=True, output="No sequences found in database.", command_name=cmd
            )

        rows = [
            [
                s.name,
                s.data_type,
                str(s.start_value),
                str(s.increment_by),
                str(s.min_value),
                str(s.max_value),
            ]
            for s in sorted(snapshot.sequences, key=lambda x: x.name)
        ]
        out = format_table(["Sequence Name", "Data Type", "Start", "Increment", "Min", "Max"], rows)
        return CommandResult(success=True, output=out, command_name=cmd)

    def _handle_source(
        self,
        snapshot: SchemaSnapshot,
        adapter: EngineAdapter,
        args: list[str],
        cmd: str,
    ) -> CommandResult:
        if not args:
            return CommandResult(
                success=False,
                output="Usage: /source <object_name> (e.g. /source my_function)",
                command_name=cmd,
            )
        target = args[0].strip().lower()
        dialect = adapter.context.engine

        source_code: str | None = None
        obj_kind = "object"
        raw_conn = getattr(adapter, "raw_connection", None)

        if raw_conn is not None:
            if dialect == "oracle":
                obj_kind, source_code = self._oracle_source(raw_conn, target.upper())
            elif dialect == "sqlite":
                with contextlib.suppress(Exception):
                    cur = raw_conn.cursor()
                    cur.execute(
                        "SELECT type, sql FROM sqlite_master WHERE LOWER(name)=LOWER(?);",
                        (target,),
                    )
                    r = cur.fetchone()
                    if r and r[1]:
                        obj_kind = r[0]
                        source_code = r[1]
                    cur.close()

            elif dialect == "postgres":
                with contextlib.suppress(Exception), raw_conn.cursor() as cur:
                    # Check routine
                    cur.execute(
                        "SELECT 'routine', pg_get_functiondef(p.oid) AS src FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE LOWER(p.proname)=LOWER(%s) AND n.nspname NOT IN "
                        "('pg_catalog', 'information_schema') LIMIT 1;",
                        (target,),
                    )
                    r = cur.fetchone()
                    if r:
                        obj_kind = "routine"
                        source_code = r.get("src") if isinstance(r, dict) else r[1]
                    else:
                        # Check trigger
                        cur.execute(
                            "SELECT 'trigger', pg_get_triggerdef(t.oid) AS src FROM pg_trigger t "
                            "WHERE LOWER(t.tgname)=LOWER(%s) LIMIT 1;",
                            (target,),
                        )
                        r = cur.fetchone()
                        if r:
                            obj_kind = "trigger"
                            source_code = r.get("src") if isinstance(r, dict) else r[1]
                        else:
                            # Check view
                            cur.execute(
                                "SELECT 'view', pg_get_viewdef(c.oid) AS src FROM pg_class c "
                                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                                "WHERE LOWER(c.relname)=LOWER(%s) AND c.relkind='v' LIMIT 1;",
                                (target,),
                            )
                            r = cur.fetchone()
                            if r:
                                obj_kind = "view"
                                source_code = r.get("src") if isinstance(r, dict) else r[1]

        if not source_code:
            return CommandResult(
                success=False,
                output=f"Source code for '{target}' not found in current database.",
                command_name=cmd,
                args=args,
            )

        source_hash = compute_sha256(source_code)
        out = (
            f"OBJECT: {target} ({obj_kind})\n"
            f"SOURCE SHA-256: {source_hash}\n"
            f"{'-' * 40}\n"
            f"{source_code.strip()}"
        )
        return CommandResult(success=True, output=out, command_name=cmd, args=args)

    @staticmethod
    def _oracle_source(connection: Any, name: str) -> tuple[str, str | None]:
        with connection.cursor() as cur:
            cur.execute("SELECT text FROM user_views WHERE view_name = :name", {"name": name})
            row = cur.fetchone()
            if row:
                return "view query", row[0]
            cur.execute(
                "SELECT type, text FROM user_source WHERE name = :name ORDER BY type, line",
                {"name": name},
            )
            rows = cur.fetchall()
        kinds = {kind for kind, _ in rows}
        if len(kinds) != 1:
            return "object", None
        return kinds.pop().lower(), "".join(line for _, line in rows if line is not None)

    def _handle_errors(self, cmd: str) -> CommandResult:
        err = self.error_tracker.get_last_error()
        if not err:
            return CommandResult(
                success=True,
                output="No compilation or execution errors recorded.",
                command_name=cmd,
            )

        lines = [
            "LAST RECORDED ERROR:",
            f"  Code: {err.error_code or err.engine_code or '-'}",
            f"  Message: {err.message}",
        ]
        if err.line is not None:
            lines.append(f"  Line: {err.line}")
        if err.position is not None:
            lines.append(f"  Position: {err.position}")
        if err.hint:
            lines.append(f"  Hint: {err.hint}")
        if err.detail:
            lines.append(f"  Detail: {err.detail}")
        if err.sql:
            lines.append(f"  SQL: {err.sql.strip()}")

        return CommandResult(success=True, output="\n".join(lines), command_name=cmd)

    def _handle_explain(
        self, adapter: EngineAdapter, stmt: str, cmd: str, snapshot: SchemaSnapshot
    ) -> CommandResult:
        if not stmt:
            return CommandResult(
                success=False,
                output="Usage: /explain <query> (e.g. /explain SELECT * FROM accounts)",
                command_name=cmd,
            )
        explain = getattr(adapter, "explain", None)
        if not callable(explain):
            return CommandResult(
                success=False,
                output=f"Estimated plans are unavailable for {adapter.context.engine}.",
                command_name=cmd,
            )

        try:
            dialect = adapter.context.engine
            validate_explain_query(stmt, snapshot, dialect)
            result = explain(stmt)
            if dialect == "sqlite":
                details = "\n".join(" | ".join(line.split("|", 3)) for line in result)
                output = f"EXPLAIN QUERY PLAN:\nid | parent | notused | detail\n{details}"
            elif dialect == "postgres" and isinstance(result, list):
                output = "EXPLAIN:\n" + "\n".join(str(line) for line in result)
            else:
                output = "Estimated plan\n" + str(result)
            return CommandResult(success=True, output=output, command_name=cmd)
        except Exception as ex:
            self.error_tracker.record_error(str(ex), sql=stmt)
            return CommandResult(
                success=False,
                output=f"EXPLAIN failed: {ex}",
                command_name=cmd,
            )

    def _get_help(self) -> str:
        return (
            "Available UNSQL commands (D-89, D-127, D-128):\n"
            "  /describe <object>    Show columns, indexes, constraints, triggers for an object\n"
            "  /tables, .tables      List all tables, views, and materialized views\n"
            "  /triggers [table]     List database triggers (optionally for a specific table)\n"
            "  /routines             List stored functions and procedures\n"
            "  /sequences            List database sequences\n"
            "  /source <object>      Show exact source definition and SHA-256 digest\n"
            "  /errors               Show last compilation or syntax error\n"
            "  /explain <query>      Show execution plan for a SQL statement\n"
            "  /more                 Page forward in query results (60s idle limit)\n"
            "  /prev                 Page backward in query results\n"
            "  /trust-function <f>   Pin a function source hash in user-global config\n"
            "  /schema, .schema      Show schema DDL definitions\n"
            "  /help, .help          Show this help overview\n"
            "  .quit                 Exit the session"
        )
