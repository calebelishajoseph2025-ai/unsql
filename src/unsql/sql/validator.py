"""Schema validation and drift verification for SQL proposals and analyses.

Enforces D-75, D-76, D-92, and INV-05.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.expressions import Expr
from sqlglot.optimizer.scope import Scope, find_all_in_scope, traverse_scope

from unsql.domain.contracts import (
    AnalyzedStatement,
    SchemaSnapshot,
    TableMetadata,
    ViewMetadata,
)
from unsql.domain.errors import AnalysisError, ErrorCode
from unsql.sql.analyzer import SQLITE_PRAGMA_TABLES
from unsql.sql.parser import ParsedStatement, parse_statement

STANDARD_PSEUDOCOLUMNS = {
    "rownum",
    "rowid",
    "level",
    "connect_by_isleaf",
    "connect_by_iscycle",
    "sys_connect_by_path",
    "ctid",
    "xmin",
    "xmax",
    "oid",
    "tableoid",
    "current_date",
    "current_time",
    "current_timestamp",
    "uid",
    "user",
    "ora_rowscn",
    "current_role",
    "current_user",
    "session_user",
    "localtime",
    "localtimestamp",
    "current_catalog",
    "current_schema",
}


@dataclass(frozen=True)
class SchemaValidationResult:
    """Outcome of validating statement resources and columns against SchemaSnapshot."""

    is_valid: bool
    findings: list[str] = field(default_factory=list)
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: list[str] = field(default_factory=list)
    ambiguous_columns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SchemaDriftValidation:
    """Result of checking proposal-time schema against current execution-time schema."""

    drift_detected: bool
    base_fingerprint: str
    current_fingerprint: str
    affected_targets: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)


def _get_ast(statement: ParsedStatement | str) -> Expr:
    if isinstance(statement, str):
        return parse_statement(statement).ast
    return statement.ast


def _get_cte_names(ast: Expr) -> set[str]:
    return {cte.alias_or_name.strip().lower() for cte in ast.find_all(exp.CTE) if cte.alias_or_name}


def _extract_resources(statement: AnalyzedStatement | ParsedStatement | str) -> list[str]:
    if isinstance(statement, AnalyzedStatement):
        res: set[str] = set(statement.read_resources) | set(statement.write_resources)
        for t in statement.resolved_targets:
            res.add(t.name)
        return sorted(res)

    ast = _get_ast(statement)
    cte_names = _get_cte_names(ast)
    tables: set[str] = set()
    for tbl in ast.find_all(exp.Table):
        db = str(tbl.db).strip("\"'`[]").lower() if tbl.db else ""
        name = tbl.name or (str(tbl.this) if tbl.this else "")
        cleaned = name.strip("\"'`[]").lower()
        if hasattr(tbl.this, "args") and tbl.this.args.get("temporary"):
            sql_rep = tbl.sql(dialect="tsql")
            if sql_rep.startswith("##") and not cleaned.startswith("##"):
                cleaned = f"##{cleaned}"
            elif sql_rep.startswith("#") and not cleaned.startswith("#"):
                cleaned = f"#{cleaned}"
        full_name = f"{db}.{cleaned}".strip(".") if db else cleaned
        if full_name and is_system_catalog_object(full_name):
            continue
        if cleaned and cleaned not in cte_names:
            tables.add(cleaned)
    return sorted(tables)


def is_system_catalog_object(name: str) -> bool:
    """Check if the given object name is a standard system view, catalog table, or virtual table across dialects."""
    if not name:
        return False
    low = name.lower().strip().strip("\"'[]`")
    parts = low.split(".")
    base = parts[-1].strip("\"'[]`")
    schema_or_pkg = parts[0].strip("\"'[]`")

    system_schemas = {
        "information_schema",
        "pg_catalog",
        "sys",
        "system",
        "syscat",
        "sysibm",
        "sysibmadm",
        "sysstat",
        "mysql",
        "performance_schema",
        "snowflake",
        "account_usage",
    }
    if low in system_schemas or base in system_schemas or schema_or_pkg in system_schemas:
        return True

    catalog_names = {
        "dual",
        "dummy",
        "sysdummy1",
        "sqlite_master",
        "sqlite_schema",
        "sqlite_temp_master",
        "sqlite_sequence",
        "session_privs",
        "session_roles",
        "product_component_version",
    }
    if low in catalog_names or base in catalog_names or low in SQLITE_PRAGMA_TABLES:
        return True

    catalog_prefixes = (
        "information_schema.",
        "pg_catalog.",
        "sys.",
        "system.",
        "syscat.",
        "sysibm.",
        "sysibmadm.",
        "sysstat.",
        "mysql.",
        "performance_schema.",
        "snowflake.",
        "account_usage.",
    )
    if low.startswith(catalog_prefixes):
        return True

    if low.startswith("pg_") or base.startswith("pg_"):
        return True
    if low.startswith("sqlite_") or base.startswith("sqlite_"):
        return True
    return low.startswith(("user_", "all_", "dba_", "v$", "gv$")) or base.startswith(
        ("user_", "all_", "dba_", "v$", "gv$")
    )


def _find_table_or_view(
    name: str,
    snapshot: SchemaSnapshot,
) -> TableMetadata | ViewMetadata | None:
    low = name.lower()
    for t in snapshot.tables:
        if t.name.lower() == low:
            return t
    for v in snapshot.views:
        if v.name.lower() == low:
            return v
    return None


def _validate_ddl_columns(
    ast: Expr,
    referenced_tables: list[str],
    snapshot: SchemaSnapshot,
    cte_names: set[str],
) -> tuple[list[str], list[str], list[str]]:
    """Validate column references against snapshot tables and views."""
    missing_cols: list[str] = []
    ambiguous_cols: list[str] = []
    findings: list[str] = []

    # Map available tables to their column names
    known_objects: dict[str, set[str]] = {}
    for t_name in referenced_tables:
        obj = _find_table_or_view(t_name, snapshot)
        if obj is not None:
            known_objects[t_name.lower()] = {c.name.lower() for c in obj.columns}

    select_aliases: set[str] = {
        alias_node.alias.strip("\"'`[]").lower()
        for alias_node in ast.find_all(exp.Alias)
        if alias_node.alias
    }
    created_cols: set[str] = {
        col_def.name.strip("\"'`[]").lower()
        for col_def in ast.find_all(exp.ColumnDef)
        if col_def.name
    }
    table_aliases: dict[str, str] = {
        tbl_node.alias.strip("\"'`[]").lower(): tbl_node.name.strip("\"'`[]").lower()
        for tbl_node in ast.find_all(exp.Table)
        if tbl_node.alias and tbl_node.name
    }

    # Extract all output column names exported by CTE definitions in the query
    cte_output_cols: set[str] = set()
    for cte_node in ast.find_all(exp.CTE):
        if getattr(cte_node, "alias_column_names", None):
            for col in cte_node.alias_column_names:
                cte_output_cols.add(str(col).strip("\"'`[]").lower())
        if isinstance(cte_node.this, exp.Select):
            for col in getattr(cte_node.this, "named_selects", []):
                cte_output_cols.add(str(col).strip("\"'`[]").lower())
        ret_node = cte_node.this.args.get("returning") if cte_node.this is not None else None
        if ret_node is not None:
            for rex in getattr(ret_node, "expressions", None) or []:
                r_nm = getattr(rex, "alias_or_name", "") or ""
                if r_nm:
                    cte_output_cols.add(r_nm.strip("\"'`[]").lower())

    # Inspect all Column AST nodes
    for col_node in ast.find_all(exp.Column):
        col_name = col_node.name.strip("\"'`[]").lower()
        tbl_qualifier = col_node.table.strip("\"'`[]").lower() if col_node.table else ""
        if (
            not tbl_qualifier
            and isinstance(col_node.parent, exp.Schema)
            and isinstance(col_node.parent.this, exp.Table)
            and col_node.parent.this.name
        ):
            tbl_qualifier = col_node.parent.this.name.strip("\"'`[]").lower()
        resolved_qualifier = table_aliases.get(tbl_qualifier, tbl_qualifier)

        # Skip CTE columns, trigger pseudorecords (NEW/OLD), DDL column defs, aliases, or wildcards
        if resolved_qualifier and (
            resolved_qualifier in cte_names or resolved_qualifier in ("new", "old")
        ):
            continue
        if (
            col_name in ("*", "")
            or col_name in select_aliases
            or col_name in created_cols
            or col_name in STANDARD_PSEUDOCOLUMNS
            or col_node.find_ancestor(exp.NextValueFor) is not None
            or (
                not tbl_qualifier
                and isinstance(col_node.parent, exp.Anonymous)
                and (col_node.parent.name or "").upper() == "GET_FORMAT"
                and col_name in ("date", "datetime", "time", "timestamp")
            )
            or (
                not tbl_qualifier
                and isinstance(col_node.parent, exp.Func)
                and (col_name in table_aliases or col_name in cte_names or col_name in {
                    (s.alias or "").strip("\"'`[]").lower()
                    for s in ast.find_all(exp.Subquery)
                    if s.alias
                })
            )
        ):
            continue

        if tbl_qualifier:
            # Qualified column: table.column
            if tbl_qualifier in known_objects and col_name not in known_objects[tbl_qualifier]:
                msg = f"Column '{col_name}' does not exist on '{tbl_qualifier}'"
                missing_cols.append(msg)
                findings.append(msg)
        else:
            # Unqualified column
            # 1. If any referenced table is a system catalog (e.g. user_tables, dual, pg_tables),
            # columns may reside on that un-introspected system catalog.
            if any(is_system_catalog_object(t) for t in referenced_tables):
                continue

            # 2. Local SELECT / Subquery scope resolution
            enclosing_select = col_node.find_ancestor(exp.Select)
            if enclosing_select is not None:
                # If joined via USING (col_name), the column is unambiguous by SQL standard
                using_cols = {
                    str(u).strip("\"'`[]").lower()
                    for j in enclosing_select.find_all(exp.Join)
                    for u in (j.args.get("using") or [])
                }
                if col_name in using_cols:
                    continue

                from_tables = {
                    t.name.strip("\"'`[]").lower()
                    for t in enclosing_select.find_all(exp.Table)
                    if t.name and t.find_ancestor(exp.Select) == enclosing_select
                }
                # If selecting from a CTE that exports this column, it is resolved by CTE
                if any(t in cte_names for t in from_tables) and col_name in cte_output_cols:
                    continue

                # Tables present in this direct scope that exist in known_objects
                resolved_direct_tables = {table_aliases.get(t, t) for t in from_tables}
                scoped_matching = [tbl for tbl in resolved_direct_tables if tbl in known_objects and col_name in known_objects[tbl]]
                if len(scoped_matching) == 1:
                    # Disambiguated by local scope!
                    continue

            matching_tables = [tbl for tbl, cols in known_objects.items() if col_name in cols]
            if len(matching_tables) == 0 and known_objects:
                msg = f"Column '{col_name}' not found in any referenced table"
                missing_cols.append(msg)
                findings.append(msg)
            elif len(matching_tables) > 1:
                msg = f"Ambiguous column '{col_name}' matches multiple tables: {matching_tables}"
                ambiguous_cols.append(msg)
                findings.append(msg)

    return missing_cols, ambiguous_cols, findings


def _relation_columns(
    source: exp.Table | Scope,
    snapshot: SchemaSnapshot,
    _seen: set[int] | None = None,
) -> set[str] | None:
    seen = _seen if _seen is not None else set()
    if isinstance(source, Scope):
        src_id = id(source)
        if src_id in seen:
            return None
        seen = seen | {src_id}
        names = list(source.outer_columns or getattr(source.expression, "named_selects", []))
        if isinstance(source.expression, exp.Unnest):
            off_node = source.expression.args.get("offset")
            off_name = (getattr(off_node, "name", "") or "").strip("\"'`[]")
            if off_name and off_name not in names:
                names.append(off_name)
        if (
            not names
            and isinstance(source.expression, exp.Lateral)
            and isinstance(source.expression.this, exp.Subquery)
            and source.expression.this.this is not None
        ):
            names = getattr(source.expression.this.this, "named_selects", [])
        parent = source.expression.parent
        if (
            not source.outer_columns
            and isinstance(parent, exp.SetOperation)
            and isinstance(parent.parent, exp.CTE)
            and parent.this is source.expression
        ):
            names = parent.parent.alias_column_names or names
        if not names:
            return None
        if "*" in names:
            select_node = source.expression
            if isinstance(select_node, exp.Lateral) and isinstance(select_node.this, exp.Subquery):
                select_node = select_node.this.this
            elif isinstance(select_node, exp.Subquery):
                select_node = select_node.this
            if source.outer_columns or not isinstance(select_node, exp.Select):
                return None
            expanded: set[str] = set()
            sources_ci = {k.casefold(): v for k, v in source.sources.items()}
            for proj in getattr(select_node, "expressions", None) or []:
                if isinstance(proj, exp.Star):
                    if not sources_ci:
                        return None
                    for sub_src in sources_ci.values():
                        sub_cols = _relation_columns(sub_src, snapshot, seen)
                        if sub_cols is None:
                            return None
                        expanded.update(sub_cols)
                elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
                    q = proj.table.casefold() if proj.table else ""
                    sub_src = sources_ci.get(q)
                    if sub_src is None:
                        return None
                    sub_cols = _relation_columns(sub_src, snapshot, seen)
                    if sub_cols is None:
                        return None
                    expanded.update(sub_cols)
                else:
                    col_label = getattr(proj, "alias_or_name", "")
                    if not col_label or col_label == "*":
                        return None
                    expanded.add(col_label.casefold())
            return expanded or None
        return {name.casefold() for name in names}
    if not isinstance(source.this, exp.Identifier):
        return None
    src_cf = source.name.casefold()
    anc_cte = source.find_ancestor(exp.CTE)
    while anc_cte is not None:
        if (anc_cte.alias_or_name or "").casefold() == src_cf:
            if anc_cte.alias_column_names:
                return {c.casefold() for c in anc_cte.alias_column_names}
            return None
        anc_cte = anc_cte.find_ancestor(exp.CTE)
    relation = _find_table_or_view(source.name, snapshot)
    return {column.name.casefold() for column in relation.columns} if relation else None


def _resolve_scoped_column(
    column: exp.Column,
    scope: Scope,
    source_maps: dict[int, dict[str, set[str] | None]],
) -> tuple[str | None, bool]:
    name = column.name.casefold()
    qualifier = column.table.casefold()
    current: Scope | None = scope
    while current is not None:
        visible = source_maps.get(id(current), {})
        if qualifier and qualifier in visible:
            columns = visible[qualifier]
            if columns is not None and name not in columns:
                return f"Column '{name}' does not exist on '{qualifier}'", False
            return None, False
        if not qualifier:
            if name in visible and isinstance(column.parent, exp.Func):
                return None, False
            matches = [alias for alias, columns in visible.items() if columns and name in columns]
            if len(matches) > 1:
                return f"Ambiguous column '{name}' matches multiple tables: {matches}", True
            if matches or any(columns is None for columns in visible.values()):
                return None, False
        current = current.parent if current.can_be_correlated else None

    if qualifier:
        return f"Unknown table alias '{qualifier}' in column '{column.sql()}'", False
    if source_maps[id(scope)]:
        return f"Column '{name}' not found in any referenced table", False
    return None, False


def _scoped_column_checks(
    ast: exp.Query | exp.DML, snapshot: SchemaSnapshot
) -> tuple[list[str], list[str], list[str]]:
    """Resolve columns against the relations visible at their point of use."""
    scopes = traverse_scope(ast)
    if isinstance(ast, exp.DML):
        dml_scope = next(
            (scope.parent for scope in scopes if scope.parent and scope.parent.expression is ast),
            None,
        )
        scopes.append(dml_scope or Scope(ast))

    sources_by_scope: dict[int, dict[str, set[str] | None]] = {}
    missing: list[str] = []
    ambiguous: list[str] = []
    for scope in reversed(scopes):
        expression = scope.expression
        if isinstance(expression, exp.DML):
            sources = {
                table.alias_or_name.casefold(): _relation_columns(
                    scope.cte_sources.get(table.name, table), snapshot
                )
                for table in find_all_in_scope(expression, exp.Table)
                if table.alias_or_name
            }
            for subq in find_all_in_scope(expression, exp.Subquery):
                sub_alias = subq.alias
                if sub_alias:
                    inner = subq.this
                    sub_names: list[str] = []
                    if isinstance(inner, exp.SetOperation):
                        sub_names = list(getattr(inner.left, "named_selects", []) or [])
                    elif inner is not None:
                        sub_names = list(getattr(inner, "named_selects", []) or [])
                    if sub_names and "*" not in sub_names:
                        sources[sub_alias.casefold()] = {
                            str(n).strip("\"'`[]").casefold() for n in sub_names
                        }
                    else:
                        sources[sub_alias.casefold()] = None
        elif isinstance(expression, exp.Lateral) or str(getattr(scope, "scope_type", "")).endswith("UDTF"):
            sources = {}
        else:
            try:
                sources = {
                    alias.casefold(): _relation_columns(source, snapshot)
                    for alias, (_, source) in scope.selected_sources.items()
                }
            except OptimizeError as exc:
                ambiguous.append(str(exc))
                continue
        if isinstance(expression, exp.Select):
            for mr_node in find_all_in_scope(expression, exp.MatchRecognize):
                mr_cols: set[str] = set()
                for meas in mr_node.args.get("measures") or []:
                    m_inner = getattr(meas, "this", meas)
                    m_alias = getattr(m_inner, "alias", "") if m_inner is not None else ""
                    if m_alias:
                        mr_cols.add(str(m_alias).strip("\"'`[]").casefold())
                for part_col in mr_node.args.get("partition_by") or []:
                    if isinstance(part_col, exp.Column) and part_col.name:
                        mr_cols.add(part_col.name.casefold())
                mr_alias_node = mr_node.args.get("alias")
                mr_alias = (
                    (mr_alias_node.name or "").strip("\"'`[]").casefold()
                    if mr_alias_node is not None
                    else ""
                )
                # Find owning FROM relation for this MATCH_RECOGNIZE clause so we augment/rename
                # that single source rather than duplicating columns across two sources (avoiding false ambiguity).
                from_clause = expression.args.get("from_")
                from_tbl = from_clause.this if from_clause is not None else None
                owner_alias = (
                    str(getattr(from_tbl, "alias_or_name", "") or "").strip("\"'`[]").casefold()
                    if from_tbl is not None
                    else ""
                )
                if owner_alias and owner_alias in sources:
                    own_cols = sources.pop(owner_alias)
                    merged = None if own_cols is None else (set(own_cols) | mr_cols)
                    sources[mr_alias or owner_alias] = merged
                elif mr_alias:
                    sources[mr_alias] = mr_cols or None
                elif len(sources) == 1:
                    only_key = next(iter(sources))
                    own_cols = sources[only_key]
                    sources[only_key] = None if own_cols is None else (set(own_cols) | mr_cols)
        sources_by_scope[id(scope)] = sources

        if isinstance(expression, exp.Select):
            declared_aliases: set[str] = set()
            from_clause = expression.args.get("from_")
            if from_clause is not None and from_clause.this is not None:
                from_alias = getattr(from_clause.this, "alias_or_name", None)
                if from_alias:
                    declared_aliases.add(str(from_alias).strip("\"'`[]").casefold())
            for join in expression.args.get("joins") or []:
                join_on = join.args.get("on")
                join_alias = getattr(join.this, "alias_or_name", None) if join.this is not None else None
                join_alias_cf = str(join_alias).strip("\"'`[]").casefold() if join_alias else ""
                if join_on is not None:
                    for col in find_all_in_scope(join_on, exp.Column):
                        q = col.table.casefold()
                        if q and q in sources and q not in declared_aliases and q != join_alias_cf:
                            msg = f"Table alias '{q}' is referenced in JOIN ON before it is declared later in FROM/JOIN"
                            missing.append(msg)
                if join_alias_cf:
                    if join_alias_cf in declared_aliases:
                        missing.append(
                            f"Duplicate table alias '{join_alias_cf}' used multiple times in FROM/JOIN; assign a unique alias to each joined table/view"
                        )
                    declared_aliases.add(join_alias_cf)

        if not isinstance(expression, (exp.Select, exp.DML)):
            continue
        if isinstance(expression, exp.Select) and (
            isinstance(expression.parent, exp.CTE)
            or (
                isinstance(expression.parent, exp.Subquery)
                and isinstance(getattr(expression.parent, "parent", None), (exp.From, exp.Join))
            )
        ):
            seen_sel: set[str] = set()
            dup_sel: list[str] = []
            for sel_name in expression.named_selects:
                if not sel_name or sel_name == "*":
                    continue
                low_sel = sel_name.casefold()
                if low_sel in seen_sel and low_sel not in dup_sel:
                    dup_sel.append(low_sel)
                seen_sel.add(low_sel)
            if dup_sel:
                missing.append(
                    f"Derived subquery or CTE projects duplicate column name(s) {dup_sel} without distinct AS aliases; add unique AS aliases for every projected column"
                )
        aliases = {
            alias.alias.casefold()
            for alias in expression.expressions
            if isinstance(alias, exp.Alias)
        }
        using = {
            column.name.casefold()
            for join in find_all_in_scope(expression, exp.Join)
            for column in join.args.get("using") or []
        }
        for column in find_all_in_scope(expression, exp.Column):
            name = column.name.casefold()
            qualifier = column.table.casefold()
            if column.is_star or name in STANDARD_PSEUDOCOLUMNS or column.find_ancestor(exp.NextValueFor) is not None:
                continue
            if (
                qualifier in {"new", "old", "inserted", "deleted", "excluded"}
                and qualifier not in sources
            ):
                continue
            if not qualifier:
                merge = column.find_ancestor(exp.Merge)
                if merge and merge.this:
                    insert = column.find_ancestor(exp.Insert)
                    update = column.find_ancestor(exp.Update)
                    parent_eq = column.parent if isinstance(column.parent, exp.EQ) else None
                    is_merge_target = bool(
                        (insert and insert.this and (column in insert.this or column.find_ancestor(exp.Tuple) is insert.this))
                        or (update and parent_eq and parent_eq.this is column)
                    )
                    if is_merge_target:
                        target_alias = (merge.this.alias_or_name or "").casefold()
                        target_cols = sources.get(target_alias)
                        if target_cols is not None and name not in target_cols:
                            missing.append(f"Column '{name}' does not exist on '{target_alias}'")
                        continue
                update_node = column.find_ancestor(exp.Update)
                if (
                    update_node
                    and update_node.this
                    and isinstance(column.parent, exp.EQ)
                    and column.parent.parent is update_node
                    and column.parent.this is column
                ):
                    target_alias = (update_node.this.alias_or_name or "").casefold()
                    target_cols = sources.get(target_alias)
                    if target_cols is not None and name not in target_cols:
                        missing.append(f"Column '{name}' does not exist on '{target_alias}'")
                    continue

                if (
                    name in using
                    or (
                        name in aliases
                        and column.find_ancestor(exp.Order, exp.Group, exp.Having, exp.Qualify) is not None
                    )
                ):
                    continue

            finding, is_ambiguous = _resolve_scoped_column(column, scope, sources_by_scope)
            if finding:
                (ambiguous if is_ambiguous else missing).append(finding)

    missing = list(dict.fromkeys(missing))
    ambiguous = list(dict.fromkeys(ambiguous))
    return missing, ambiguous, missing + ambiguous


def validate_schema_references(
    statement: AnalyzedStatement | ParsedStatement | str,
    snapshot: SchemaSnapshot,
    ast: Expr | None = None,
) -> SchemaValidationResult:
    """Validate all tables, views, and columns referenced by a statement against SchemaSnapshot.

    Fulfills INV-04 and INV-05.
    """
    cte_names: set[str] = set()
    if isinstance(statement, AnalyzedStatement):
        resources = _extract_resources(statement)
        if ast is not None:
            cte_names = _get_cte_names(ast)
    else:
        if ast is None:
            ast = _get_ast(statement)
        cte_names = _get_cte_names(ast)
        resources = _extract_resources(statement)

    missing_tables: list[str] = []
    findings: list[str] = []
    catalog_base_names: set[str] = set()
    if ast is not None:
        for tbl in ast.find_all(exp.Table):
            db = str(tbl.db).strip("\"'`[]").lower() if tbl.db else ""
            t_nm = (tbl.name or (str(tbl.this) if tbl.this else "")).strip("\"'`[]").lower()
            if db and t_nm and is_system_catalog_object(f"{db}.{t_nm}"):
                catalog_base_names.add(t_nm)
    into = ast.args.get("into") if isinstance(ast, exp.Select) else None
    new_table = (
        into.this.name.casefold()
        if isinstance(into, exp.Into) and isinstance(into.this, exp.Table)
        else None
    )

    # Check existence of each referenced table/view
    for res_name in resources:
        if res_name.lower() in cte_names:
            continue
        if res_name.startswith("#"):
            continue
        if (
            isinstance(statement, AnalyzedStatement)
            and res_name.casefold() == new_table
            and res_name in statement.write_resources
        ):
            continue
        if (
            isinstance(statement, AnalyzedStatement)
            and (
                statement.risk_class in {"programmable_definition", "structural", "privileged"}
                or getattr(statement, "parsed_kind", None) in {"programmable_definition", "ddl"}
            )
            and any(t.name.lower() == res_name.lower() for t in statement.resolved_targets)
        ):
            continue
        fn_base = res_name.split("(")[0].strip()
        if any(r.name.lower() in (res_name.lower(), fn_base.lower()) for r in snapshot.routines):
            continue
        if any(tr.name.lower() in (res_name.lower(), fn_base.lower()) for tr in snapshot.triggers):
            continue
        if fn_base.lower() in {
            "json_each",
            "json_each_text",
            "json_tree",
            "json_table",
            "json_object_keys",
            "json_array_elements",
            "json_array_elements_text",
            "json_to_record",
            "json_to_recordset",
            "json_populate_record",
            "json_populate_recordset",
            "jsonb_each",
            "jsonb_each_text",
            "jsonb_object_keys",
            "jsonb_array_elements",
            "jsonb_array_elements_text",
            "jsonb_to_record",
            "jsonb_to_recordset",
            "jsonb_populate_record",
            "jsonb_populate_recordset",
            "jsonb_path_query",
            "jsonb_path_query_tz",
            "generate_series",
            "generate_subscripts",
            "unnest",
            "string_split",
            "string_to_table",
            "regexp_matches",
            "regexp_split_to_table",
            "values",
        }:
            continue
        if is_system_catalog_object(res_name):
            continue
        obj = _find_table_or_view(res_name, snapshot)
        if obj is None and res_name.lower() in catalog_base_names:
            continue
        if obj is None:
            msg = f"Unknown table or view '{res_name}' not found in schema snapshot"
            missing_tables.append(res_name)
            findings.append(msg)

    missing_cols: list[str] = []
    ambiguous_cols: list[str] = []
    if isinstance(ast, (exp.Query, exp.DML)):
        missing_cols, ambiguous_cols, col_findings = _scoped_column_checks(ast, snapshot)
        findings.extend(col_findings)
    elif isinstance(ast, exp.Create) and isinstance(ast.expression, exp.Query):
        missing_cols, ambiguous_cols, col_findings = _scoped_column_checks(ast.expression, snapshot)
        findings.extend(col_findings)
    elif ast is not None:
        missing_cols, ambiguous_cols, col_findings = _validate_ddl_columns(
            ast, resources, snapshot, cte_names
        )
        findings.extend(col_findings)

    is_valid = not (missing_tables or missing_cols or ambiguous_cols)
    return SchemaValidationResult(
        is_valid=is_valid,
        findings=findings,
        missing_tables=missing_tables,
        missing_columns=missing_cols,
        ambiguous_columns=ambiguous_cols,
    )


def check_schema_drift(
    proposed_schema_fingerprint: str,
    current_snapshot: SchemaSnapshot,
    *,
    target_resources: list[str] | None = None,
    base_snapshot: SchemaSnapshot | None = None,
) -> SchemaDriftValidation:
    """Check whether schema drift occurred between proposal time and current snapshot.

    Enforces INV-05: compares current fingerprint and target object fingerprints.
    """
    current_fp = current_snapshot.schema_fingerprint
    if proposed_schema_fingerprint == current_fp:
        return SchemaDriftValidation(
            drift_detected=False,
            base_fingerprint=proposed_schema_fingerprint,
            current_fingerprint=current_fp,
            affected_targets=[],
            details=[],
        )

    # Fingerprints differ -> drift occurred
    details: list[str] = [
        f"Overall schema fingerprint drifted: {proposed_schema_fingerprint} -> {current_fp}"
    ]
    affected: list[str] = []

    if target_resources and base_snapshot is not None:
        # Check target resources individually
        base_objects: dict[str, str] = {
            t.name.lower(): t.object_fingerprint for t in base_snapshot.tables
        }
        for v in base_snapshot.views:
            base_objects[v.name.lower()] = v.object_fingerprint

        curr_objects: dict[str, str] = {
            t.name.lower(): t.object_fingerprint for t in current_snapshot.tables
        }
        for v in current_snapshot.views:
            curr_objects[v.name.lower()] = v.object_fingerprint

        for target in target_resources:
            t_low = target.lower()
            old_fp = base_objects.get(t_low)
            new_fp = curr_objects.get(t_low)
            if old_fp is None and new_fp is not None:
                affected.append(target)
                details.append(f"Target object '{target}' was added after proposal")
            elif old_fp is not None and new_fp is None:
                affected.append(target)
                details.append(f"Target object '{target}' was dropped after proposal")
            elif old_fp != new_fp:
                affected.append(target)
                details.append(
                    f"Target object '{target}' structure modified ({old_fp} -> {new_fp})"
                )
    elif target_resources:
        # No base snapshot provided: all target resources considered potentially drifted
        affected = list(target_resources)
        details.append(f"Targets {target_resources} affected by overall schema drift")

    return SchemaDriftValidation(
        drift_detected=True,
        base_fingerprint=proposed_schema_fingerprint,
        current_fingerprint=current_fp,
        affected_targets=affected,
        details=details,
    )


def ensure_valid_for_execution(
    statement: AnalyzedStatement,
    current_snapshot: SchemaSnapshot,
    *,
    proposed_schema_fingerprint: str | None = None,
    base_snapshot: SchemaSnapshot | None = None,
    parsed_statement: ParsedStatement | None = None,
) -> None:
    """Validate statement and verify no schema drift before execution.

    Raises AnalysisError if resources are unknown, ambiguous, or if schema drift occurred.
    """
    # 1. Check schema drift if proposal fingerprint is given
    if proposed_schema_fingerprint is not None:
        targets = sorted(set(statement.write_resources) | set(statement.read_resources))
        drift = check_schema_drift(
            proposed_schema_fingerprint=proposed_schema_fingerprint,
            current_snapshot=current_snapshot,
            target_resources=targets,
            base_snapshot=base_snapshot,
        )
        if drift.drift_detected and (not targets or drift.affected_targets):
            raise AnalysisError(
                message=f"Schema drift detected before execution: {'; '.join(drift.details)}",
                error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                details={
                    "base_fingerprint": drift.base_fingerprint,
                    "current_fingerprint": drift.current_fingerprint,
                    "affected_targets": drift.affected_targets,
                    "details": drift.details,
                },
            )

    # 2. Check reference validity against current schema
    ast_to_use = parsed_statement.ast if parsed_statement is not None else None
    val = validate_schema_references(statement, current_snapshot, ast=ast_to_use)
    if not val.is_valid:
        error_code = (
            ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
            if val.ambiguous_columns
            else ErrorCode.VALIDATION_SCHEMA_INVALID
        )
        raise AnalysisError(
            message=f"Schema validation failed: {'; '.join(val.findings)}",
            error_code=error_code,
            details={
                "missing_tables": val.missing_tables,
                "missing_columns": val.missing_columns,
                "ambiguous_columns": val.ambiguous_columns,
                "findings": val.findings,
            },
        )
