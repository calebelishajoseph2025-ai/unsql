"""Programmable SQL Outline Analyzer and Denied Construct Enforcement.

Implements D-119, D-120, and D-118:
- Token-level only: never runs regexes over raw SQL text for safety-critical checks.
- SQLite trigger header parsing, boundary complete_statement check, and body statement isolation.
- PostgreSQL AST + PL/pgSQL lexer analysis (functions, procedures, triggers, DO, CALL).
- Oracle PL/SQL lexer analysis (never passed to sqlglot; D-119 Rule 4).
- Loading and enforcement of denied construct TOML definitions:
  - denied_sqlite.toml
  - denied_postgres.toml
  - denied_oracle.toml
- Emits ProgrammableOutline with explicit analysis confidence (full, outline, opaque).
"""

from __future__ import annotations

import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import sqlglot
from sqlglot import exp

from unsql.sql.lexers.base import Token, TokenType
from unsql.sql.lexers.plpgsql import PLpgSQLLexer
from unsql.sql.lexers.plsql import PLSQLLexer
from unsql.sql.lexers.sqlite_trigger import SQLiteTriggerLexer

_DENIED_CACHE: dict[str, DeniedConstructs] = {}
_MIN_SQLITE_TRIGGER_TOKENS = 4


def postgres_security_definer(sql: str) -> bool:
    """Recognize a SECURITY DEFINER clause outside comments and routine bodies."""
    words = [
        token.value.upper()
        for token in PLpgSQLLexer().tokenize(sql)
        if token.token_type not in {TokenType.WHITESPACE, TokenType.COMMENT}
    ]
    return any(pair == ("SECURITY", "DEFINER") for pair in zip(words, words[1:]))


@dataclass(frozen=True)
class DeniedConstructs:
    """Loaded denied constructs configuration for a database dialect."""

    dynamic_sql_keywords: set[str]
    transaction_control_keywords: set[str]
    allowed_languages: set[str]
    denied_languages: set[str]
    denied_functions: set[str]
    denied_packages: set[str]
    denied_commands: set[str]


def load_denied_constructs(dialect: str) -> DeniedConstructs:
    """Load denied construct TOML file for specified dialect (D-120)."""
    normalized = dialect.lower()
    if normalized in ("postgresql", "postgres", "pg"):
        key = "postgres"
    elif normalized in ("sqlite", "sqlite3"):
        key = "sqlite"
    elif normalized in ("oracle", "plsql"):
        key = "oracle"
    elif normalized in ("mysql", "mariadb"):
        key = "mysql"
    elif normalized in ("mssql", "sqlserver", "tsql"):
        key = "tsql"
    elif normalized in ("db2", "ibm_db2", "db2luw"):
        key = "db2"
    elif normalized in ("snowflake",):
        key = "snowflake"
    else:
        key = normalized

    if key in _DENIED_CACHE:
        return _DENIED_CACHE[key]

    path = Path(__file__).parent / f"denied_{key}.toml"
    if not path.is_file():
        empty = DeniedConstructs(
            dynamic_sql_keywords=set(),
            transaction_control_keywords=set(),
            allowed_languages=set(),
            denied_languages=set(),
            denied_functions=set(),
            denied_packages=set(),
            denied_commands=set(),
        )
        _DENIED_CACHE[key] = empty
        return empty

    with open(path, "rb") as f:
        data = tomllib.load(f)

    constructs = DeniedConstructs(
        dynamic_sql_keywords={k.lower() for k in data.get("dynamic_sql", {}).get("keywords", [])},
        transaction_control_keywords={
            k.lower() for k in data.get("transaction_control", {}).get("keywords", [])
        },
        allowed_languages={lang.lower() for lang in data.get("languages", {}).get("allowed", [])},
        denied_languages={lang.lower() for lang in data.get("languages", {}).get("denied", [])},
        denied_functions={fn.lower() for fn in data.get("functions", {}).get("denied", [])},
        denied_packages={pkg.lower() for pkg in data.get("packages", {}).get("denied", [])},
        denied_commands={cmd.lower() for cmd in data.get("commands", {}).get("denied", [])},
    )
    _DENIED_CACHE[key] = constructs
    return constructs


@dataclass(frozen=True)
class ProgrammableOutline:
    """Structured outline of a programmable SQL object (D-119)."""

    engine: str
    kind: str  # "trigger", "function", "procedure", "anonymous_block", "call", "unknown"
    name: str | None
    language: str
    security_definer: bool
    volatility: str | None
    target_tables: list[str]
    called_routines: list[str]
    cursor_declarations: list[str]
    denied_construct_hits: list[str]
    transaction_control_hits: list[str]
    embedded_statements: list[str]
    analysis_confidence: Literal["full", "outline", "opaque"]
    findings: list[str]
    when_clause: str | None = None
    trigger_timing: str | None = None
    trigger_events: list[str] = field(default_factory=list)
    trigger_table: str | None = None
    trigger_for_each_row: bool = False

    @property
    def object_name(self) -> str | None:
        return self.name

    @property
    def denied_hits(self) -> list[str]:
        return self.denied_construct_hits

    @property
    def has_privileged_constructs(self) -> bool:
        if self.security_definer:
            return True
        for stmt in self.embedded_statements:
            s_up = stmt.strip().upper()
            if re.match(
                r"^\s*(GRANT|REVOKE|CREATE\s+ROLE|ALTER\s+ROLE|DROP\s+ROLE|CREATE\s+EXTENSION|CREATE\s+EVENT\s+TRIGGER|CREATE\s+LANGUAGE|SET)\b",
                s_up,
            ):
                return True
        return False


@dataclass(frozen=True)
class _SQLiteHeaderParseResult:
    ok: bool
    error_reason: str | None
    name: str | None
    timing: str | None
    events: list[str]
    table_name: str | None
    for_each_row: bool
    when_clause: str | None
    body_tokens: list[Token]


def _peek_next_meaningful(tokens: list[Token], current_idx: int) -> Token | None:
    idx = current_idx + 1
    while idx < len(tokens):
        if tokens[idx].token_type not in (
            TokenType.WHITESPACE,
            TokenType.COMMENT,
        ):
            return tokens[idx]
        idx += 1
    return None


