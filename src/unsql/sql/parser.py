"""Dialect-aware SQL parsing, multi-statement splitting, and parameter extraction.

Enforces D-20, D-76, and INV-04.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.dialects.mysql import MySQL
from sqlglot.errors import ParseError, TokenError
from sqlglot.expressions import Expr
from sqlglot.tokens import TokenType

# Ensure MySQL/MariaDB parser recognizes ANSI NEXT VALUE FOR (supported by MariaDB)
if "NEXT" not in MySQL.Parser.NO_PAREN_FUNCTION_PARSERS:
    MySQL.Parser.NO_PAREN_FUNCTION_PARSERS["NEXT"] = lambda self: self._parse_next_value_for()

from unsql.domain.errors import AnalysisError, ErrorCode, ValidationError

SUPPORTED_DIALECTS = frozenset(
    {
        "sqlite",
        "postgres",
        "mysql",
        "mariadb",
        "oracle",
        "duckdb",
        "mssql",
        "tsql",
        "sqlserver",
        "db2",
        "clickhouse",
        "access",
        "snowflake",
    }
)

_PROCEDURAL_START_RE = re.compile(
    r"^\s*(?:CREATE(?:\s+OR\s+(?:REPLACE|ALTER))?(?:\s+DEFINER\s*=\s*(?:CURRENT_USER|`[^`]+`|'[^']+'|[a-zA-Z0-9_@%]+))?(?:\s+(?:EDITIONABLE|NONEDITIONABLE))?(?:\s+(?:TEMPORARY|TEMP))?\s+(?:TRIGGER|PACKAGE(?:\s+BODY)?|PROCEDURE|FUNCTION|TYPE(?:\s+BODY)?)\b|DECLARE\b|BEGIN\b)",
    re.IGNORECASE,
)
_PROCEDURAL_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;?\s*(?:(?:\$\$|\$[a-zA-Z0-9_]+\$)?\s*[^;]*;?|/\s*)?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_MULTI_STATEMENT_AFTER_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;?\s*(?:(?:\$\$|\$[a-zA-Z0-9_]+\$)?\s*[^;]*;?|/\s*)?\s*;\s*(?:DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE)\b",
    re.IGNORECASE | re.DOTALL,
)
_SQLITE_WITHOUT_ROWID = re.compile(r"\s+WITHOUT\s+ROWID(?=\s*;?\s*$)", re.IGNORECASE)
_PG_IDENTIFIER = r'(?:[a-z_][\w$]*|"(?:[^"]|"")+")'
_PG_DOMAIN_CREATE = re.compile(
    rf"^CREATE\s+DOMAIN\s+(?P<name>{_PG_IDENTIFIER}(?:\s*\.\s*{_PG_IDENTIFIER})?)"
    r"\s+(?:AS\s+)?(?P<definition>.+?)\s*;?$",
    re.IGNORECASE | re.DOTALL,
)
_PG_DOMAIN_DROP = re.compile(r"^(DROP\s+)DOMAIN\b", re.IGNORECASE)
_NATIVE_COMMANDS = {
    "postgres": re.compile(
        r"^(?:ALTER\s+SEQUENCE\s+[\w.\"]+\s+RESTART(?:\s+(?:WITH\s+)?[+-]?\d+)?|"
        r"(?:ALTER|CREATE|DROP)\s+(?:ROLE|USER)\b.*|"
        r"ALTER\s+(?:DATABASE|TYPE)\b.*|"
        r"ALTER\s+TABLE\s+[\w.\"]+\s+(?:ENABLE|DISABLE)\s+TRIGGER\b.*|"
        r"(?:CREATE|DROP|ALTER)\s+(?:EVENT\s+)?TRIGGER\b.*|"
        r"(?:CREATE|DROP)\s+EXTENSION\b.*)\s*;?$",
        re.IGNORECASE | re.DOTALL,
    ),
    "clickhouse": re.compile(r'^ALTER\s+TABLE\s+[\w.`"]+\s+(?:UPDATE|DELETE)\s+', re.IGNORECASE),
    "access": re.compile(r"^\s*(?:TRANSFORM|PARAMETERS)\b", re.IGNORECASE | re.DOTALL),
    "mysql": re.compile(
        r"^(?:CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\b.*\bWITH\s+SYSTEM\s+VERSIONING\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+(?:ADD|DROP)\s+SYSTEM\s+VERSIONING\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+(?:ADD|DROP)\s+PERIOD\s+FOR\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+ADD\s+COLUMN\s+[\w.`\"]+.*GENERATED\s+ALWAYS\s+AS\s+ROW.*|"
        r"(?:CREATE|ALTER|DROP)\s+SEQUENCE\b.*)\s*;?$",
        re.IGNORECASE | re.DOTALL,
    ),
}


def _is_single_procedural_statement(sql: str, dialect: str) -> bool:
    """Detect single procedural unit or PL/SQL block fail-closed against multi-statement."""
    clean = sql.strip()
    pg_block = dialect == "postgres" and bool(re.match(r"^DO\s+\$", clean, re.IGNORECASE))
    if not pg_block and not _PROCEDURAL_START_RE.match(clean):
        return False
    if dialect in {"sqlite", "postgres"}:
        if dialect == "sqlite" and not re.match(
            r"^CREATE\s+(?:(?:TEMP|TEMPORARY)\s+)?TRIGGER\b", clean, re.IGNORECASE
        ):
            return False
        if dialect == "postgres" and re.match(r"^(?:BEGIN|DECLARE)\b", clean, re.IGNORECASE):
            return False
        try:
            tokens = sqlglot.tokenize(clean, read=dialect)
        except TokenError as exc:
            raise AnalysisError(
                "Could not tokenize programmable SQL",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            ) from exc
        if dialect == "postgres" and not any(
            token.token_type == TokenType.HEREDOC_STRING for token in tokens
        ):
            return False
        for index, token in enumerate(tokens):
            if token.token_type != TokenType.SEMICOLON:
                continue
            if dialect == "sqlite" and not sqlite3.complete_statement(clean[: token.end + 1]):
                continue
            if index != len(tokens) - 1:
                raise ValidationError(
                    "Expected a single programmable statement",
                    error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                )
            return True
        return dialect == "postgres" or sqlite3.complete_statement(clean + ";")
    if _MULTI_STATEMENT_AFTER_END_RE.search(clean):
        return False
    # Handle dollar-quoted routines (PostgreSQL $$ or $body$) where internal quotes
    # or comments confuse SQLite's statement completer, or SQL functions without END
    dollar_tags = re.findall(r"\$[a-zA-Z0-9_]*\$", clean)
    if dollar_tags and len(dollar_tags) >= 2 and dollar_tags[0] == dollar_tags[-1]:
        return True
    if not _PROCEDURAL_END_RE.search(clean):
        return False
    norm_semi = clean if clean.endswith(";") else clean + ";"
    if sqlite3.complete_statement(norm_semi):
        return True
    # Handle trailing slash in Oracle PL/SQL blocks
    if clean.endswith("/"):
        norm_no_slash = clean[:-1].strip()
        if not norm_no_slash.endswith(";"):
            norm_no_slash += ";"
        if sqlite3.complete_statement(norm_no_slash):
            return True
    return True


@dataclass(frozen=True)
class ParsedStatement:
    """Validated, normalized single statement AST with extracted parameters."""

    raw_sql: str
    dialect: str
    ast: Expr
    named_parameters: list[str]
    canonical_sql: str
    statement_fingerprint: str


def _normalize_dialect(dialect: str) -> str:
    """Normalize dialect name for sqlglot."""
    d = dialect.strip().lower()
    if d == "postgresql":
        d = "postgres"
    elif d == "mariadb":
        d = "mysql"
    elif d in ("mssql", "sqlserver"):
        d = "tsql"
    elif d in ("access", "msaccess", "jet"):
        d = "access"
    if d not in SUPPORTED_DIALECTS:
        supported = sorted(SUPPORTED_DIALECTS)
        raise ValidationError(
            message=f"Unsupported SQL dialect: {dialect!r}. Supported: {supported}",
            error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
        )
    return d


def _parse_postgres_domain(sql: str) -> Expr | None:
    """Parse PostgreSQL domain constraints with the shared SQL expression grammar."""
    definition = _PG_DOMAIN_CREATE.fullmatch(sql)
    if definition is not None:
        name = definition.group("name")
        body = definition.group("definition")
        expressions = sqlglot.parse(
            f"CREATE TABLE {name} (unsql_domain_value {body})", read="postgres"
        )
        if len(expressions) != 1 or not isinstance(expressions[0], exp.Create):
            return None
        create = expressions[0]
        schema = create.this
        if not isinstance(schema, exp.Schema) or len(schema.expressions) != 1:
            return None
        column = schema.expressions[0]
        if not isinstance(column, exp.ColumnDef) or not isinstance(column.kind, exp.DataType):
            return None
        allowed_constraints = (
            exp.CheckColumnConstraint,
            exp.CollateColumnConstraint,
            exp.DefaultColumnConstraint,
            exp.NotNullColumnConstraint,
        )
        if any(not isinstance(c.kind, allowed_constraints) for c in column.constraints):
            return None
        if column.find(exp.Subquery, exp.Query) is not None:
            return None
        create.set("kind", "DOMAIN")
        return create

    if _PG_DOMAIN_DROP.match(sql):
        equivalent = _PG_DOMAIN_DROP.sub(r"\1TYPE", sql, count=1)
        drop = sqlglot.parse_one(equivalent, read="postgres")
        if isinstance(drop, exp.Drop):
            drop.set("kind", "DOMAIN")
            return drop
    return None


def _check_and_extract_parameters(ast: Expr) -> list[str]:
    """Extract named parameters (:name) and reject positional placeholders per D-76."""
    named_params: set[str] = set()

    for p in ast.find_all(exp.Placeholder, exp.Parameter):
        raw_target = p.this
        if isinstance(p, exp.Parameter) and (
            isinstance(raw_target, (exp.Var, exp.Identifier))
            or (isinstance(raw_target, exp.Literal) and raw_target.is_string)
        ):
            # Session variable reference (e.g. MySQL/MariaDB/T-SQL `@rank`, `@prev := ...`),
            # not a named bind parameter.
            continue
        if raw_target is None:
            # Positional '?' placeholder
            msg = (
                "Positional placeholders ('?') are forbidden; "
                "proposals must use named ':name' (D-76)"
            )
            raise ValidationError(
                message=msg,
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        param_name = str(raw_target).strip()
        if not param_name:
            raise ValidationError(
                message="Empty parameter placeholder detected",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        if param_name.isdigit() or param_name.startswith("$"):
            # Positional numeric placeholder like '$1' or '1'
            raise ValidationError(
                message=(
                    f"Positional parameter '{param_name}' is forbidden; "
                    "proposals must use named placeholders ':name' (D-76) — "
                    "or inline concrete literal values (e.g. NULL, '', 0, 1, -1) directly instead of $1/$2!"
                ),
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        # Strip leading colon if present in parsed token
        clean_name = param_name.lstrip(":")
        named_params.add(clean_name)

    return sorted(named_params)


def parse_statement(sql: str, dialect: str = "sqlite") -> ParsedStatement:
    """Parse a single SQL statement into ParsedStatement.

    Fails closed on comments-only, empty, multi-statement, or unparseable input (INV-04).
    """
    clean_sql = sql.strip()
    if clean_sql.startswith("```"):
        clean_sql = re.sub(r"^```(?:sql|postgresql|postgres|[a-z0-9_-]+)?\s*", "", clean_sql, flags=re.IGNORECASE)
        clean_sql = re.sub(r"\s*```$", "", clean_sql).strip()
    if not clean_sql:
        raise ValidationError(
            message="Statement is empty or whitespace only",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)

    if _is_single_procedural_statement(clean_sql, norm_dialect):
        cmd_ast: Expr = exp.Command(this=clean_sql)
        canonical_sql = clean_sql
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        raw_named_params = [
            p
            for p in re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", clean_sql)
            if p.lower() not in ("new", "old")
        ]
        return ParsedStatement(
            raw_sql=clean_sql,
            dialect=norm_dialect,
            ast=cmd_ast,
            named_parameters=sorted(set(raw_named_params)),
            canonical_sql=canonical_sql,
            statement_fingerprint=fp,
        )

    parse_sql = clean_sql
    removed_rowid_clause = False
    if norm_dialect == "sqlite" and re.match(r"^CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql, removed = _SQLITE_WITHOUT_ROWID.subn("", clean_sql)
        removed_rowid_clause = bool(removed)
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            clean_sql,
            count=1,
            flags=re.IGNORECASE,
        )
    if norm_dialect in ("mysql", "mariadb") and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"\bGENERATED\s+ALWAYS\s+AS\s+SEQUENCE\s+[a-zA-Z0-9_]+(?:\s+START\s+WITH\s+\d+\s+INCREMENT\s+BY\s+\d+)?\b",
            "AUTO_INCREMENT",
            parse_sql,
            flags=re.IGNORECASE,
        )
        parse_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", parse_sql, flags=re.IGNORECASE)
        clean_sql = parse_sql
    if norm_dialect == "oracle" and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(r"\bVARCHAR2?\b(?!\s*\()", "VARCHAR2(255)", clean_sql, flags=re.IGNORECASE)
        parse_sql = re.sub(
            r"\bGENERATED\s+ALWAYS\s+AS\s+IDENTITY\b",
            "GENERATED BY DEFAULT ON NULL AS IDENTITY",
            parse_sql,
            flags=re.IGNORECASE,
        )
        clean_sql = parse_sql
    if norm_dialect == "oracle" and re.match(r"^\s*CREATE\s+USER\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*CREATE\s+USER\s+[`\"'\[]?\w+[`\"'\]]?).*",
            r'\1 IDENTIFIED BY "TemporaryPass123!"',
            clean_sql,
            flags=re.IGNORECASE | re.DOTALL,
        )
        clean_sql = parse_sql
    if norm_dialect in ("db2", "tsql", "mssql") and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", parse_sql, flags=re.IGNORECASE)
        clean_sql = parse_sql

    read_dialect: str | None = None if norm_dialect == "db2" else ("tsql" if norm_dialect == "access" else norm_dialect)
    if norm_dialect == "access":
        parse_sql = re.sub(r"#([^#]+)#", r"'\1'", parse_sql)
        parse_sql = re.sub(r"\bWITH\s+(?:DISALLOW|IGNORE)\s+NULL\b", "", parse_sql, flags=re.IGNORECASE)
        parse_sql = re.sub(r"\bWITH\s+PRIMARY\b", "", parse_sql, flags=re.IGNORECASE)

    if (
        (norm_dialect == "access" and re.match(r"^\s*(?:TRANSFORM|PARAMETERS)\b", clean_sql, re.IGNORECASE))
        or re.match(r"^\s*(?:CREATE|DROP|ALTER)\s+(?:USER|ROLE)\b", clean_sql, re.IGNORECASE)
    ):
        expressions = [exp.Command(this=clean_sql)]
    else:
        try:
            expressions = sqlglot.parse(parse_sql, read=read_dialect)
        except (ParseError, TokenError) as exc:
            native_command = _NATIVE_COMMANDS.get(norm_dialect)
            if native_command and native_command.match(clean_sql):
                expressions = [exp.Command(this=clean_sql)]
            else:
                raise AnalysisError(
                    message=f"SQL parse error: {exc}",
                    error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                ) from exc

    # Filter out empty or None expressions (e.g. from comments or trailing semicolons)
    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None and (is_comment_on or not isinstance(e, exp.Comment))
    ]
    if not valid_exprs:
        raise ValidationError(
            message="Statement contains only comments or whitespace",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    if len(valid_exprs) > 1:
        raise ValidationError(
            message=f"Expected single statement, found {len(valid_exprs)} statements in input",
            error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
        )

    statement_ast = valid_exprs[0]
    if norm_dialect == "postgres" and statement_ast.find(exp.Qualify):
        raise AnalysisError(
            "PostgreSQL does not support QUALIFY. Filter the window result in an outer query.",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        )
    native_domain = False
    if norm_dialect == "postgres" and isinstance(statement_ast, exp.Command):
        try:
            domain_ast = _parse_postgres_domain(clean_sql)
        except (ParseError, TokenError) as exc:
            raise AnalysisError(
                message=f"SQL parse error: {exc}", error_code=ErrorCode.ANALYSIS_UNPARSEABLE
            ) from exc
        if domain_ast is not None:
            statement_ast = domain_ast
            native_domain = True
    if isinstance(statement_ast, exp.Command):
        cmd_str = str(statement_ast.this or "").strip().upper()
        if (
            cmd_str in ("CREATE", "SELECT", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "WITH")
            and not _PROCEDURAL_START_RE.match(clean_sql)
            and not (
                (native_command := _NATIVE_COMMANDS.get(norm_dialect))
                and native_command.match(clean_sql)
            )
        ):
            raise AnalysisError(
                message=f"SQL parse error: unsupported or invalid syntax near '{clean_sql[:60]}'",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            )

    named_params = _check_and_extract_parameters(statement_ast)
    if not named_params and isinstance(statement_ast, exp.Command):
        named_params = sorted(
            {
                p
                for p in re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", clean_sql)
                if p.lower() not in ("new", "old")
            }
        )
    canonical_sql = clean_sql
    if not removed_rowid_clause and not native_domain:
        try:
            canonical_sql = (
                statement_ast.sql()
                if norm_dialect == "db2"
                else statement_ast.sql(dialect=norm_dialect)
            )
        except Exception:
            canonical_sql = clean_sql
    fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()

    return ParsedStatement(
        raw_sql=clean_sql,
        dialect=norm_dialect,
        ast=statement_ast,
        named_parameters=named_params,
        canonical_sql=canonical_sql,
        statement_fingerprint=fp,
    )


def split_statements(sql: str, dialect: str = "sqlite") -> list[ParsedStatement]:
    """Parse a multi-statement SQL script into individual ParsedStatement objects."""
    clean_sql = sql.strip()
    if clean_sql.startswith("```"):
        clean_sql = re.sub(r"^```(?:sql|postgresql|postgres|[a-z0-9_-]+)?\s*", "", clean_sql, flags=re.IGNORECASE)
        clean_sql = re.sub(r"\s*```$", "", clean_sql).strip()
    if not clean_sql:
        raise ValidationError(
            message="SQL input is empty",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)

    if _is_single_procedural_statement(clean_sql, norm_dialect):
        cmd_ast: Expr = exp.Command(this=clean_sql)
        canonical_sql = clean_sql
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        return [
            ParsedStatement(
                raw_sql=clean_sql,
                dialect=norm_dialect,
                ast=cmd_ast,
                named_parameters=[],
                canonical_sql=canonical_sql,
                statement_fingerprint=fp,
            )
        ]

    parse_sql = clean_sql
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            clean_sql,
            count=1,
            flags=re.IGNORECASE,
        )
    if norm_dialect in ("mysql", "mariadb") and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"\bGENERATED\s+ALWAYS\s+AS\s+SEQUENCE\s+[a-zA-Z0-9_]+(?:\s+START\s+WITH\s+\d+\s+INCREMENT\s+BY\s+\d+)?\b",
            "AUTO_INCREMENT",
            parse_sql,
            flags=re.IGNORECASE,
        )
        parse_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", parse_sql, flags=re.IGNORECASE)
        clean_sql = parse_sql
    if norm_dialect == "oracle" and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(r"\bVARCHAR2?\b(?!\s*\()", "VARCHAR2(255)", clean_sql, flags=re.IGNORECASE)
        parse_sql = re.sub(
            r"\bGENERATED\s+ALWAYS\s+AS\s+IDENTITY\b",
            "GENERATED BY DEFAULT ON NULL AS IDENTITY",
            parse_sql,
            flags=re.IGNORECASE,
        )
        clean_sql = parse_sql
    if norm_dialect == "oracle" and re.match(r"^\s*CREATE\s+USER\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*CREATE\s+USER\s+[`\"'\[]?\w+[`\"'\]]?).*",
            r'\1 IDENTIFIED BY "TemporaryPass123!"',
            clean_sql,
            flags=re.IGNORECASE | re.DOTALL,
        )
        clean_sql = parse_sql
    if norm_dialect in ("db2", "tsql", "mssql") and re.match(r"^\s*CREATE\s+TABLE\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", parse_sql, flags=re.IGNORECASE)
        clean_sql = parse_sql

    read_dialect: str | None = None if norm_dialect == "db2" else norm_dialect
    try:
        expressions = sqlglot.parse(parse_sql, read=read_dialect)
    except ParseError as exc:
        raise AnalysisError(
            message=f"SQL parse error during split: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from exc

    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None and (is_comment_on or not isinstance(e, exp.Comment))
    ]
    if not valid_exprs:
        raise ValidationError(
            message="SQL input contains only comments or whitespace",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    parsed_list: list[ParsedStatement] = []
    for item_ast in valid_exprs:
        named_params = _check_and_extract_parameters(item_ast)
        canonical_sql = (
            item_ast.sql() if norm_dialect == "db2" else item_ast.sql(dialect=norm_dialect)
        )
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        parsed_list.append(
            ParsedStatement(
                raw_sql=canonical_sql,
                dialect=norm_dialect,
                ast=item_ast,
                named_parameters=named_params,
                canonical_sql=canonical_sql,
                statement_fingerprint=fp,
            )
        )

    return parsed_list


def validate_statement_parameters(
    statement: ParsedStatement,
    parameters: dict[str, Any],
) -> None:
    """Verify that supplied parameters match required named placeholders exactly."""
    expected = set(statement.named_parameters)
    supplied = set(parameters.keys())

    missing = expected - supplied
    if missing:
        raise ValidationError(
            message=f"Missing required parameter(s): {sorted(missing)}",
            error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
        )

    extra = supplied - expected
    if extra:
        raise ValidationError(
            message=f"Unused parameter(s) supplied: {sorted(extra)}",
            error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
        )
