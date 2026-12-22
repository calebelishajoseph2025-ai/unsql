"""Static SQL statement analysis, resource extraction, and risk classification.

Enforces D-20, D-76, D-78, D-79, D-80, D-83, D-121, INV-04, and INV-06.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import sqlglot
from sqlglot import exp
from sqlglot.expressions import Expr

from unsql.domain.contracts import (
    AnalyzedStatement,
    ResolvedTarget,
    RiskClass,
    SchemaSnapshot,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.domain.ids import StepID
from unsql.sql.outline_analyzer import OutlineAnalyzer, postgres_security_definer
from unsql.sql.parser import ParsedStatement, parse_statement

logger = logging.getLogger(__name__)

StatementKind = Literal[
    "select",
    "insert",
    "update",
    "delete",
    "ddl",
    "transaction_control",
    "session_set",
    "administrative",
    "programmable_definition",
    "programmable_execution",
    "dynamic_or_unknown",
]

_MAX_LINKED_SERVER_PARTS: int = 4

_SQLITE_READONLY_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "foreign_key_list",
    "index_list",
    "index_info",
    "index_xinfo",
    "database_list",
}
SQLITE_PRAGMA_TABLES = frozenset(
    f"pragma_{name}" for name in _SQLITE_READONLY_PRAGMAS if name != "database_list"
)


def compute_sha256(data: Any) -> str:
    """Compute deterministic SHA-256 hex digest of JSON-serializable structure."""
    canonical_json = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def compute_parameter_digest(parameters: dict[str, Any] | None) -> str:
    """Compute SHA-256 digest over canonical JSON of bound parameters (D-83)."""
    return compute_sha256(parameters or {})


def compute_action_fingerprint(
    statement_fingerprint: str,
    parameter_digest: str,
    write_resources: list[str],
) -> str:
    """Compute action fingerprint binding statement, parameters, and targets."""
    payload = {
        "action": [
            statement_fingerprint,
            parameter_digest,
            sorted(write_resources),
        ]
    }
    return compute_sha256(payload)


_FUNC_ALLOWLISTS: dict[str, tuple[set[str], set[str]]] = {}


def _load_function_lists(dialect: str = "sqlite") -> tuple[set[str], set[str]]:
    """Load allowed and denied functions for dialect from TOML (D-79)."""
    norm = dialect.lower()
    if norm in ("mariadb", "mysql"):
        norm = "mysql"
    elif norm in ("mssql", "sqlserver", "tsql"):
        norm = "tsql"
    elif norm in ("clickhouse", "ch"):
        norm = "clickhouse"
    if norm in _FUNC_ALLOWLISTS:
        return _FUNC_ALLOWLISTS[norm]

    filename = f"functions_{norm}.toml"
    path = Path(__file__).parent / filename
    if not path.is_file():
        path = Path(__file__).parent / "functions_sqlite.toml"

    if not path.is_file():
        return set(), set()

    with open(path, "rb") as f:
        data = tomllib.load(f)

    allowed: set[str] = set()
    allow_sect = data.get("allow", {})
    for group in ("scalar", "aggregate", "window"):
        for name in allow_sect.get(group, []):
            allowed.add(name.lower())

    denied: set[str] = set()
    deny_sect = data.get("deny", {})
    for name in deny_sect.get("functions", []):
        denied.add(name.lower())

    _FUNC_ALLOWLISTS[norm] = (allowed, denied)
    return allowed, denied


def _extract_table_name(tbl: exp.Table | None, dialect: str = "") -> str | None:
    if tbl is None:
        return None
    name = tbl.name
    quoted = False
    if hasattr(tbl.this, "args"):
        quoted = bool(tbl.this.args.get("quoted", False))
    if isinstance(tbl.this, (exp.Anonymous, exp.Func)):
        fn_name = tbl.this.name or str(getattr(tbl.this, "this", "") or "")
        fn_name = fn_name.split("(")[0].strip("\"'`[] ")
        return fn_name if fn_name else None
    if not name and tbl.this:
        raw_str = str(tbl.this)
        quoted = quoted or raw_str.startswith(('"', "'", "`", "["))
        name = raw_str
    if name:
        name = name.strip("\"'`[]")
        if hasattr(tbl.this, "args") and tbl.this.args.get("temporary"):
            sql_rep = tbl.sql(dialect="tsql") if dialect in ("tsql", "mssql", "sqlserver") else tbl.sql()
            if sql_rep.startswith("##") and not name.startswith("##"):
                name = f"##{name}"
            elif sql_rep.startswith("#") and not name.startswith("#"):
                name = f"#{name}"
        if dialect == "oracle" and not quoted:
            name = name.upper()
    return name.strip() if name else None


def _strip_literals_and_comments(sql: str) -> str:
    """Replace string/quoted literals and SQL comments with spaces for keyword scanning."""
    return re.sub(
        r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"|--[^\n]*|/\*[\s\S]*?\*/",
        " ",
        sql,
    )


def _check_dynamic_sql(ast: Expr, raw_sql: str) -> bool:
    """Detect dynamic SQL execution constructs."""
    upper = _strip_literals_and_comments(raw_sql).upper()
    if re.search(r"\b(?:EXECUTE\s+IMMEDIATE|SP_EXECUTESQL|PREPARE\s+|EXEC\s*\()", upper):
        return True
    for cmd in ast.find_all(exp.Command):
        cmd_str = str(cmd.this).upper()
        if any(kw in cmd_str for kw in ("EXECUTE", "EXEC", "PREPARE")):
            return True
    return False


_AST_KIND_MAP: tuple[tuple[type[Expr], StatementKind], ...] = (
    (exp.Select, "select"),
    (exp.Union, "select"),
    (exp.Intersect, "select"),
    (exp.Except, "select"),
    (exp.Insert, "insert"),
    (exp.Update, "update"),
    (exp.Delete, "delete"),
    (exp.Merge, "update"),
    (exp.Drop, "ddl"),
    (exp.Alter, "ddl"),
    (exp.TruncateTable, "ddl"),
    (exp.Transaction, "transaction_control"),
    (exp.Commit, "transaction_control"),
    (exp.Rollback, "transaction_control"),
    (exp.Set, "session_set"),
    (exp.Pragma, "administrative"),
)


def _classify_from_ast(ast: Expr) -> StatementKind | None:
    if isinstance(ast, exp.Create):
        target = ast.this
        if isinstance(target, exp.UserDefinedFunction):
            return "programmable_definition"
        kind_str = str(ast.args.get("kind", "")).upper()
        if kind_str in ("TRIGGER", "PROCEDURE", "FUNCTION", "PACKAGE"):
            return "programmable_definition"
        return "ddl"

    for ast_type, kind in _AST_KIND_MAP:
        if isinstance(ast, ast_type):
            return kind
    return None


_PREFIX_KIND_MAP: tuple[tuple[tuple[str, ...], StatementKind], ...] = (
    (("BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"), "transaction_control"),
    (("PRAGMA", "ATTACH", "DETACH"), "administrative"),
    (("CALL", "DO", "EXEC"), "programmable_execution"),
    (("CREATE", "ALTER", "DROP", "TRUNCATE", "ANALYZE", "REINDEX", "VACUUM", "COMMENT"), "ddl"),
    (("INSERT", "REPLACE"), "insert"),
    (("UPDATE",), "update"),
    (("DELETE",), "delete"),
    (("MERGE",), "update"),
    (("REFRESH",), "update"),
    (
        ("LOCK", "COPY", "LISTEN", "NOTIFY", "LOAD", "SET TRANSACTION", "PREPARE"),
        "dynamic_or_unknown",
    ),
    (("GRANT", "REVOKE", "SET"), "session_set"),
    (("SELECT", "WITH", "EXPLAIN"), "select"),
)


def _classify_statement(ast: Expr, raw_sql: str) -> StatementKind:  # noqa: PLR0911
    """Classify the root statement kind."""
    if _check_dynamic_sql(ast, raw_sql):
        return "dynamic_or_unknown"

    upper = raw_sql.strip().upper()
    if upper.startswith(("TRANSFORM ", "TRANSFORM\t", "TRANSFORM\n")):
        return "select"
    if upper.startswith("PARAMETERS"):
        pm = re.search(r";\s*(SELECT|TRANSFORM|INSERT|UPDATE|DELETE)\b", upper)
        if pm:
            pq = pm.group(1)
            if pq in ("SELECT", "TRANSFORM"):
                return "select"
            elif pq == "INSERT":
                return "insert"
            elif pq == "UPDATE":
                return "update"
            elif pq == "DELETE":
                return "delete"
        return "select"
    if not upper.startswith("SELECT") and re.search(
        r"\bCREATE\s+(?:DEFINER\s*=\s*(?:CURRENT_USER|`[^`]+`|'[^']+'|\S+)\s+)?(?:OR\s+(?:REPLACE|ALTER)\s+)?(?:TRIGGER|FUNCTION|PROCEDURE|PACKAGE)\b", upper
    ):
        return "programmable_definition"
    if upper.startswith(("CALL ", "CALL\t", "DO ", "DO\t", "EXEC ", "EXEC\t")):
        return "programmable_execution"
    if (
        (upper.startswith("BEGIN") or upper.startswith("DECLARE"))
        and not any(kw in upper for kw in ("TRANSACTION", "DEFERRED", "IMMEDIATE", "EXCLUSIVE"))
        and re.search(r"\bEND\s*;", upper)
    ):
        return "programmable_execution"

    ast_kind = _classify_from_ast(ast)
    if ast_kind is not None:
        return ast_kind

    tok = upper[:20].strip()
    for prefixes, kind in _PREFIX_KIND_MAP:
        if any(tok.startswith(k) for k in prefixes):
            return kind

    return "dynamic_or_unknown"


def _extract_resources(
    ast: Expr,
    kind: StatementKind,
    dialect: str = "",
) -> tuple[list[str], list[str], list[ResolvedTarget]]:
    """Extract distinct read and written resource table names and targets."""
    written: set[str] = set()
    read: set[str] = set()
    targets: list[ResolvedTarget] = []

    ctes = {cte.alias_or_name.casefold(): cte for cte in ast.find_all(exp.CTE) if cte.alias_or_name}

    def is_cte_reference(table: exp.Table) -> bool:
        return not table.db and not table.catalog and table.name.casefold() in ctes

    def add_written_table(table: exp.Table) -> None:
        name = _extract_table_name(table, dialect=dialect)
        if name and name not in written:
            written.add(name)
            targets.append(ResolvedTarget(name=name, kind="table"))

    if isinstance(ast, exp.Create) and isinstance(ast.expression, exp.Query):
        target = ast.this.this if isinstance(ast.this, exp.Schema) else ast.this
        if isinstance(target, exp.Table):
            add_written_table(target)
    elif kind == "ddl":
        for table in ast.find_all(exp.Table):
            if not is_cte_reference(table):
                add_written_table(table)

    if isinstance(ast, exp.Select) and dialect in {"postgres", "tsql", "access"}:
        into = ast.args.get("into")
        if isinstance(into, exp.Into) and isinstance(into.this, exp.Table):
            add_written_table(into.this)

    for mutation in ast.find_all(exp.Insert, exp.Update, exp.Delete, exp.Merge):
        target = mutation.this
        if isinstance(target, exp.Schema):
            target = target.this
        if not isinstance(target, exp.Table):
            continue
        if is_cte_reference(target):
            for table in ctes[target.name.casefold()].find_all(exp.Table):
                if not is_cte_reference(table):
                    add_written_table(table)
        else:
            add_written_table(target)
        for join in target.args.get("joins") or []:
            for table in join.find_all(exp.Table):
                if not is_cte_reference(table):
                    add_written_table(table)

    for tbl in ast.find_all(exp.Table):
        t_name = _extract_table_name(tbl, dialect=dialect)
        if t_name and not is_cte_reference(tbl) and t_name not in written:
            read.add(t_name)

    if isinstance(ast, exp.Command) and str(ast.this).strip().upper().startswith("TRANSFORM"):
        m = re.search(r"\bSELECT\b(.+?)\bPIVOT\b", str(ast.this), re.IGNORECASE | re.DOTALL)
        if m:
            inner_select = "SELECT " + m.group(1)
            try:
                inner_ast = sqlglot.parse_one(inner_select, read="tsql")
                for tbl in inner_ast.find_all(exp.Table):
                    t_name = _extract_table_name(tbl, dialect=dialect)
                    if t_name and not is_cte_reference(tbl) and t_name not in written:
                        read.add(t_name)
            except Exception:
                pass

    if isinstance(ast, exp.Command):
        cmd_text = str(ast.this).strip()
        m_alter = re.match(r"^\s*ALTER\s+TABLE\s+([`\"'\[]?\w+[`\"'\]]?)", cmd_text, re.IGNORECASE)
        if m_alter:
            t_name = m_alter.group(1).strip("\"'`[]")
            if dialect == "oracle":
                t_name = t_name.upper()
            written.add(t_name)
            targets.append(ResolvedTarget(name=t_name, kind="table"))

    return sorted(read), sorted(written), targets


def _extract_eq_columns(cond: Expr) -> dict[str, Expr]:
    """Extract equality columns from top-level conjunctions."""
    conjuncts: list[Expr] = []
    if isinstance(cond, exp.And):
        conjuncts.extend(cond.flatten())
    else:
        conjuncts.append(cond)

    eq_cols: dict[str, Expr] = {}
    for conj in conjuncts:
        if not isinstance(conj, exp.EQ):
            continue
        left, right = conj.left, conj.right
        col_node: exp.Column | None = None
        val_node: Expr | None = None

        if isinstance(left, exp.Column):
            col_node = left
            val_node = right
        elif isinstance(right, exp.Column):
            col_node = right
            val_node = left

        if col_node is None or val_node is None:
            continue
        if not isinstance(val_node, (exp.Literal, exp.Placeholder, exp.Parameter)):
            continue

        eq_cols[col_node.name.strip("\"'`[]").lower()] = conj

    return eq_cols


def _validate_where_ast(ast: Expr) -> tuple[Expr | None, str | None]:
    """Validate WHERE AST structure per D-80."""
    where_node = ast.args.get("where")
    if not isinstance(where_node, exp.Where) or where_node.this is None:
        return None, "No WHERE clause present on mutating statement"
    cond = where_node.this
    if list(cond.find_all(exp.Or)):
        return None, "Predicate contains OR expression, failing bounded-write proof"
    if list(cond.find_all(exp.Select, exp.Subquery)):
        return None, "Predicate contains subquery, failing bounded-write proof"
    return cond, None


def _check_d80_bounded_proof(
    ast: Expr,
    target_table_name: str,
    schema_snapshot: SchemaSnapshot | None,
) -> tuple[bool, dict[str, Any] | None, list[str]]:
    """Evaluate D-80 bounded-write proof against target table keys and snapshot."""
    cond, err = _validate_where_ast(ast)
    if err is not None or cond is None:
        return False, None, [err or "Invalid WHERE clause"]

    eq_cols = _extract_eq_columns(cond)
    if not eq_cols:
        return False, None, ["Predicate has no direct column equality comparisons"]

    if schema_snapshot is None:
        return True, {"target_table": target_table_name, "unverified": True}, []

    tbl_meta = next(
        (t for t in schema_snapshot.tables if t.name.lower() == target_table_name.lower()),
        None,
    )
    if tbl_meta is None:
        return False, None, [f"Target table '{target_table_name}' not found in snapshot"]

    candidate_keys: list[tuple[str, list[str]]] = [
        (
            "primary_key" if c.type == "primary_key" else "unique_constraint",
            [col.lower() for col in c.columns],
        )
        for c in tbl_meta.constraints
        if c.type in ("primary_key", "unique")
    ]
    for idx in tbl_meta.indexes:
        if idx.unique and not idx.partial:
            candidate_keys.append(("unique_index", [col.lower() for col in idx.columns]))

    eq_set = set(eq_cols.keys())
    for key_type, key_cols in candidate_keys:
        if key_cols and set(key_cols).issubset(eq_set):
            evidence = {
                "target_table": target_table_name,
                "bounded_by": key_type,
                "key_columns": key_cols,
                "matched_equalities": [eq_cols[col].sql() for col in key_cols],
            }
            return True, evidence, []

    return False, None, [f"Predicate does not cover primary/unique key on '{target_table_name}'"]


_SKIP_FUNC_NODES = (
    exp.Connector,
    exp.Binary,
    exp.Case,
    exp.If,
    exp.Cast,
    exp.Exists,
    exp.Collate,
    exp.TsOrDsToTimestamp,
    exp.TsOrDsToDate,
    exp.DateToDi,
    exp.DiToDate,
    exp.TsOrDsAdd,
    exp.TsOrDsDiff,
    exp.Array,
    exp.Slice,
    exp.Bracket,
    exp.Interval,
    exp.NextValueFor,
)

_SQLGLOT_KEY_TO_SQLITE = {
    "str_position": "instr",
    "strposition": "instr",
    "chr": "char",
    "time_to_str": "strftime",
    "timetostr": "strftime",
    "rand": "random",
}

_SQLGLOT_KEY_TO_POSTGRES = {
    "time_to_str": "to_char",
    "timetostr": "to_char",
    "timestamp_trunc": "date_trunc",
    "timestamptrunc": "date_trunc",
    "group_concat": "string_agg",
    "groupconcat": "string_agg",
    "str_position": "strpos",
    "strposition": "strpos",
}


def _extract_function_name(func: Expr, dialect: str = "sqlite") -> str:  # noqa: PLR0911, PLR0912
    """Extract canonical function name for dialect."""
    cur_node: Any = func
    while isinstance(getattr(cur_node, "parent", None), exp.Dot):
        cur_node = cur_node.parent
    if cur_node is not func:
        sg_d = {"postgresql": "postgres", "mariadb": "mysql", "mssql": "tsql", "sqlserver": "tsql"}.get(dialect.lower(), dialect.lower())
        qualified_name = cur_node.sql(dialect=sg_d).split("(")[0].strip().lower()
        if qualified_name and not any(ch in qualified_name for ch in " ,;:"):
            return qualified_name

    if isinstance(func, (exp.Anonymous, getattr(exp, "AnonymousAggFunc", exp.Anonymous))):
        return str(func.this).strip().lower()
    if dialect == "sqlite" and isinstance(func, exp.Greatest):
        return "max"
    if dialect == "sqlite" and isinstance(func, exp.Least):
        return "min"
    if dialect == "oracle" and isinstance(func, exp.VariancePop):
        return "var_pop"
    if dialect in ("postgres", "postgresql") and isinstance(func, exp.Hex):
        return "to_hex"

    sn = (
        func.sql_name().lower()
        if hasattr(func, "sql_name") and func.sql_name()
        else func.key.lower()
    )
    if dialect == "sqlite":
        if sn in _SQLGLOT_KEY_TO_SQLITE:
            return _SQLGLOT_KEY_TO_SQLITE[sn]
        if func.key.lower() in _SQLGLOT_KEY_TO_SQLITE:
            return _SQLGLOT_KEY_TO_SQLITE[func.key.lower()]
        try:
            native_sql = func.sql(dialect="sqlite").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native sqlite function name: %s", exc)
    elif dialect == "postgres":
        if sn in _SQLGLOT_KEY_TO_POSTGRES:
            return _SQLGLOT_KEY_TO_POSTGRES[sn]
        if func.key.lower() in _SQLGLOT_KEY_TO_POSTGRES:
            return _SQLGLOT_KEY_TO_POSTGRES[func.key.lower()]
        try:
            native_sql = func.sql(dialect="postgres").split("(")[0].split("[")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native postgres function name: %s", exc)
    elif dialect == "oracle":
        try:
            native_sql = func.sql(dialect="oracle").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native oracle function name: %s", exc)
    elif dialect in ("mysql", "mariadb"):
        try:
            native_sql = func.sql(dialect="mysql").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native mysql function name: %s", exc)
    elif dialect in ("clickhouse", "ch"):
        try:
            native_sql = func.sql(dialect="clickhouse").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native clickhouse function name: %s", exc)
    elif dialect == "duckdb":
        try:
            native_sql = func.sql(dialect="duckdb").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native duckdb function name: %s", exc)

    return sn


def _validate_functions(
    ast: Expr,
    dialect: str = "sqlite",
    schema_snapshot: SchemaSnapshot | None = None,
    pinned_functions: set[str] | None = None,
) -> tuple[list[str], bool, bool]:
    """Check function calls against allowed, denied, and user-defined functions (D-79, D-124).

    Returns:
        (findings, has_denied, has_user_defined)
    """
    allowed, denied = _load_function_lists(dialect)
    if dialect == "sqlite":
        allowed = allowed | SQLITE_PRAGMA_TABLES
    findings: list[str] = []
    has_denied = False
    has_user_defined = False

    snapshot_routines = (
        {r.name.lower() for r in schema_snapshot.routines} if schema_snapshot is not None else set()
    )
    pinned_lower = {p.lower() for p in (pinned_functions or set())}

    for func in ast.find_all(exp.Anonymous, exp.Func):
        if isinstance(func, _SKIP_FUNC_NODES):
            continue
        # SQLGlot models the unquoted array quantifier as an anonymous function.
        if (
            dialect == "postgres"
            and isinstance(func, exp.Anonymous)
            and isinstance(func.this, str)
            and func.this.casefold() in {"all", "any", "some"}
            and isinstance(func.parent, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE))
            and func.parent.expression is func
            and len(func.expressions) == 1
        ):
            continue
        if (
            dialect in ("mysql", "mariadb")
            and isinstance(func, exp.Anonymous)
            and isinstance(func.this, str)
            and func.this.casefold() == "values"
            and func.find_ancestor(exp.OnConflict) is not None
        ):
            continue
        if (
            dialect == "oracle"
            and isinstance(func, exp.Anonymous)
            and isinstance(func.this, str)
            and func.this.casefold() in {"varchar2", "nvarchar2", "varchar", "char", "nchar", "number", "raw", "clob", "nclob"}
        ):
            continue
        func_name = _extract_function_name(func, dialect=dialect)
        if not func_name:
            continue
        low_name = func_name.lower()
        qualifier, _, base_name = low_name.rpartition(".")
        if base_name in denied or any(low_name.startswith(f"{d}.") for d in denied):
            findings.append(f"Explicitly denied function called: {func_name}")
            has_denied = True
            continue
        if dialect == "postgres" and qualifier == "pg_catalog" and base_name in allowed:
            continue
        is_known_routine = base_name in snapshot_routines or low_name in snapshot_routines
        if dialect == "oracle" and qualifier in snapshot_routines:
            is_known_routine = True
        if is_known_routine:
            if low_name in pinned_lower:
                findings.append(f"Pinned user-defined function called: {func_name} (D-124)")
            else:
                findings.append(f"User-defined function called: {func_name} (D-124)")
                has_user_defined = True
        elif allowed and (low_name not in allowed and (qualifier or base_name not in allowed)):
            findings.append(f"Function not in allow-list: {func_name}")
            has_denied = True

    return findings, has_denied, has_user_defined


def _classify_mutation_risk(  # noqa: PLR0911, PLR0912, PLR0913, PLR0917
    kind: StatementKind,
    ast: Expr,
    raw_sql: str,
    target_table: str | None,
    schema_snapshot: SchemaSnapshot | None,
    findings: list[str],
) -> tuple[RiskClass, dict[str, Any] | None]:
    upper_sql = raw_sql.upper()
    if any(node is not ast for node in ast.find_all(exp.Insert, exp.Update, exp.Delete, exp.Merge)):
        findings.append("Multiple mutation scopes detected (broad write)")
        return "broad_write", None
    if "MERGE" in upper_sql or isinstance(ast, exp.Merge):
        findings.append("MERGE statement detected (broad write)")
        return "broad_write", None
    if "REFRESH MATERIALIZED VIEW" in upper_sql or "REFRESH" in upper_sql:
        findings.append("REFRESH MATERIALIZED VIEW detected (broad write)")
        return "broad_write", None

    # Check active triggers firing on target table (D-121)
    target_triggers = (
        [
            tr
            for tr in schema_snapshot.triggers
            if tr.table_name.lower() == target_table.lower()
            and (not tr.events or kind in tr.events)
        ]
        if (target_table and schema_snapshot)
        else []
    )
    has_trg = bool(target_triggers)

    # Check foreign key cascades (D-121)
    if target_table and schema_snapshot:
        cascading_deps: set[str] = set()
        for tbl in schema_snapshot.tables:
            for c in tbl.constraints:
                if (
                    c.type == "foreign_key"
                    and c.referenced_table
                    and c.referenced_table.lower() == target_table.lower()
                ):
                    on_del = (c.on_delete or "").upper()
                    on_upd = (c.on_update or "").upper()
                    if (kind == "delete" and on_del in ("CASCADE", "SET NULL", "SET DEFAULT")) or (
                        kind == "update" and on_upd in ("CASCADE", "SET NULL", "SET DEFAULT")
                    ):
                        cascading_deps.add(tbl.name)
        if cascading_deps:
            deps_str = ", ".join(sorted(cascading_deps))
            findings.append(f"cascade_effects:[{deps_str}]")

    if kind == "insert":
        if list(ast.find_all(exp.Select)):
            findings.append("INSERT ... SELECT detected (broad write)")
            return "broad_write", None
        ast_sql = ast.sql().upper()
        if (
            list(ast.find_all(exp.OnConflict))
            or "ON CONFLICT" in ast_sql
            or "REPLACE" in ast_sql
            or "ON CONFLICT" in upper_sql
        ):
            findings.append("Upsert or REPLACE detected (broad write)")
            return "broad_write", None
        if has_trg:
            tr_names = ", ".join(t.name for t in target_triggers)
            findings.append(
                f"trigger_side_effects:[{tr_names}]: Target '{target_table}' has triggers (D-121)"
            )
            return "broad_write", None
        return "bounded_write", {"type": "insert_values", "target": target_table}

    # update or delete
    if isinstance(ast.this, exp.Table) and ast.this.args.get("joins"):
        findings.append("Joined mutation target detected (broad write)")
        return "broad_write", None
    if kind == "update" and bool(ast.args.get("from_")):
        findings.append("UPDATE ... FROM detected (broad write)")
        return "broad_write", None
    if kind == "delete" and bool(ast.args.get("using")):
        findings.append("DELETE ... USING detected (broad write)")
        return "broad_write", None
    if (
        isinstance(ast.this, exp.Table)
        and target_table
        and ast.this.name.casefold() != target_table.casefold()
    ):
        findings.append("Mutation target resolved indirectly (broad write)")
        return "broad_write", None

    if not target_table or has_trg:
        if has_trg:
            tr_names = ", ".join(t.name for t in target_triggers)
            findings.append(
                f"trigger_side_effects:[{tr_names}]: Target '{target_table}' has triggers (D-121)"
            )
        return "broad_write", None

    bounded, evidence, proof_findings = _check_d80_bounded_proof(ast, target_table, schema_snapshot)
    findings.extend(proof_findings)
    return ("bounded_write" if bounded else "broad_write"), evidence


def _classify_ddl_risk(ast: Expr, raw_sql: str) -> RiskClass:
    upper = raw_sql.strip().upper()
    if isinstance(ast, exp.Drop) or upper.startswith("DROP "):
        return "destructive_structural"
    if isinstance(ast, exp.TruncateTable) or "TRUNCATE" in upper:
        return "destructive_structural"
    if isinstance(ast, exp.Alter) and any(w in upper for w in ("DROP", "MODIFY", "TYPE")):
        return "destructive_structural"
    return "structural"


def _classify_select_risk(ast: Expr, raw_sql: str, findings: list[str]) -> RiskClass:  # noqa: PLR0911
    upper = raw_sql.upper()
    if upper.startswith("EXPLAIN") and re.search(r"\bANALY[ZS]E\b", upper):
        if any(term in upper for term in ("DROP", "TRUNCATE", "ALTER", "CREATE")):
            findings.append("EXPLAIN ANALYZE on DDL is prohibited (D-126)")
            return "unknown"
        if any(term in upper for term in ("CALL", "DO", "EXEC")):
            findings.append("EXPLAIN ANALYZE on programmable statements is prohibited (D-126)")
            return "unknown"
        if any(term in upper for term in ("DELETE", "UPDATE", "INSERT", "MERGE")):
            findings.append("EXPLAIN ANALYZE on mutating statement executes real mutations (D-126)")
            return "broad_write"
        findings.append("EXPLAIN ANALYZE on SELECT runs in read-only transaction (D-126)")
        return "read"
    if upper.startswith("EXPLAIN"):
        return "read"
    unquoted_lock_upper = re.sub(
        r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"|--[^\n]*|/\*[\s\S]*?\*/",
        " ",
        raw_sql,
    ).upper()
    if ast.find(exp.Lock) or re.search(
        r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(?:KEY\s+)?SHARE\b", unquoted_lock_upper
    ):
        findings.append("Locking SELECT clause (FOR UPDATE / FOR SHARE)")
        return "broad_write"
    if list(ast.find_all(exp.Into)):
        findings.append("SELECT INTO clause detected")
        return "broad_write"
    if list(ast.find_all(exp.Insert, exp.Update, exp.Delete)):
        findings.append("Data-modifying CTE or subquery detected inside SELECT")
        return "broad_write"
    return "read"


@dataclass(frozen=True)
class _AnalysisContext:
    kind: StatementKind
    ast: Expr
    raw_sql: str
    target_table: str | None
    schema_snapshot: SchemaSnapshot | None
    has_denied_func: bool
    has_user_defined: bool = False


def _determine_risk_class(
    ctx: _AnalysisContext,
    findings: list[str],
) -> tuple[RiskClass, dict[str, Any] | None]:
    """Determine the deterministic risk class per D-78, D-80, and D-121."""
    if ctx.has_denied_func or ctx.kind == "dynamic_or_unknown":
        return "unknown", None
    if (
        ctx.has_user_defined
        and isinstance(ctx.ast, exp.Create)
        and ctx.ast.kind == "DOMAIN"
    ):
        findings.append("A domain constraint can run the referenced routine during a later write")
        return "unknown", None
    if ctx.kind == "transaction_control":
        findings.append("Transaction control statement proposed (INV-04)")
        return "unknown", None
    if ctx.kind in ("session_set", "programmable_definition", "programmable_execution"):
        kind_map: dict[StatementKind, RiskClass] = {
            "session_set": "privileged",
            "programmable_definition": "programmable_definition",
            "programmable_execution": "programmable_execution",
        }
        return kind_map[ctx.kind], None
    if ctx.kind == "administrative":
        match = re.match(r"PRAGMA\s+([A-Za-z0-9_]+)", ctx.raw_sql, re.IGNORECASE)
        is_ro = bool(match and match.group(1).lower() in _SQLITE_READONLY_PRAGMAS)
        return ("read" if is_ro else "privileged"), None
    if ctx.kind in ("insert", "update", "delete"):
        return _classify_mutation_risk(
            ctx.kind, ctx.ast, ctx.raw_sql, ctx.target_table, ctx.schema_snapshot, findings
        )
    risk: RiskClass = (
        _classify_select_risk(ctx.ast, ctx.raw_sql, findings)
        if ctx.kind == "select"
        else (_classify_ddl_risk(ctx.ast, ctx.raw_sql) if ctx.kind == "ddl" else "unknown")
    )
    if risk == "read" and ctx.has_user_defined:
        risk = "programmable_execution"
    return risk, None


@dataclass(frozen=True)
class _ProceduralOutcome:
    language: str | None
    source_hash: str | None
    risk_class: RiskClass
    confidence: Literal["full", "outline", "opaque"]
    observability: Literal["observed", "unobserved"]
    preview_safe: bool
    targets: list[ResolvedTarget]
    read_res: list[str]
    write_res: list[str]


def _process_procedural_constructs(  # noqa: PLR0913, PLR0917
    raw_sql: str,
    dialect: str,
    allow_dynamic_sql: bool,
    initial_risk: RiskClass,
    initial_targets: list[ResolvedTarget],
    initial_read: list[str],
    initial_write: list[str],
    findings: list[str],
) -> _ProceduralOutcome:
    source_hash = compute_sha256(raw_sql)
    outline = OutlineAnalyzer().analyze(
        raw_sql, dialect=dialect, allow_dynamic_sql=allow_dynamic_sql
    )

    risk_class = initial_risk
    confidence = outline.analysis_confidence
    observability: Literal["observed", "unobserved"] = "observed"
    preview_safe = True
    targets = list(initial_targets)
    read_res = list(initial_read)
    write_res = list(initial_write)
    language = outline.language if outline.language != "unknown" else None

    if outline.name:
        targets.append(ResolvedTarget(name=outline.name, kind=outline.kind))
    if outline.trigger_table:
        read_res = sorted(set(read_res).union([outline.trigger_table]))
    if outline.target_tables:
        write_res = sorted(set(write_res).union(outline.target_tables))

    if dialect == "oracle":
        observability = "unobserved"
        preview_safe = False
        if (
            outline.kind in ("procedure", "function", "package")
            and outline.security_definer
        ):
            risk_class = "privileged"
            findings.append(
                "Unit lacks AUTHID CURRENT_USER; runs with owner's rights "
                "(class Privileged per D-133)"
            )
        if "commits_independently" in outline.findings:
            findings.append("this unit commits independently and UNSQL cannot roll it back")

    if outline.denied_construct_hits or outline.transaction_control_hits:
        all_hits = outline.denied_construct_hits + outline.transaction_control_hits
        has_dyn = any("dynamic_sql" in h.lower() for h in all_hits)
        if has_dyn and allow_dynamic_sql and dialect in ("postgres", "postgresql", "pg"):
            findings.append("dynamic SQL: effects cannot be known before running")
            confidence = "outline"
            observability = "unobserved"
            preview_safe = True
        else:
            for hit in all_hits:
                findings.append(f"Denied construct detected: {hit}")
            risk_class = "unknown"
            confidence = "opaque"
            observability = "unobserved"
            preview_safe = False

    return _ProceduralOutcome(
        language=language,
        source_hash=source_hash,
        risk_class=risk_class,
        confidence=confidence,
        observability=observability,
        preview_safe=preview_safe,
        targets=targets,
        read_res=read_res,
        write_res=write_res,
    )


def analyze_statement(  # noqa: PLR0912, PLR0913, PLR0915
    statement: ParsedStatement,
    *,
    parameters: dict[str, Any] | None = None,
    step_id: str | None = None,
    schema_snapshot: SchemaSnapshot | None = None,
    dialect: str = "sqlite",
    pinned_functions: set[str] | None = None,
    allow_dynamic_sql: bool = False,
) -> AnalyzedStatement:
    """Perform deterministic semantic, resource, and security analysis on a ParsedStatement.

    Fulfills D-20, D-76, D-78, D-79, D-80, D-83, D-119, D-120, D-121, D-124, D-125, D-126, INV-04.
    """
    ast = statement.ast
    raw_sql = statement.raw_sql

    eff_dialect = statement.dialect if statement.dialect else dialect
    if eff_dialect.lower() == "db2":
        from unsql.sql.db2_analyzer import analyze_db2_statement  # noqa: PLC0415  # Avoid circular import with db2_analyzer

        return analyze_db2_statement(
            statement,
            schema_snapshot=schema_snapshot,
            parameters=parameters,
            step_id=step_id,
        )

    if (
        eff_dialect == "postgres"
        and isinstance(ast, exp.Command)
        and str(ast.this).upper() == "EXPLAIN"
        and isinstance(ast.expression, exp.Literal)
    ):
        body = str(ast.expression.this)
        inner_sql = re.sub(
            r"^\s*(?:\([^()]*\)\s*|(?:(?:ANALY[ZS]E|VERBOSE)\s+)*)",
            "",
            body,
            count=1,
            flags=re.IGNORECASE,
        )
        ast = parse_statement(inner_sql, dialect=eff_dialect).ast
        raw_sql = f"EXPLAIN {body}"
        kind: StatementKind = "select"
    elif (
        eff_dialect == "access"
        and isinstance(ast, exp.Command)
        and str(ast.this).strip().upper().startswith("TRANSFORM")
    ):
        m = re.search(r"\bSELECT\b(.+?)\bPIVOT\b", str(ast.this), re.IGNORECASE | re.DOTALL)
        if m:
            inner_select = "SELECT " + m.group(1)
            ast = parse_statement(inner_select, dialect=eff_dialect).ast
        kind: StatementKind = "select"
    elif (
        eff_dialect == "access"
        and isinstance(ast, exp.Command)
        and str(ast.this).strip().upper().startswith("PARAMETERS")
    ):
        body = str(ast.this)
        pm = re.search(r";\s*(SELECT|TRANSFORM|INSERT|UPDATE|DELETE)\b(.+)", body, re.IGNORECASE | re.DOTALL)
        if pm:
            query_type = pm.group(1).upper()
            inner_query = pm.group(1) + pm.group(2)
            if query_type == "TRANSFORM":
                tm = re.search(r"\bSELECT\b(.+?)\bPIVOT\b", inner_query, re.IGNORECASE | re.DOTALL)
                if tm:
                    ast = parse_statement("SELECT " + tm.group(1), dialect=eff_dialect).ast
                kind: StatementKind = "select"
            else:
                parsed_inner = parse_statement(inner_query, dialect=eff_dialect).ast
                ast = parsed_inner
                kind = _classify_statement(ast, inner_query)
        else:
            kind = "select"
    else:
        kind = _classify_statement(ast, raw_sql)
    if kind in {"update", "delete"} and isinstance(where := ast.args.get("where"), exp.Where):
        predicate = where.this.unnest()
        if isinstance(predicate, exp.EQ) and (
            isinstance(predicate.left.unnest(), exp.Null)
            or isinstance(predicate.right.unnest(), exp.Null)
        ):
            raise ValidationError(
                "A WHERE equality comparison with NULL matches no rows. Use IS NULL to match NULLs.",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
    read_res, write_res, targets = _extract_resources(ast, kind, dialect=eff_dialect)
    target_table = write_res[0] if write_res else None
    func_findings, has_denied_func, has_user_defined = _validate_functions(
        ast,
        dialect=eff_dialect,
        schema_snapshot=schema_snapshot,
        pinned_functions=pinned_functions,
    )
    findings: list[str] = list(func_findings)

    ctx = _AnalysisContext(
        kind=kind,
        ast=ast,
        raw_sql=raw_sql,
        target_table=target_table,
        schema_snapshot=schema_snapshot,
        has_denied_func=has_denied_func,
        has_user_defined=has_user_defined,
    )
    risk_class, scope_evidence = _determine_risk_class(ctx, findings)

    if risk_class == "unknown":
        confidence: Literal["full", "outline", "opaque"] = "opaque"
    elif risk_class in ("programmable_definition", "programmable_execution"):
        confidence = "outline"
    else:
        confidence = "full"

    preview_safe = risk_class in ("read", "bounded_write", "broad_write", "programmable_execution")
    observability: Literal["observed", "unobserved"] = (
        "unobserved" if risk_class in ("unknown", "privileged") else "observed"
    )

    language: str | None = None
    source_hash: str | None = None

    # Wire OutlineAnalyzer for programmable definitions or executions (D-119, D-120, D-125)
    raw_no_strings = re.sub(r"'(?:\\.|''|[^'])*'", "''", raw_sql)
    is_procedural = kind in ("programmable_definition", "programmable_execution") or bool(
        re.search(
            r"\bCREATE\s+(?:DEFINER\s*=\s*(?:CURRENT_USER|`[^`]+`|'[^']+'|\S+)\s+)?(?:OR\s+(?:REPLACE|ALTER)\s+)?(?:TRIGGER|FUNCTION|PROCEDURE|PACKAGE)\b",
            raw_no_strings,
            re.IGNORECASE,
        )
    )
    if is_procedural:
        outcome = _process_procedural_constructs(
            raw_sql=raw_sql,
            dialect=eff_dialect,
            allow_dynamic_sql=allow_dynamic_sql,
            initial_risk=risk_class,
            initial_targets=targets,
            initial_read=read_res,
            initial_write=write_res,
            findings=findings,
        )
        language = outcome.language
        source_hash = outcome.source_hash
        risk_class = outcome.risk_class
        confidence = outcome.confidence
        observability = outcome.observability
        preview_safe = outcome.preview_safe
        targets = outcome.targets
        read_res = outcome.read_res
        write_res = outcome.write_res

    if eff_dialect == "postgres" and kind in {"ddl", "programmable_definition"}:
        if postgres_security_definer(raw_sql):
            findings.append("PostgreSQL SECURITY DEFINER is disabled by default (D-123)")
            risk_class = "privileged"
            confidence = "outline"
            observability = "unobserved"
            preview_safe = False

    # Non-transactional DDL operations (D-126)
    if "CONCURRENTLY" in raw_sql.upper() or raw_sql.strip().upper().startswith("VACUUM"):
        preview_safe = False

    # MySQL and MariaDB safety constraints (D-104, D-120)
    if eff_dialect.lower() in ("mysql", "mariadb"):
        raw_upper = _strip_literals_and_comments(raw_sql).upper()
        denied_mysql_constructs = (
            "INTO OUTFILE",
            "INTO DUMPFILE",
            "LOAD DATA INFILE",
            "LOAD DATA LOCAL INFILE",
            "INSTALL PLUGIN",
            "UNINSTALL PLUGIN",
            "SHUTDOWN",
            "RESET MASTER",
            "RESET SLAVE",
            "CHANGE MASTER TO",
            "PURGE BINARY LOGS",
        )
        for dc in denied_mysql_constructs:
            if dc in raw_upper:
                findings.append(f"Denied MySQL construct detected: {dc.lower()}")
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

        if risk_class in ("structural", "destructive_structural") or kind in (
            "create_table",
            "drop_table",
            "alter_table",
            "create_index",
            "drop_index",
            "truncate",
            "create_view",
            "drop_view",
        ):
            preview_safe = False
            findings.append(
                "MySQL/MariaDB DDL triggers implicit commit and is not preview safe (D-104)"
            )

    # Microsoft SQL Server (T-SQL) safety constraints (Packet 20.5, D-120, D-165)
    if eff_dialect.lower() in ("mssql", "sqlserver", "tsql"):
        raw_upper = raw_sql.upper()
        # 1. Client batch separator GO
        if re.search(r"^\s*GO\b|\bGO\s*;?$|\bGO\s*$", raw_sql, re.IGNORECASE | re.MULTILINE):
            findings.append(
                "Client batch separator 'GO' is not permitted inside statements (D-120)"
            )
            risk_class = "unknown"
            confidence = "opaque"
            observability = "unobserved"
            preview_safe = False

        # 2. Denied T-SQL constructs
        denied_tsql_constructs = (
            "XP_CMDSHELL",
            "OPENROWSET",
            "OPENQUERY",
            "OPENDATASOURCE",
            "BULK INSERT",
            "SP_CONFIGURE",
            "RECONFIGURE",
            "SP_EXECUTESQL",
            "SHUTDOWN",
            "CHECKPOINT",
        )
        for dc in denied_tsql_constructs:
            if dc in raw_upper:
                findings.append(f"Denied T-SQL construct detected: {dc.lower()} (D-120)")
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

        # 3. USE statement
        if re.search(r"^\s*USE\s+", raw_sql, re.IGNORECASE):
            findings.append("Database context switching 'USE' is denied (D-120)")
            risk_class = "unknown"
            confidence = "opaque"
            observability = "unobserved"
            preview_safe = False

        # 4. EXEC / EXECUTE of string or dynamic sql
        if re.search(r"^\s*EXEC(?:UTE)?\s*\(", raw_sql, re.IGNORECASE) or re.search(
            r"^\s*EXEC(?:UTE)?\s+['\"]", raw_sql, re.IGNORECASE
        ):
            findings.append("Dynamic execution of string via EXEC/EXECUTE is denied (D-120)")
            risk_class = "unknown"
            confidence = "opaque"
            observability = "unobserved"
            preview_safe = False

        # 5. Linked-server four-part names (e.g. server.db.schema.table)
        for t in statement.ast.find_all(exp.Table):
            raw_t = t.sql()
            parts = [p for p in raw_t.split(".") if p.strip()]
            if len(parts) >= _MAX_LINKED_SERVER_PARTS:
                findings.append(
                    f"Linked-server four-part object reference is denied: {raw_t} (D-120)"
                )
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

    # ClickHouse safety constraints (Packet 22.5, D-104, D-165)
    if eff_dialect.lower() in ("clickhouse", "ch"):
        raw_upper = raw_sql.upper()
        # 1. Denied ClickHouse table functions and constructs
        denied_ch_constructs = (
            "FILE(",
            "URL(",
            "S3(",
            "REMOTE(",
            "REMOTE_SECURE(",
            "REMOTESECURE(",
            "MYSQL(",
            "POSTGRESQL(",
            "ODBC(",
            "JDBC(",
            "HDFS(",
            "EXECUTABLE(",
            "INPUT(",
            "INSERT INTO FUNCTION",
            "SYSTEM ",
            "KILL QUERY",
            "KILL MUTATION",
            "ATTACH ",
            "DETACH ",
            "DROP DATABASE",
            "EXCHANGE TABLES",
            "GRANT ",
            "REVOKE ",
        )
        for dc in denied_ch_constructs:
            if dc in raw_upper:
                findings.append(
                    f"Denied ClickHouse construct detected: {dc.strip().lower()} (D-165)"
                )
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

        # 2. ClickHouse DDL and mutations are never preview safe (D-104, D-165)
        if risk_class in (
            "structural",
            "destructive_structural",
            "destructive_data",
            "data_mutation",
        ) or kind in (
            "create_table",
            "drop_table",
            "alter_table",
            "create_index",
            "drop_index",
            "truncate",
            "create_view",
            "drop_view",
            "insert",
            "update",
            "delete",
        ):
            preview_safe = False
            findings.append(
                "ClickHouse does not support transactional rollback; "
                "statement is not preview safe (D-104, D-165)"
            )

    # DuckDB safety constraints (Packet 24.5, D-165, D-167)
    if eff_dialect.lower() == "duckdb":
        raw_upper = raw_sql.upper()
        # 1. Denied DuckDB commands, table functions, and administrative constructs
        denied_duckdb_constructs = (
            "ATTACH ",
            "DETACH ",
            "INSTALL ",
            "LOAD ",
            "COPY ",
            "EXPORT DATABASE",
            "IMPORT DATABASE",
            "PRAGMA ",
            "CHECKPOINT",
            "READ_CSV(",
            "READ_CSV_AUTO(",
            "READ_PARQUET(",
            "READ_JSON(",
            "READ_JSON_AUTO(",
            "READ_NDJSON(",
            "READ_NDJSON_AUTO(",
            "READ_TEXT(",
            "READ_BLOB(",
            "GLOB(",
            "SCAN_CSV(",
            "SCAN_PARQUET(",
            "PARQUET_SCAN(",
            "SNIFF_CSV(",
            "SQLITE_SCAN(",
            "POSTGRES_SCAN(",
            "MYSQL_SCAN(",
        )
        for dc in denied_duckdb_constructs:
            if dc in raw_upper:
                findings.append(f"Denied DuckDB construct detected: {dc.strip().lower()} (D-165)")
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

        # 2. Denied DuckDB bare file paths in query
        for bare in ("FROM '", 'FROM "', "JOIN '", 'JOIN "'):
            if bare in raw_upper:
                findings.append(
                    f"Denied DuckDB bare file path in query: {bare.strip().lower()} (D-165)"
                )
                risk_class = "unknown"
                confidence = "opaque"
                observability = "unobserved"
                preview_safe = False

    param_digest = compute_parameter_digest(parameters)
    action_fp = compute_action_fingerprint(
        statement_fingerprint=statement.statement_fingerprint,
        parameter_digest=param_digest,
        write_resources=write_res,
    )

    assigned_step_id = step_id or StepID.generate().value

    return AnalyzedStatement(
        step_id=assigned_step_id,
        parsed_kind=kind,
        statement_fingerprint=statement.statement_fingerprint,
        parameter_digest=param_digest,
        action_fingerprint=action_fp,
        resolved_targets=targets,
        read_resources=read_res,
        write_resources=write_res,
        risk_class=risk_class,
        analysis_confidence=confidence,
        effect_observability=observability,
        preview_rollback_safe=preview_safe,
        validation_findings=findings,
        scope_evidence=scope_evidence,
        language=language,
        source_hash=source_hash,
    )