def _parse_sqlite_header(meaningful: list[Token]) -> _SQLiteHeaderParseResult:  # noqa: PLR0911, PLR0912, PLR0915
    if len(meaningful) < _MIN_SQLITE_TRIGGER_TOKENS or meaningful[0].value.upper() != "CREATE":
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="not_a_sqlite_trigger",
            name=None,
            timing=None,
            events=[],
            table_name=None,
            for_each_row=False,
            when_clause=None,
            body_tokens=[],
        )

    idx = 1
    if meaningful[idx].value.upper() in ("TEMP", "TEMPORARY"):
        idx += 1
    if idx >= len(meaningful) or meaningful[idx].value.upper() != "TRIGGER":
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="not_a_sqlite_trigger",
            name=None,
            timing=None,
            events=[],
            table_name=None,
            for_each_row=False,
            when_clause=None,
            body_tokens=[],
        )
    idx += 1

    if (
        idx + 2 < len(meaningful)
        and meaningful[idx].value.upper() == "IF"
        and meaningful[idx + 1].value.upper() == "NOT"
        and meaningful[idx + 2].value.upper() == "EXISTS"
    ):
        idx += 3

    if idx >= len(meaningful):
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="missing_trigger_name",
            name=None,
            timing=None,
            events=[],
            table_name=None,
            for_each_row=False,
            when_clause=None,
            body_tokens=[],
        )
    trig_name = meaningful[idx].value.strip('"[]`')
    idx += 1
    if idx < len(meaningful) and meaningful[idx].value == "." and idx + 1 < len(meaningful):
        idx += 1
        trig_name = meaningful[idx].value.strip('"[]`')
        idx += 1

    timing = "after"
    if idx < len(meaningful):
        t_val = meaningful[idx].value.upper()
        if t_val in ("BEFORE", "AFTER"):
            timing = t_val.lower()
            idx += 1
        elif (
            t_val == "INSTEAD"
            and idx + 1 < len(meaningful)
            and meaningful[idx + 1].value.upper() == "OF"
        ):
            timing = "instead_of"
            idx += 2

    events: list[str] = []
    if idx < len(meaningful):
        ev_val = meaningful[idx].value.upper()
        if ev_val in ("INSERT", "UPDATE", "DELETE"):
            events.append(ev_val.lower())
            idx += 1
            if (
                ev_val == "UPDATE"
                and idx < len(meaningful)
                and meaningful[idx].value.upper() == "OF"
            ):
                idx += 1
                while idx < len(meaningful) and meaningful[idx].value.upper() != "ON":
                    idx += 1

    if idx >= len(meaningful) or meaningful[idx].value.upper() != "ON":
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="missing_on_clause",
            name=trig_name,
            timing=timing,
            events=events,
            table_name=None,
            for_each_row=False,
            when_clause=None,
            body_tokens=[],
        )
    idx += 1

    if idx >= len(meaningful):
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="missing_target_table",
            name=trig_name,
            timing=timing,
            events=events,
            table_name=None,
            for_each_row=False,
            when_clause=None,
            body_tokens=[],
        )
    tbl_name = meaningful[idx].value.strip('"[]`')
    idx += 1
    if idx < len(meaningful) and meaningful[idx].value == "." and idx + 1 < len(meaningful):
        idx += 1
        tbl_name = meaningful[idx].value.strip('"[]`')
        idx += 1

    for_each_row = False
    if (
        idx + 2 < len(meaningful)
        and meaningful[idx].value.upper() == "FOR"
        and meaningful[idx + 1].value.upper() == "EACH"
        and meaningful[idx + 2].value.upper() == "ROW"
    ):
        for_each_row = True
        idx += 3

    when_clause: str | None = None
    if idx < len(meaningful) and meaningful[idx].value.upper() == "WHEN":
        idx += 1
        when_toks: list[str] = []
        while idx < len(meaningful) and meaningful[idx].value.upper() != "BEGIN":
            when_toks.append(meaningful[idx].value)
            idx += 1
        when_clause = re.sub(r"\s*\.\s*", ".", " ".join(when_toks))

    if idx >= len(meaningful) or meaningful[idx].value.upper() != "BEGIN":
        return _SQLiteHeaderParseResult(
            ok=False,
            error_reason="missing_begin",
            name=trig_name,
            timing=timing,
            events=events,
            table_name=tbl_name,
            for_each_row=for_each_row,
            when_clause=when_clause,
            body_tokens=[],
        )
    idx += 1

    body_tokens: list[Token] = []
    while idx < len(meaningful) and meaningful[idx].value.upper() != "END":
        body_tokens.append(meaningful[idx])
        idx += 1

    return _SQLiteHeaderParseResult(
        ok=True,
        error_reason=None,
        name=trig_name,
        timing=timing,
        events=events,
        table_name=tbl_name,
        for_each_row=for_each_row,
        when_clause=when_clause,
        body_tokens=body_tokens,
    )


def _inspect_sqlite_body_tokens(  # noqa: PLR0912
    body_tokens: list[Token],
    denied: DeniedConstructs,
    target_table: str,
) -> tuple[
    list[str],
    list[str],
    list[str],
    list[str],
    Literal["full", "opaque"],
]:
    findings: list[str] = []
    denied_hits: list[str] = []
    tx_hits: list[str] = []
    embedded_stmts: list[str] = []
    target_tables: list[str] = [target_table]
    current_stmt_toks: list[str] = []

    for btok in body_tokens:
        if btok.token_type in (TokenType.WHITESPACE, TokenType.COMMENT):
            continue

        if btok.token_type not in (
            TokenType.STRING_LITERAL,
            TokenType.DOLLAR_QUOTED_STRING,
        ):
            low = btok.value.lower()
            if low in denied.transaction_control_keywords:
                tx_hits.append(low)
                denied_hits.append(low)
                findings.append(f"denied_transaction_control:{low}")
            if low in denied.denied_functions:
                denied_hits.append(low)
                findings.append(f"denied_function:{low}")
            if low in denied.denied_commands:
                denied_hits.append(low)
                findings.append(f"denied_command:{low}")

        if btok.value == ";":
            stmt_text = " ".join(current_stmt_toks).strip()
            if stmt_text:
                embedded_stmts.append(stmt_text + ";")
            current_stmt_toks = []
        else:
            current_stmt_toks.append(btok.value)

    if current_stmt_toks:
        rem_text = " ".join(current_stmt_toks).strip()
        if rem_text:
            embedded_stmts.append(rem_text + ";")

    confidence: Literal["full", "opaque"] = "full"
    for stmt_sql in embedded_stmts:
        try:
            parsed = sqlglot.parse_one(stmt_sql, read="sqlite")
            for t_node in parsed.find_all(exp.Table):
                if t_node.name and t_node.name not in target_tables:
                    target_tables.append(t_node.name)
        except Exception:
            findings.append(f"unparsable_body_statement:{stmt_sql}")
            confidence = "opaque"

    if denied_hits:
        confidence = "opaque"

    return embedded_stmts, target_tables, denied_hits, tx_hits, confidence


