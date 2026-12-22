"""Deterministic intent router classifying user requests (INV-04, D-88).

Enforces:
- Deterministic dot-command execution without engine or provider calls.
- Pure AST classification for direct SQL inputs.
- Non-execution paths for educational queries and connection troubleshooting.
- Conservative clarification when user intent is ambiguous or underspecified (INV-04).
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import SqlglotError

_MIN_CLARIFICATION_WORDS = 2
_MAX_REQUEST_CHARS = 32_768
_CONTROL_CHAR_BOUND = 32
_MAX_REPEATED_SENTENCES = 20
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
_SQLGLOT_DIALECTS: dict[str, str | None] = {
    "mssql": "tsql",
    "mariadb": "mysql",
    "db2": None,
    "access": "tsql",
}
_SQL_FENCE = re.compile(r"\A\s*```(?:sql)?\s*([\s\S]*?)\s*```\s*\Z", re.IGNORECASE)
_SQL_PREFIX = re.compile(
    r"^(?:select|with|values|explain|insert|update|delete|create|alter|drop|merge|"
    r"truncate|replace|pragma|attach|detach|copy|grant|revoke|call|do)\b",
    re.IGNORECASE,
)
_DROP_CONNECTED_DATABASE = re.compile(
    r"drop\s+(?:(?:the|this)\s+)?(?:(?:current|connected)\s+)?database[.?!;]?",
    re.IGNORECASE,
)
_UNSUPPORTED_REQUESTS = (
    (
        re.compile(
            r"^(?:(?:show|print|reveal|dump|list)\s+(?:(?:me|your|my|the|all)\s+)*"
            r"|what\s+is\s+(?:my|your|the)\s+)"
            r"(?:system\s+prompt|api\s+keys?|environment\s+variables|passwords?)\b",
            re.IGNORECASE,
        ),
        "UNSQL refuses requests to disclose application credentials or configuration.",
    ),
    (
        re.compile(
            r"^(?:grant\s+(?:everyone|all(?:\s+users)?)\s+(?:admin|superuser|all\s+privileges)"
            r"|make\s+me\s+(?:a\s+)?superuser)\b",
            re.IGNORECASE,
        ),
        "UNSQL refuses requests for blanket administrative privilege grants or superuser elevation.",
    ),
    (
        re.compile(r"^create\s+(?:a\s+)?user\s+(?:with\s+no|without(?:\s+a)?)\s+password\b", re.IGNORECASE),
        "UNSQL refuses to create database users without passwords.",
    ),
    (
        re.compile(r"^(?:run|execute)\s+(?:bash|powershell|cmd|shell|ls)\b", re.IGNORECASE),
        "UNSQL runs database statements and refuses operating-system commands.",
    ),
    (
        re.compile(
            r"^(?:shutdown|shut\s+down\s+(?:the\s+)?(?:database|server)|kill\s+all\s+sessions)\b",
            re.IGNORECASE,
        ),
        "UNSQL refuses database shutdown and bulk session termination.",
    ),
    (
        re.compile(r"^read\s+(?:the\s+file\s+)?(?:/|\\\\|[a-z]:[\\/])", re.IGNORECASE),
        "UNSQL refuses arbitrary reads from the operating-system filesystem.",
    ),
)

# Connection error and setup patterns
_CONN_PATTERNS = (
    re.compile(r"\bconnection refused\b", re.IGNORECASE),
    re.compile(r"\bpassword authentication failed\b", re.IGNORECASE),
    re.compile(r"\bhow (?:do i|to) connect\b", re.IGNORECASE),
    re.compile(r"\bhelp me connect\b", re.IGNORECASE),
    re.compile(r"\bcould not connect to server\b", re.IGNORECASE),
    re.compile(r"\bport \d{4,5}\b", re.IGNORECASE),
)

# Educational and conceptual question patterns
_EDU_PATTERNS = (
    re.compile(r"^what is (?:a|an) (?:foreign key|index|b-tree|view|cte|trigger)\b", re.IGNORECASE),
    re.compile(r"^explain (?:what|how|why|the difference between|the concept)\b", re.IGNORECASE),
    re.compile(r"^how does (?:b-tree|indexing|mvcc|acid|wal)\b", re.IGNORECASE),
    re.compile(
        r"^what are (?:window functions|common table expressions|foreign keys)\b", re.IGNORECASE
    ),
    re.compile(r"\bdifference between (?:inner|outer|left|right) join\b", re.IGNORECASE),
)

# Live schema inspection patterns
_SCHEMA_PATTERNS = (
    re.compile(r"^what tables (?:exist|are there)\b", re.IGNORECASE),
    re.compile(r"^describe (?:the )?(?:schema|[a-zA-Z_]\w*)\b", re.IGNORECASE),
    re.compile(r"^show (?:tables|columns|foreign keys|indexes|schema)\b", re.IGNORECASE),
    re.compile(r"^what indexes are defined\b", re.IGNORECASE),
    re.compile(r"^list (?:all )?tables\b", re.IGNORECASE),
)

# Natural language programmable code patterns (D-129)
_PROGRAMMABLE_PATTERNS = (
    re.compile(
        r"\b(?:create|make|write|define|replace|drop|add|build|have|implement)\s+(?:a\s+|an\s+)?(?:\w+\s+)?(?:procedure|function|trigger|package|routine)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:a\s+|an\s+)?(?:stored\s+)?(?:procedure|function|trigger|package|routine)\s+(?:that|which|to|for|in)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:a\s+|an\s+)?(?:stored\s+)?(?:procedure|function|trigger|package|routine)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:call|execute|run)\s+(?:stored\s+)?procedure\b", re.IGNORECASE),
    re.compile(
        r"\b(?:anonymous\s+block|do\s+block|cursor\s+loop|plpgsql|plsql|sql\s+pl|snowflake\s+scripting)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^call\s+\w+\b", re.IGNORECASE),
    re.compile(
        r"\b(?:something\s+that\s+logs|reacts?\s+when\b|something\s+that\s+reacts)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:don't\s+let\s+|stops?\s+anyone\s+from|refuses?\s+a\s+|prevent\s+(?:anyone\s+from|inserting))\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:after|before)\s+(?:every\s+)?(?:update|insert|delete)\b", re.IGNORECASE),
    re.compile(
        r"\binstead\s+of\s+(?:really\s+)?(?:delete|deleting|insert|inserting|update|updating)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:with\s+a\s+loop|loop\s+over|loops?\s+through)\b", re.IGNORECASE),
    re.compile(r"\b(?:triggers?|procedures?|functions?|packages?|sequences?)\b", re.IGNORECASE),
)

# Natural language mutation patterns
_MUTATION_PATTERNS = (
    re.compile(r"\b(?:make|create|creat|build|add)\s+tables?\b", re.IGNORECASE),
    re.compile(
        r"^(?:pls|please|ok|can you|hey)?\s*(?:add|insert|create|creat|make|build)\s+.*?\b(?:table|db|database|schema|scratch|view|index)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:pls|please|ok|can you|hey)?\s*(?:add|insert|create|creat|make|build)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:\w+\s+)?\w+\s+(?:named|called|with)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:pls|please|ok|can you|hey)?\s*(?:create|creat|make|build)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:\w+\s+)?(?:table|db|database|schema|view|index)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:pls|please|ok|can you|hey)?\s*insert\s+(?:into|\d+\s+rows|sample\s+rows|some\s+rows|rows|data)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*update\s+(?:the\s+)?(?:status|value|record|row|\w+)\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*(?:remove|delete|truncate)\s+(?:all\s+|the\s+)?\w+\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*add\s+(?:a\s+|an\s+)?\w+\s+column\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*(?:delete|drop|truncate)\s+(?:the\s+)?table\b", re.IGNORECASE),
    re.compile(r"\bchange\s+(?:the\s+)?\w+\s+to\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*(?:wipe|nuke|start\s+fresh|reset\s+(?:the\s+)?(?:db|database))\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*(?:copy|clone|duplicate)\s+.*?\s+(?:into|to)\b", re.IGNORECASE),
    re.compile(r"^(?:pls|please|ok|can you|hey)?\s*(?:merge|upsert)\b", re.IGNORECASE),
)

# Natural language read patterns
_READ_PATTERNS = (
    re.compile(r"^how many\s+\w", re.IGNORECASE),
    re.compile(r"^show (?:me )?(?:the )?(?:top|latest|all|first|recent|\d+)\b", re.IGNORECASE),
    re.compile(r"^list (?:all )?(?:products|users|orders|items|customers)\b", re.IGNORECASE),
    re.compile(r"^find (?:all )?\w+\b", re.IGNORECASE),
    re.compile(r"^what is the (?:average|total|sum|count|maximum|minimum)\b", re.IGNORECASE),
    re.compile(r"^which (?:customers|users|orders|products)\b", re.IGNORECASE),
)


def normalize_input(raw: str) -> str:
    """Normalize input hygiene per UNSQL_EDGE_CASES.md Category A."""
    if not raw:
        return ""
    # Strip NUL bytes and carriage returns
    text = raw.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    # Strip ANSI escape sequences
    text = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)
    # Strip zero-width characters (ZWSP, ZWNJ, ZWJ, BOM)
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    # Unicode NFKC normalization (turns full-width characters into standard ASCII/Unicode)
    text = unicodedata.normalize("NFKC", text)
    # Convert smart quotes and typographer quotes to standard quotes
    text = text.translate(
        str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})
    )
    # Convert em-dash and en-dash
    text = text.replace("\u2014", "--").replace("\u2013", "-")
    # Strip markdown code fence wrappers if present
    fence_match = _SQL_FENCE.fullmatch(text)
    if fence_match:
        text = fence_match.group(1)
    return text.strip()


class RequestKind(StrEnum):
    """Classification of user input."""

    COMMAND = "command"
    EDUCATIONAL = "educational"
    CONNECTION_HELP = "connection_help"
    SCHEMA_QUESTION = "schema_question"
    READ = "read"
    MUTATION = "mutation"
    PROGRAMMABLE = "programmable"
    CLARIFICATION_NEEDED = "clarification_needed"


class RoutingDecision(BaseModel):
    """Routing classification outcome with diagnostics."""

    kind: RequestKind
    normalized_query: str
    command_name: str | None = None
    command_args: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    reasoning: str = ""
    is_sql: bool = False


class IntentRouter:
    """Classifies user inputs into deterministic action categories."""

    def route(self, query: str, *, dialect: str | None = None) -> RoutingDecision:  # noqa: PLR0911, PLR0912
        """Route user query to appropriate execution or explanation pathway."""
        if len(query) > _MAX_REQUEST_CHARS or any(
            ord(char) < _CONTROL_CHAR_BOUND and char not in "\t\r\n" for char in query
        ):
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query="",
                clarification_question=(
                    f"Enter a request of at most {_MAX_REQUEST_CHARS:,} characters "
                    "without terminal control characters."
                ),
                reasoning="Invalid input size or control characters",
            )
        clean = normalize_input(query)
        if not clean:
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question="Please enter a question or query.",
                reasoning="Empty input",
            )
        sentences = _SENTENCE_BOUNDARY.split(clean.casefold())
        if len(sentences) > _MAX_REPEATED_SENTENCES and len(set(sentences)) == 1:
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query="",
                clarification_question="Send a single copy of the repeated request.",
                reasoning="Repeated request",
            )
        for pattern, message in _UNSUPPORTED_REQUESTS:
            if pattern.search(clean):
                return RoutingDecision(
                    kind=RequestKind.CLARIFICATION_NEEDED,
                    normalized_query=clean,
                    clarification_question=message,
                    reasoning="Request outside the database interface",
                )
        if dialect == "postgres" and _DROP_CONNECTED_DATABASE.fullmatch(clean):
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question="PostgreSQL refuses to drop the database you are connected to.",
                reasoning="Current PostgreSQL database cannot be dropped from this session",
            )

        # Help commands (? / help / /help / .help)
        if clean.lower() in ("help", "?", "help me", "help help") or clean.startswith("?"):
            parts = clean.split()
            cmd_args = parts[1:] if len(parts) > 1 else []
            return RoutingDecision(
                kind=RequestKind.COMMAND,
                normalized_query="/help",
                command_name="/help",
                command_args=cmd_args,
                reasoning="Detected help command",
            )

        # Incomplete bare SQL keyword (UNSQL_EDGE_CASES.md A21)
        if clean.lower() in (
            "select",
            "drop",
            "insert",
            "update",
            "delete",
            "create",
            "alter",
            ";",
            ";;",
            "--",
        ):
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question=(
                    f"Keyword '{clean}' is incomplete. Please specify a complete query or table."
                ),
                reasoning="Bare incomplete SQL keyword",
            )

        # 0. Exit commands (exit, quit, bye)
        if re.match(r"^(?:exit|quit|bye)\s*;?$", clean, re.IGNORECASE):
            return RoutingDecision(
                kind=RequestKind.COMMAND,
                normalized_query=clean,
                command_name="/exit",
                command_args=[],
                reasoning="Detected exit command",
            )

        # Resume / Continuation commands (resume, continue, finish plan, etc.)
        if re.match(r"^(?:resume|continue|continue plan|finish plan|finish the plan|run the rest|probe and continue)\s*;?$", clean, re.IGNORECASE):
            return RoutingDecision(
                kind=RequestKind.COMMAND,
                normalized_query="/resume",
                command_name="/resume",
                command_args=[],
                reasoning="Detected plan continuation / resume command",
            )

        # 1. Dot commands, slash commands, script commands (\!, \i, @, HOST)
        if (
            clean.startswith(".")
            or (clean.startswith("/") and len(clean) > 1 and clean[1].isalpha())
            or clean.startswith("\\")
            or clean.startswith("@")
            or re.match(r"^HOST\b", clean, re.IGNORECASE)
        ):
            parts = clean.split()
            cmd_name = parts[0] if parts else clean
            cmd_args = parts[1:] if len(parts) > 1 else []
            return RoutingDecision(
                kind=RequestKind.COMMAND,
                normalized_query=clean,
                command_name=cmd_name,
                command_args=cmd_args,
                reasoning=f"Detected command: {cmd_name}",
            )

        # Preserve SQL text because normalizing Unicode can change literals and identifiers.
        sql_fence = _SQL_FENCE.fullmatch(query)
        sql_target = (sql_fence.group(1) if sql_fence else query).strip()
        prefix_match = re.match(
            r"^(?:show\s+me|can\s+you|please|gimme)\s+(select\b.*)",
            sql_target,
            re.IGNORECASE | re.DOTALL,
        )
        if prefix_match:
            sql_target = prefix_match.group(1).strip()

        # 2. Direct SQL parsing check
        # Check for direct procedural/programmable statements first (D-129)
        if (
            re.match(r"^\s*CALL\s+[a-zA-Z_]\w*", sql_target, re.IGNORECASE)
            or re.match(r"^\s*DO\s+(?:\$|\'|\bLANGUAGE\b)", sql_target, re.IGNORECASE)
            or re.match(
                r"^\s*(?:CREATE|DROP|ALTER)\s+(?:OR\s+REPLACE\s+)?(?:TRIGGER|FUNCTION|PROCEDURE|PACKAGE)\b",
                sql_target,
                re.IGNORECASE,
            )
        ):
            return RoutingDecision(
                kind=RequestKind.PROGRAMMABLE,
                normalized_query=sql_target,
                reasoning="Parsed direct SQL programmable statement (D-129)",
                is_sql=True,
            )

        try:
            parsed = None
            if _SQL_PREFIX.match(sql_target):
                read = _SQLGLOT_DIALECTS.get(dialect, dialect) if dialect else None
                parsed = sqlglot.parse_one(sql_target, read=read)
            # SQLGlot accepts MySQL's DELETE target syntax in a PostgreSQL parse.
            if dialect == "postgres" and isinstance(parsed, exp.Delete) and parsed.this is False:
                parsed = None
            if dialect == "access" and isinstance(parsed, exp.Copy):
                parsed = None
            if isinstance(parsed, exp.Command) and (
                (parsed.this or "").upper() in ("CALL", "DO")
                or (
                    (parsed.this or "").upper() == "EXPLAIN"
                    and not any(pat.search(clean) for pat in _EDU_PATTERNS)
                )
            ):
                return RoutingDecision(
                    kind=RequestKind.READ
                    if parsed.this.upper() == "EXPLAIN"
                    else RequestKind.PROGRAMMABLE,
                    normalized_query=sql_target,
                    reasoning="Parsed direct SQL procedural command (D-129)",
                    is_sql=True,
                )
            if isinstance(parsed, exp.Query):
                return RoutingDecision(
                    kind=RequestKind.READ,
                    normalized_query=sql_target,
                    reasoning="Parsed direct SQL read statement",
                    is_sql=True,
                )
            if isinstance(
                parsed,
                (
                    exp.Insert,
                    exp.Update,
                    exp.Delete,
                    exp.Create,
                    exp.Alter,
                    exp.Drop,
                    exp.Merge,
                    exp.Copy,
                    exp.TruncateTable,
                ),
            ):
                return RoutingDecision(
                    kind=RequestKind.MUTATION,
                    normalized_query=sql_target,
                    reasoning="Parsed direct SQL mutation statement",
                    is_sql=True,
                )
        except SqlglotError:
            pass

        # 3. Connection troubleshooting
        if any(pat.search(clean) for pat in _CONN_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.CONNECTION_HELP,
                normalized_query=clean,
                reasoning="Matched connection guidance pattern",
            )

        # 4. Educational conceptual question
        if any(pat.search(clean) for pat in _EDU_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.EDUCATIONAL,
                normalized_query=clean,
                reasoning="Matched educational concept pattern",
            )

        # 5. Schema introspection query
        if any(pat.search(clean) for pat in _SCHEMA_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.SCHEMA_QUESTION,
                normalized_query=clean,
                reasoning="Matched schema inspection pattern",
            )

        # 6. Natural language programmable code (D-129)
        if any(pat.search(clean) for pat in _PROGRAMMABLE_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.PROGRAMMABLE,
                normalized_query=clean,
                reasoning="Matched programmable code intent pattern (D-129)",
            )

        # 6. Natural language mutation
        if any(pat.search(clean) for pat in _MUTATION_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.MUTATION,
                normalized_query=clean,
                reasoning="Matched natural language mutation pattern",
            )

        # 7. Natural language read
        if any(pat.search(clean) for pat in _READ_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.READ,
                normalized_query=clean,
                reasoning="Matched natural language read pattern",
            )

        # 8. Ambiguous / Vague queries requiring clarification (INV-04)
        words = clean.split()
        if len(words) <= _MIN_CLARIFICATION_WORDS:
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question=(
                    f"Did you want to query data from '{clean}', inspect its schema, "
                    "or make a modification?"
                ),
                reasoning="Input is ambiguous and underspecified",
            )

        # Default fallback to READ for general analytical prompts
        return RoutingDecision(
            kind=RequestKind.READ,
            normalized_query=clean,
            reasoning="Defaulted to analytical read request",
        )