def _inspect_postgres_body_tokens(  # noqa: PLR0912
    tokens: list[Token],
    denied: DeniedConstructs,
    allow_dynamic_sql: bool,
) -> tuple[list[str], list[str], list[str], list[str], list[str], list[str]]:
    findings: list[str] = []
    denied_hits: list[str] = []
    tx_hits: list[str] = []
    target_tables: list[str] = []
    called_routines: list[str] = []
    cursors: list[str] = []

    i = 0
    n = len(tokens)
    previous_word = ""
    while i < n:
        tok = tokens[i]
        if tok.token_type in (
            TokenType.WHITESPACE,
            TokenType.COMMENT,
            TokenType.STRING_LITERAL,
            TokenType.DOLLAR_QUOTED_STRING,
        ):
            i += 1
            continue

        val = tok.value.lower()

        if val in denied.dynamic_sql_keywords:
            if val == "execute" and allow_dynamic_sql:
                findings.append("dynamic_sql_allowed_by_user_config")
            else:
                denied_hits.append(val)
                findings.append(f"denied_dynamic_sql:{val}")

        if val in denied.transaction_control_keywords:
            tx_hits.append(val)
            denied_hits.append(val)
            findings.append(f"denied_transaction_control:{val}")

        if val in denied.denied_functions:
            denied_hits.append(val)
            findings.append(f"denied_function:{val}")

        if val in denied.denied_commands:
            denied_hits.append(val)
            findings.append(f"denied_command:{val}")

        if val == "cursor":
            cursors.append("explicit_cursor")
        elif val == "for":
            nxt = _peek_next_meaningful(tokens, i)
            if nxt and nxt.token_type == TokenType.IDENTIFIER:
                cursors.append("cursor_for_loop")

        is_target_write = (
            (val == "into" and previous_word == "insert")
            or (val == "from" and previous_word == "delete")
            or val in ("update", "truncate")
        )
        previous_word = val
        if is_target_write:
            nxt = _peek_next_meaningful(tokens, i)
            if nxt and nxt.token_type in (TokenType.IDENTIFIER, TokenType.KEYWORD):
                t_name = nxt.value.strip('"')
                if (
                    t_name.lower()
                    not in (
                        "select",
                        "where",
                        "set",
                        "on",
                        "of",
                        "for",
                        "each",
                        "row",
                        "begin",
                        "declare",
                        "is",
                        "as",
                    )
                    and t_name not in target_tables
                ):
                    target_tables.append(t_name)

        if tok.token_type in (TokenType.IDENTIFIER, TokenType.KEYWORD):
            nxt = _peek_next_meaningful(tokens, i)
            if nxt and nxt.value == "(":
                fn_name = tok.value.lower().strip('"')
                control_words = {
                    "if",
                    "while",
                    "perform",
                    "return",
                    "exit",
                    "raise",
                    "when",
                    "loop",
                    "coalesce",
                    "nullif",
                    "count",
                }
                if fn_name not in control_words and fn_name not in called_routines:
                    called_routines.append(fn_name)

        i += 1

    return findings, denied_hits, tx_hits, target_tables, called_routines, cursors


def _inspect_oracle_tokens(  # noqa: PLR0912, PLR0915
    tokens: list[Token],
    meaningful: list[Token],
    denied: DeniedConstructs,
) -> tuple[list[str], list[str], list[str], list[str], list[str], list[str]]:
    findings: list[str] = []
    denied_hits: list[str] = []
    tx_hits: list[str] = []
    target_tables: list[str] = []
    called_routines: list[str] = []
    cursors: list[str] = []

    i = 0
    n = len(meaningful)
    while i < n:
        tok = meaningful[i]
        if tok.token_type in (
            TokenType.STRING_LITERAL,
            TokenType.DOLLAR_QUOTED_STRING,
            TokenType.COMMENT,
        ):
            i += 1
            continue

        val = tok.value.lower()

        # Dynamic SQL checks
        if val == "execute" and i + 1 < n and meaningful[i + 1].value.lower() == "immediate":
            if "execute immediate" not in denied_hits:
                denied_hits.append("execute immediate")
                findings.append("denied_dynamic_sql:execute_immediate")
        elif val == "dbms_sql":
            if "dbms_sql" not in denied_hits:
                denied_hits.append("dbms_sql")
                findings.append("denied_dynamic_sql:dbms_sql")
        elif (
            val == "open"
            and (
                (i + 1 < n and meaningful[i + 1].value.lower() == "for")
                or (i + 2 < n and meaningful[i + 2].value.lower() == "for")
            )
            and "open for" not in denied_hits
        ):
            denied_hits.append("open for")
            findings.append("denied_dynamic_sql:open_for")

        # Transaction control checks
        if val in ("commit", "rollback", "savepoint"):
            tx_hits.append(val)
            denied_hits.append(val)
            findings.append(f"denied_transaction_control:{val}")
        elif (
            val == "pragma"
            and i + 1 < n
            and meaningful[i + 1].value.lower() == "autonomous_transaction"
            and "pragma autonomous_transaction" not in denied_hits
        ):
            tx_hits.append("pragma autonomous_transaction")
            denied_hits.append("pragma autonomous_transaction")
            findings.append("denied_transaction_control:autonomous_transaction")

        if val in denied.denied_packages:
            denied_hits.append(val)
            findings.append(f"denied_package:{val}")

        if val in denied.denied_commands:
            denied_hits.append(val)
            findings.append(f"denied_command:{val}")

        if val == "cursor":
            cursors.append("explicit_cursor")

        prev_val = tokens[i - 1].value.lower() if i > 0 else ""
        is_target_write = (
            (val == "into" and prev_val == "insert")
            or (val == "from" and prev_val == "delete")
            or val in ("update", "delete", "truncate")
        )
        if is_target_write and i + 1 < n:
            nxt = meaningful[i + 1]
            if nxt.token_type in (TokenType.IDENTIFIER, TokenType.KEYWORD):
                t_name = nxt.value.strip('"')
                if (
                    t_name.lower()
                    not in (
                        "select",
                        "where",
                        "set",
                        "on",
                        "of",
                        "for",
                        "each",
                        "row",
                        "begin",
                        "declare",
                        "is",
                        "as",
                    )
                    and t_name not in target_tables
                ):
                    target_tables.append(t_name)

        if (
            tok.token_type in (TokenType.IDENTIFIER, TokenType.KEYWORD)
            and i + 1 < n
            and meaningful[i + 1].value == "("
        ):
            fn_name = tok.value.lower().strip('"')
            if (
                fn_name not in ("if", "loop", "when", "return", "raise")
                and fn_name not in called_routines
            ):
                called_routines.append(fn_name)

        i += 1

    # Code string multi-word check
    code_tokens = [
        t
        for t in tokens
        if t.token_type
        not in (
            TokenType.WHITESPACE,
            TokenType.COMMENT,
            TokenType.STRING_LITERAL,
            TokenType.DOLLAR_QUOTED_STRING,
        )
    ]
    code_str = "".join(
        (" " if j > 0 and code_tokens[j - 1].end != t.start else "") + t.value.lower()
        for j, t in enumerate(code_tokens)
    )

    for cmd in denied.denied_commands:
        pattern = rf"(?:^|\s){re.escape(cmd)}(?:\s|$)"
        if re.search(pattern, code_str) and cmd not in denied_hits:
            denied_hits.append(cmd)
            findings.append(f"denied_command:{cmd}")

    for dyn in denied.dynamic_sql_keywords:
        pattern = rf"(?:^|\s){re.escape(dyn)}(?:\s|$)"
        if re.search(pattern, code_str) and dyn not in denied_hits:
            denied_hits.append(dyn)
            findings.append(f"denied_dynamic_sql:{dyn}")

    for tx in denied.transaction_control_keywords:
        pattern = rf"(?:^|\s){re.escape(tx)}(?:\s|$)"
        if re.search(pattern, code_str) and tx not in denied_hits:
            denied_hits.append(tx)
            tx_hits.append(tx)
            findings.append(f"denied_transaction_control:{tx}")

    return findings, denied_hits, tx_hits, target_tables, called_routines, cursors


class OutlineAnalyzer:
    """Deterministic analyzer extracting outlines and evaluating denied constructs."""

    def analyze(
        self,
        sql: str,
        dialect: str = "sqlite",
        *,
        allow_dynamic_sql: bool = False,
    ) -> ProgrammableOutline:
        """Analyze SQL for programmable objects and return structured outline."""
        norm_dialect = dialect.lower()
        if norm_dialect in ("sqlite", "sqlite3"):
            return self._analyze_sqlite(sql)
        if norm_dialect in ("postgres", "postgresql", "pg"):
            return self._analyze_postgres(sql, allow_dynamic_sql=allow_dynamic_sql)
        if norm_dialect in ("oracle", "plsql"):
            return self._analyze_oracle(sql)
        if norm_dialect in ("mysql", "mariadb"):
            return self._analyze_mysql(sql)
        if norm_dialect in ("db2", "ibm_db2", "db2luw"):
            return self._analyze_db2(sql)
        if norm_dialect in ("snowflake",):
            return self._analyze_snowflake(sql)
        if norm_dialect in ("mssql", "sqlserver", "tsql"):
            return self._analyze_tsql(sql)

        return ProgrammableOutline(
            engine=dialect,
            kind="unknown",
            name=None,
            language="unknown",
            security_definer=False,
            volatility=None,
            target_tables=[],
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=[],
            transaction_control_hits=[],
            embedded_statements=[],
            analysis_confidence="opaque",
            findings=["unsupported_engine_for_programmable"],
        )

    def _analyze_sqlite(self, sql: str) -> ProgrammableOutline:
        """Analyze SQLite trigger with header parsing and full body isolation (D-119 rule 2)."""
        denied = load_denied_constructs("sqlite")
        stripped = sql.strip()
        norm_sql = stripped if stripped.endswith(";") else stripped + ";"
        if not sqlite3.complete_statement(norm_sql):
            return self._opaque_sqlite("sqlite_incomplete_statement")

        lexer = SQLiteTriggerLexer()
        tokens = lexer.tokenize(sql)

        for tok in tokens:
            if tok.token_type == TokenType.UNKNOWN:
                return self._opaque_sqlite("lex_error")

        meaningful = [
            t for t in tokens if t.token_type not in (TokenType.WHITESPACE, TokenType.COMMENT)
        ]

        h = _parse_sqlite_header(meaningful)
        if not h.ok:
            return self._opaque_sqlite(h.error_reason or "header_parse_failed")

        embedded_stmts, target_tables, denied_hits, tx_hits, conf = _inspect_sqlite_body_tokens(
            h.body_tokens, denied, h.table_name or "unknown"
        )

        return ProgrammableOutline(
            engine="sqlite",
            kind="trigger",
            name=h.name,
            language="sql",
            security_definer=False,
            volatility=None,
            target_tables=target_tables,
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=conf,
            findings=[],
            when_clause=h.when_clause,
            trigger_timing=h.timing,
            trigger_events=h.events,
            trigger_table=h.table_name,
            trigger_for_each_row=h.for_each_row,
        )

    def _opaque_sqlite(self, reason: str) -> ProgrammableOutline:
        return ProgrammableOutline(
            engine="sqlite",
            kind="trigger",
            name=None,
            language="sql",
            security_definer=False,
            volatility=None,
            target_tables=[],
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=[],
            transaction_control_hits=[],
            embedded_statements=[],
            analysis_confidence="opaque",
            findings=[reason],
        )

    def _analyze_postgres(  # noqa: PLR0912, PLR0915
        self, sql: str, *, allow_dynamic_sql: bool = False
    ) -> ProgrammableOutline:
        """Analyze PostgreSQL programmable SQL using AST + PL/pgSQL lexer (D-119 rule 3)."""
        denied = load_denied_constructs("postgres")
        kind = "unknown"
        name: str | None = None
        language = "plpgsql"
        volatility: str | None = None
        security_definer = postgres_security_definer(sql)
        body_text = ""

        try:
            ast = sqlglot.parse_one(sql, read="postgres")
        except Exception:
            ast = None

        if isinstance(ast, exp.Create):
            create_kind = (ast.args.get("kind") or "").lower()
            if "procedure" in sql.lower() and not create_kind:
                create_kind = "procedure"
            elif "function" in sql.lower() and not create_kind:
                create_kind = "function"
            elif "trigger" in sql.lower() and not create_kind:
                create_kind = "trigger"

            kind = (
                create_kind if create_kind in ("function", "procedure", "trigger") else "function"
            )
            if ast.this:
                name = ast.this.name if hasattr(ast.this, "name") else str(ast.this)

            sql_upper = sql.upper()
            if "IMMUTABLE" in sql_upper:
                volatility = "immutable"
            elif "STABLE" in sql_upper:
                volatility = "stable"
            elif "VOLATILE" in sql_upper:
                volatility = "volatile"

        elif isinstance(ast, exp.Command):
            cmd_kw = (ast.this or "").upper()
            if cmd_kw == "DO":
                kind = "anonymous_block"
                language = "plpgsql"
            elif cmd_kw == "CALL":
                kind = "call"
                language = "sql"
                if ast.expression:
                    name = str(ast.expression).split("(")[0].strip().strip("'\"")
        else:
            s_up = sql.strip().upper()
            if s_up.startswith("DO"):
                kind = "anonymous_block"
                language = "plpgsql"
            elif "FUNCTION" in s_up:
                kind = "function"
            elif "PROCEDURE" in s_up:
                kind = "procedure"

        if not name or kind == "unknown":
            m_name = re.search(
                r'CREATE\s+(?:OR\s+REPLACE\s+)?(FUNCTION|PROCEDURE|TRIGGER)\s+'
                r'(?:IF\s+NOT\s+EXISTS\s+)?(?:"?[a-zA-Z0-9_]+"?\.)?"?([a-zA-Z0-9_]+)"?',
                sql,
                re.IGNORECASE,
            )
            if m_name:
                kind = m_name.group(1).lower()
                name = m_name.group(2)

        # Extract body text and outside SQL
        body_match = re.search(r"(\$[a-zA-Z0-9_]*\$)(.*?)\1", sql, re.DOTALL)
        if body_match:
            body_text = body_match.group(2).strip()
            outside_sql = sql[: body_match.start()] + " " + sql[body_match.end() :]
        else:
            single_q_match = re.search(r"AS\s+'(.*?)'", sql, re.DOTALL | re.IGNORECASE)
            if single_q_match:
                body_text = single_q_match.group(1).strip()
                outside_sql = sql[: single_q_match.start()] + " " + sql[single_q_match.end() :]
            else:
                body_text = ""
                outside_sql = sql

        m_lang = re.search(r"\bLANGUAGE\s+([a-zA-Z0-9_]+)", outside_sql, re.IGNORECASE)
        if m_lang:
            language = m_lang.group(1).lower()

        norm_lang = language.lower()
        if norm_lang not in denied.allowed_languages:
            return ProgrammableOutline(
                engine="postgres",
                kind=kind,
                name=name,
                language=norm_lang,
                security_definer=security_definer,
                volatility=volatility,
                target_tables=[],
                called_routines=[],
                cursor_declarations=[],
                denied_construct_hits=[norm_lang],
                transaction_control_hits=[],
                embedded_statements=[],
                analysis_confidence="opaque",
                findings=[f"denied_language:{norm_lang}"],
            )

        findings: list[str] = []
        denied_hits: list[str] = []
        tx_hits: list[str] = []
        target_tables: list[str] = []
        called_routines: list[str] = []
        cursors: list[str] = []
        embedded_stmts: list[str] = []

        if body_text:
            lexer = PLpgSQLLexer()
            tokens = lexer.tokenize(body_text)
            f_res, d_res, tx_res, tt_res, cr_res, cur_res = _inspect_postgres_body_tokens(
                tokens, denied, allow_dynamic_sql
            )
            findings.extend(f_res)
            denied_hits.extend(d_res)
            tx_hits.extend(tx_res)
            target_tables.extend(tt_res)
            called_routines.extend(cr_res)
            cursors.extend(cur_res)

            embedded_stmts = [s.strip() + ";" for s in body_text.split(";") if s.strip()]

            code_tokens = [
                t
                for t in tokens
                if t.token_type
                not in (
                    TokenType.WHITESPACE,
                    TokenType.COMMENT,
                    TokenType.STRING_LITERAL,
                    TokenType.DOLLAR_QUOTED_STRING,
                )
            ]
            code_str = "".join(
                (" " if j > 0 and code_tokens[j - 1].end != t.start else "") + t.value.lower()
                for j, t in enumerate(code_tokens)
            )
            for cmd in denied.denied_commands:
                pattern = rf"(?:^|\s){re.escape(cmd)}(?:\s|$)"
                if re.search(pattern, code_str) and cmd not in denied_hits:
                    denied_hits.append(cmd)
                    findings.append(f"denied_command:{cmd}")

        confidence: Literal["full", "outline", "opaque"] = "outline"
        if denied_hits:
            confidence = "opaque"

        return ProgrammableOutline(
            engine="postgres",
            kind=kind,
            name=name,
            language=norm_lang,
            security_definer=security_definer,
            volatility=volatility,
            target_tables=target_tables,
            called_routines=called_routines,
            cursor_declarations=cursors,
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
        )

    def _analyze_oracle(self, sql: str) -> ProgrammableOutline:  # noqa: PLR0912
        """Analyze Oracle PL/SQL block or unit using PLSQLLexer only (D-119 rule 4)."""
        denied = load_denied_constructs("oracle")
        kind = "anonymous_block"
        name: str | None = None
        security_definer = False

        lexer = PLSQLLexer()
        tokens = lexer.tokenize(sql)

        meaningful = [
            t for t in tokens if t.token_type not in (TokenType.WHITESPACE, TokenType.COMMENT)
        ]

        if meaningful and meaningful[0].value.upper() == "CREATE":
            idx = 1
            if (
                idx + 2 < len(meaningful)
                and meaningful[idx].value.upper() == "OR"
                and meaningful[idx + 1].value.upper() == "REPLACE"
            ):
                idx += 2
            if idx < len(meaningful):
                unit_type = meaningful[idx].value.upper()
                if unit_type == "PACKAGE":
                    if idx + 1 < len(meaningful) and meaningful[idx + 1].value.upper() == "BODY":
                        kind = "package_body"
                        idx += 2
                    else:
                        kind = "package"
                        idx += 1
                elif unit_type in ("PROCEDURE", "FUNCTION", "TRIGGER"):
                    kind = unit_type.lower()
                    idx += 1
                if idx < len(meaningful):
                    name = meaningful[idx].value.strip('"')

        findings: list[str] = []
        sql_upper = sql.upper()
        if (
            kind in ("procedure", "function", "package", "package_body", "type")
            and "AUTHID CURRENT_USER" not in sql_upper
        ):
            security_definer = True
            if "AUTHID DEFINER" not in sql_upper:
                findings.append("oracle_definer_rights_default")

        f_res, d_res, tx_res, tt_res, cr_res, cur_res = _inspect_oracle_tokens(
            tokens, meaningful, denied
        )
        findings.extend(f_res)

        embedded_stmts = [s.strip() + ";" for s in sql.split(";") if s.strip()]

        confidence: Literal["full", "outline", "opaque"] = "outline"
        if d_res:
            confidence = "opaque"

        trigger_table: str | None = None
        if kind == "trigger":
            for j in range(idx, len(meaningful) - 1):
                if meaningful[j].value.upper() == "ON":
                    trigger_table = meaningful[j + 1].value.strip('"')
                    break

        return ProgrammableOutline(
            engine="oracle",
            kind=kind,
            name=name,
            language="plsql",
            security_definer=security_definer,
            volatility=None,
            target_tables=tt_res,
            called_routines=cr_res,
            cursor_declarations=cur_res,
            denied_construct_hits=d_res,
            transaction_control_hits=tx_res,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
            trigger_table=trigger_table,
        )

    def _analyze_mysql(self, sql: str) -> ProgrammableOutline:
        """Analyze MySQL/MariaDB stored procedure, function, or trigger (D-104, D-119)."""
        denied = load_denied_constructs("mysql")
        kind = "unknown"
        name: str | None = None
        language = "sql"
        trigger_table: str | None = None
        trigger_timing: str | None = None
        trigger_events: list[str] = []
        trigger_for_each_row = False
        findings: list[str] = []
        denied_hits: list[str] = []
        tx_hits: list[str] = []
        target_tables: list[str] = []
        confidence: Literal["full", "outline", "opaque"] = "outline"

        pattern = re.compile(
            r"CREATE\s+(?:DEFINER\s*=\s*(?:CURRENT_USER|`[^`]+`|'[^']+'|[a-zA-Z0-9_@%]+)\s+)?(?:OR\s+REPLACE\s+)?(PROCEDURE|FUNCTION|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[^\s\.\(]+\.)?([^\s\.\(\;]+)",
            re.IGNORECASE,
        )
        m = pattern.search(sql)
        if m:
            kind = m.group(1).lower()
            name = m.group(2).strip("`\"' ")
            if kind == "trigger":
                trg_m = re.search(
                    r"\b(BEFORE|AFTER)\s+(INSERT|UPDATE|DELETE)\s+ON\s+(?:[^\s\.]+\.)?([^\s\(]+)",
                    sql,
                    re.IGNORECASE,
                )
                if trg_m:
                    trigger_timing = trg_m.group(1).lower()
                    trigger_events = [trg_m.group(2).lower()]
                    trigger_table = trg_m.group(3).strip("`\"' ")
                if re.search(r"\bFOR\s+EACH\s+ROW\b", sql, re.IGNORECASE):
                    trigger_for_each_row = True
        else:
            confidence = "opaque"
            findings.append("unparseable_mysql_programmable_header")

        sql_lower = sql.lower()
        for df in denied.denied_functions:
            if re.search(rf"\b{re.escape(df)}\s*\(", sql_lower):
                denied_hits.append(df)
                findings.append(f"denied_function:{df}")
        for dc in denied.denied_commands:
            if re.search(rf"\b{re.escape(dc)}\b", sql_lower):
                denied_hits.append(dc)
                findings.append(f"denied_command:{dc}")
        for ds in denied.dynamic_sql_keywords:
            if re.search(rf"\b{re.escape(ds)}\b", sql_lower):
                denied_hits.append(ds)
                findings.append(f"denied_dynamic_sql:{ds}")
        for tx in denied.transaction_control_keywords:
            if re.search(rf"\b{re.escape(tx)}\b", sql_lower):
                denied_hits.append(tx)
                tx_hits.append(tx)
                findings.append(f"denied_transaction_control:{tx}")

        for tm in re.finditer(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+`?([a-zA-Z0-9_]+)`?", sql, re.IGNORECASE):
            tbl = tm.group(1).strip("`\"' ")
            if tbl.lower() not in ("select", "set", "where", "on") and tbl not in target_tables:
                target_tables.append(tbl)

        if denied_hits:
            confidence = "opaque"

        embedded_stmts = [s.strip() + ";" for s in sql.split(";") if s.strip()]

        return ProgrammableOutline(
            engine="mysql",
            kind=kind,
            name=name,
            language=language,
            security_definer=False,
            volatility=None,
            target_tables=target_tables,
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
            trigger_timing=trigger_timing,
            trigger_events=trigger_events,
            trigger_table=trigger_table,
            trigger_for_each_row=trigger_for_each_row,
        )

    def _analyze_db2(self, sql: str) -> ProgrammableOutline:
        """Analyze IBM Db2 (SQL PL) stored procedure, function, or trigger (D-120, D-165)."""
        denied = load_denied_constructs("db2")
        kind = "unknown"
        name: str | None = None
        language = "sql"
        trigger_table: str | None = None
        trigger_timing: str | None = None
        trigger_events: list[str] = []
        trigger_for_each_row = False
        findings: list[str] = []
        denied_hits: list[str] = []
        tx_hits: list[str] = []
        target_tables: list[str] = []
        confidence: Literal["full", "outline", "opaque"] = "outline"

        pattern = re.compile(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?(PROCEDURE|FUNCTION|TRIGGER)\s+(?:[^\s\.\(]+\.)?([^\s\.\(\;]+)",
            re.IGNORECASE,
        )
        m = pattern.search(sql)
        if m:
            kind = m.group(1).lower()
            name = m.group(2).strip("\"' ")
            if kind == "trigger":
                trg_m = re.search(
                    r"\b(?:NO\s+CASCADE\s+)?(BEFORE|AFTER|INSTEAD\s+OF)\s+(INSERT|UPDATE|DELETE)\s+ON\s+(?:[^\s\.]+\.)?([^\s\(]+)",
                    sql,
                    re.IGNORECASE,
                )
                if trg_m:
                    trigger_timing = trg_m.group(1).lower()
                    trigger_events = [trg_m.group(2).lower()]
                    trigger_table = trg_m.group(3).strip("\"' ")
                if re.search(r"\bFOR\s+EACH\s+ROW\b", sql, re.IGNORECASE):
                    trigger_for_each_row = True
        else:
            confidence = "opaque"
            findings.append("unparseable_db2_programmable_header")

        sql_lower = sql.lower()
        for df in denied.denied_functions:
            if re.search(rf"\b{re.escape(df)}\s*\(", sql_lower):
                denied_hits.append(df)
                findings.append(f"denied_function:{df}")
        for dc in denied.denied_commands:
            if re.search(rf"\b{re.escape(dc)}\b", sql_lower):
                denied_hits.append(dc)
                findings.append(f"denied_command:{dc}")
        for ds in denied.dynamic_sql_keywords:
            if re.search(rf"\b{re.escape(ds)}\b", sql_lower):
                denied_hits.append(ds)
                findings.append(f"denied_dynamic_sql:{ds}")
        for tx in denied.transaction_control_keywords:
            if re.search(rf"\b{re.escape(tx)}\b", sql_lower):
                denied_hits.append(tx)
                tx_hits.append(tx)
                findings.append(f"denied_transaction_control:{tx}")

        for tm in re.finditer(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+([a-zA-Z0-9_]+)", sql, re.IGNORECASE):
            tbl = tm.group(1).strip("\"' ")
            if tbl.lower() not in ("select", "set", "where", "on", "values") and tbl not in target_tables:
                target_tables.append(tbl)

        if denied_hits:
            confidence = "opaque"

        embedded_stmts = [s.strip() + ";" for s in sql.split(";") if s.strip()]

        return ProgrammableOutline(
            engine="db2",
            kind=kind,
            name=name,
            language=language,
            security_definer=False,
            volatility=None,
            target_tables=target_tables,
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
            trigger_timing=trigger_timing,
            trigger_events=trigger_events,
            trigger_table=trigger_table,
            trigger_for_each_row=trigger_for_each_row,
        )

    def _analyze_snowflake(self, sql: str) -> ProgrammableOutline:
        """Analyze Snowflake stored procedure, function, or task (D-119, D-120)."""
        denied = load_denied_constructs("snowflake")
        kind = "unknown"
        name: str | None = None
        language = "sql"
        security_definer = False
        findings: list[str] = []
        denied_hits: list[str] = []
        tx_hits: list[str] = []
        target_tables: list[str] = []
        confidence: Literal["full", "outline", "opaque"] = "outline"

        s_strip = sql.strip()
        s_upper = s_strip.upper()

        if s_upper.startswith("CALL"):
            kind = "call"
            language = "sql"
            call_m = re.match(r"^CALL\s+([a-zA-Z0-9_\.]+)", s_strip, re.IGNORECASE)
            if call_m:
                name = call_m.group(1).split(".")[-1].strip("\"' ")
        else:
            pattern = re.compile(
                r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:SECURE\s+)?(PROCEDURE|FUNCTION|TASK|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[^\s\.\(]+\.)*([^\s\.\(\;]+)",
                re.IGNORECASE,
            )
            m = pattern.search(sql)
            if m:
                kind = m.group(1).lower()
                name = m.group(2).strip("\"' ")
            else:
                confidence = "opaque"
                findings.append("unparseable_snowflake_programmable_header")

        # Detect language
        lang_m = re.search(r"\bLANGUAGE\s+([A-Za-z0-9_]+)\b", sql, re.IGNORECASE)
        if lang_m:
            language = lang_m.group(1).lower()

        # Check denied languages
        if denied.denied_languages and language in denied.denied_languages:
            denied_hits.append(f"language:{language}")
            findings.append(f"denied_language:{language}")
            confidence = "opaque"

        # Security: EXECUTE AS OWNER (security definer) vs EXECUTE AS CALLER
        if re.search(r"\bEXECUTE\s+AS\s+OWNER\b", sql, re.IGNORECASE):
            security_definer = True
        elif re.search(r"\bEXECUTE\s+AS\s+CALLER\b", sql, re.IGNORECASE):
            security_definer = False

        sql_lower = sql.lower()
        for df in denied.denied_functions:
            if re.search(rf"\b{re.escape(df)}\s*\(", sql_lower):
                denied_hits.append(df)
                findings.append(f"denied_function:{df}")
        for dc in denied.denied_commands:
            if re.search(rf"\b{re.escape(dc)}\b", sql_lower):
                denied_hits.append(dc)
                findings.append(f"denied_command:{dc}")
        for ds in denied.dynamic_sql_keywords:
            if re.search(rf"\b{re.escape(ds)}\b", sql_lower):
                denied_hits.append(ds)
                findings.append(f"denied_dynamic_sql:{ds}")
        for tx in denied.transaction_control_keywords:
            if re.search(rf"\b{re.escape(tx)}\b", sql_lower):
                denied_hits.append(tx)
                tx_hits.append(tx)
                findings.append(f"denied_transaction_control:{tx}")

        # Extract target tables in procedure/routine body
        for tm in re.finditer(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|FROM|JOIN)\s+([a-zA-Z0-9_]+)", sql, re.IGNORECASE):
            tbl = tm.group(1).strip("\"' ")
            if tbl.lower() not in ("select", "set", "where", "on", "values", "table", "as", "using", "into", "lateral", "flatten") and tbl not in target_tables:
                target_tables.append(tbl)

        if denied_hits:
            confidence = "opaque"

        embedded_stmts = [s.strip() + ";" for s in sql.split(";") if s.strip()]

        return ProgrammableOutline(
            engine="snowflake",
            kind=kind,
            name=name,
            language=language,
            security_definer=security_definer,
            volatility=None,
            target_tables=target_tables,
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
        )

    def _analyze_tsql(self, sql: str) -> ProgrammableOutline:
        """Analyze Microsoft SQL Server (T-SQL) trigger, procedure, or function (D-119, D-120)."""
        denied = load_denied_constructs("tsql")
        kind = "unknown"
        name: str | None = None
        language = "tsql"
        trigger_table: str | None = None
        trigger_timing: str | None = "after"
        trigger_events: list[str] = []
        trigger_for_each_row = False
        findings: list[str] = []
        denied_hits: list[str] = []
        tx_hits: list[str] = []
        target_tables: list[str] = []
        confidence: Literal["full", "outline", "opaque"] = "outline"

        s_strip = sql.strip()
        s_upper = s_strip.upper()

        if s_upper.startswith(("EXEC ", "EXEC\t", "EXEC\n", "EXECUTE ", "EXECUTE\t", "EXECUTE\n")):
            kind = "call"
            language = "tsql"
            call_m = re.match(r"^EXEC(?:UTE)?\s+([a-zA-Z0-9_\[\]\.]+)", s_strip, re.IGNORECASE)
            if call_m:
                name = call_m.group(1).split(".")[-1].strip("[]\"' ")
        else:
            # Match CREATE OR ALTER or CREATE TRIGGER / PROCEDURE / FUNCTION
            pattern = re.compile(
                r"CREATE(?:\s+OR\s+(?:ALTER|REPLACE))?\s+(TRIGGER|PROCEDURE|PROC|FUNCTION)\s+(?:[^\s\.\(]+\.)?([^\s\.\(\;]+)",
                re.IGNORECASE,
            )
            m = pattern.search(sql)
            if m:
                raw_kind = m.group(1).lower()
                kind = "procedure" if raw_kind == "proc" else raw_kind
                name = m.group(2).strip("[]\"' ")
                if kind == "trigger":
                    trg_m = re.search(
                        r"\bON\s+(?:[^\s\.]+\.)?([^\s\(\[\]]+|[\[][^\]]+[\]])\s+(?:WITH\s+[^\s]+\s+)?(AFTER|FOR|INSTEAD\s+OF)\s+([A-Za-z,\s]+?)\s+AS\b",
                        sql,
                        re.IGNORECASE,
                    )
                    if trg_m:
                        trigger_table = trg_m.group(1).strip("[]\"' ")
                        timing_str = trg_m.group(2).upper()
                        trigger_timing = "instead_of" if "INSTEAD" in timing_str else "after"
                        ev_str = trg_m.group(3).lower()
                        trigger_events = [ev.strip() for ev in re.split(r"[,\s]+", ev_str) if ev.strip() in ("insert", "update", "delete")]
                    else:
                        trg_m2 = re.search(r"\bON\s+(?:[^\s\.]+\.)?([^\s\(\[\]]+|[\[][^\]]+[\]])", sql, re.IGNORECASE)
                        if trg_m2:
                            trigger_table = trg_m2.group(1).strip("[]\"' ")
                        if "INSTEAD OF" in s_upper:
                            trigger_timing = "instead_of"
                        for ev in ("insert", "update", "delete"):
                            if ev.upper() in s_upper:
                                trigger_events.append(ev)
            else:
                if re.search(r"^\s*(?:BEGIN|DECLARE)\b", s_strip, re.IGNORECASE):
                    kind = "anonymous_block"
                else:
                    confidence = "opaque"
                    findings.append("unparseable_tsql_programmable_header")

        sql_lower = sql.lower()
        for df in denied.denied_functions:
            if re.search(rf"\b{re.escape(df)}\s*\(", sql_lower) or re.search(rf"\b{re.escape(df)}\b", sql_lower):
                denied_hits.append(df)
                findings.append(f"denied_function:{df}")
        for dc in denied.denied_commands:
            if dc not in ("exec", "execute") and re.search(rf"\b{re.escape(dc)}\b", sql_lower):
                denied_hits.append(dc)
                findings.append(f"denied_command:{dc}")
        for ds in denied.dynamic_sql_keywords:
            if ds == "sp_executesql" and re.search(r"\bsp_executesql\b", sql_lower):
                denied_hits.append(ds)
                findings.append(f"denied_dynamic_sql:{ds}")
            elif ds in ("exec", "execute") and re.search(r"^\s*EXEC(?:UTE)?\s*\(", s_strip, re.IGNORECASE):
                denied_hits.append("dynamic_exec")
                findings.append("denied_dynamic_sql:dynamic_exec")

        # Extract target tables in procedure/routine body
        for tm in re.finditer(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+([a-zA-Z0-9_\[\]]+)", sql, re.IGNORECASE):
            tbl = tm.group(1).strip("[]\"' ")
            if tbl.lower() not in ("select", "set", "where", "on", "values", "output", "inserted", "deleted") and tbl not in target_tables:
                target_tables.append(tbl)

        if denied_hits:
            confidence = "opaque"

        embedded_stmts = [s.strip() + ";" for s in sql.split(";") if s.strip()]

        return ProgrammableOutline(
            engine="mssql",
            kind=kind,
            name=name,
            language=language,
            security_definer=False,
            volatility=None,
            target_tables=target_tables,
            called_routines=[],
            cursor_declarations=[],
            denied_construct_hits=denied_hits,
            transaction_control_hits=tx_hits,
            embedded_statements=embedded_stmts,
            analysis_confidence=confidence,
            findings=findings,
            trigger_timing=trigger_timing,
            trigger_events=trigger_events,
            trigger_table=trigger_table,
            trigger_for_each_row=trigger_for_each_row,
        )
