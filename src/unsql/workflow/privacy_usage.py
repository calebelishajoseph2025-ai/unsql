"""Privacy exclusions and provider token usage display (D-142, D-143).

Enforces:
- Model-invisible objects (D-142):
  - [privacy] exclude_objects = ["schema.table", "table.column"] in user-global config.
  - Stripped from SchemaSnapshot sent to model.
  - Stripped from result sets sent to model.
  - Sanitized from error text sent to model.
  - Model-proposed SQL referencing excluded objects denied with reason 'excluded_object'.
  - Project config cannot shrink the exclusion list.
- Usage and cost display (D-143):
  - Provider-reported token usage per turn.
  - Money figure displayed ONLY if user configured a price per model.
  - UNSQL ships NO default price table.
  - Character-count estimates never presented as usage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

from unsql.domain.contracts import (
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableMetadata,
)

MIN_REDACTION_IDENTIFIER_LENGTH = 3


@dataclass(frozen=True)
class TokenUsage:
    """Provider-reported token usage for a turn (D-143)."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


def _normalize_name(name: str) -> str:
    """Normalize identifier by stripping quotes, whitespace, and lowercasing."""
    return re.sub(r'["`]', "", name).strip().lower()


def _split_ident(ident: str) -> list[str]:
    """Split dotted identifier into normalized segments."""
    return [_normalize_name(p) for p in ident.split(".") if p.strip()]


def is_object_excluded(
    object_name: str,
    excluded_patterns: list[str],
    parent_table: str | None = None,
) -> bool:
    """Check if an object or column matches any excluded pattern (D-142)."""
    if not excluded_patterns:
        return False

    norm_obj = _normalize_name(object_name)
    norm_parent = _normalize_name(parent_table) if parent_table else None

    # Possible candidate representations:
    # 1. "col"
    # 2. "table.col" (if parent_table provided)
    # 3. "table"
    candidates: set[str] = {norm_obj}
    if norm_parent:
        candidates.add(f"{norm_parent}.{norm_obj}")
        candidates.add(norm_parent)

    for pat in excluded_patterns:
        norm_pat = _normalize_name(pat)
        if norm_pat in candidates:
            return True
        # If pattern is e.g. "users.ssn" and candidates has "public.users.ssn"
        pat_parts = _split_ident(pat)
        obj_parts = (
            _split_ident(f"{parent_table}.{object_name}")
            if parent_table
            else _split_ident(object_name)
        )
        if len(obj_parts) >= len(pat_parts) and obj_parts[-len(pat_parts) :] == pat_parts:
            return True

    return False


def filter_schema_snapshot_for_model(
    snapshot: SchemaSnapshot,
    excluded_patterns: list[str],
) -> SchemaSnapshot:
    """Return a model-safe SchemaSnapshot with excluded tables/columns omitted (D-142)."""
    if not excluded_patterns:
        return snapshot

    filtered_tables: list[TableMetadata] = []

    for table in snapshot.tables:
        if is_object_excluded(table.name, excluded_patterns):
            continue

        retained_columns: list[TableColumn] = []
        for col in table.columns:
            if is_object_excluded(col.name, excluded_patterns, parent_table=table.name):
                continue
            retained_columns.append(col)

        retained_col_names = {c.name for c in retained_columns}
        retained_constraints: list[TableConstraint] = []
        for c in table.constraints:
            if not all(col in retained_col_names for col in c.columns):
                continue
            if c.referenced_table and is_object_excluded(c.referenced_table, excluded_patterns):
                continue
            retained_constraints.append(c)

        filtered_tables.append(
            TableMetadata(
                name=table.name,
                row_level_security=table.row_level_security,
                columns=retained_columns,
                constraints=retained_constraints,
                indexes=[
                    idx
                    for idx in table.indexes
                    if all(col in retained_col_names for col in idx.columns)
                ],
                object_fingerprint=table.object_fingerprint,
            )
        )

    # Filter views, triggers, routines referencing excluded objects
    filtered_views = [
        v for v in snapshot.views if not is_object_excluded(v.name, excluded_patterns)
    ]
    filtered_triggers = [
        trg
        for trg in snapshot.triggers
        if not is_object_excluded(trg.table_name, excluded_patterns)
        and not is_object_excluded(trg.name, excluded_patterns)
    ]
    filtered_routines = [
        r for r in snapshot.routines if not is_object_excluded(r.name, excluded_patterns)
    ]

    return SchemaSnapshot(
        schema_version=snapshot.schema_version,
        connection_id=snapshot.connection_id,
        capture_time=snapshot.capture_time,
        schema_fingerprint=snapshot.schema_fingerprint,
        tables=filtered_tables,
        views=filtered_views,
        triggers=filtered_triggers,
        routines=filtered_routines,
        sequences=snapshot.sequences,
        types=snapshot.types,
        materialized_views=snapshot.materialized_views,
    )


def filter_result_data_for_model(
    rows: list[dict[str, Any]],
    excluded_patterns: list[str],
    table_name: str | None = None,
) -> list[dict[str, Any]]:
    """Remove excluded column keys from result rows sent to model (D-142)."""
    if not excluded_patterns or not rows:
        return rows

    cleaned_rows: list[dict[str, Any]] = []
    for row in rows:
        cleaned = {
            k: v
            for k, v in row.items()
            if not is_object_excluded(k, excluded_patterns, parent_table=table_name)
        }
        cleaned_rows.append(cleaned)
    return cleaned_rows


def sanitize_error_text_for_model(
    error_text: str,
    excluded_patterns: list[str],
) -> str:
    """Redact excluded identifiers from error text sent to model (D-142)."""
    if not excluded_patterns or not error_text:
        return error_text

    sanitized = error_text
    for pat in excluded_patterns:
        # Match pattern as whole identifier or individual column
        parts = _split_ident(pat)
        for part in parts:
            if len(part) < MIN_REDACTION_IDENTIFIER_LENGTH:
                continue
            pattern = re.compile(rf"\b{re.escape(part)}\b", re.IGNORECASE)
            sanitized = pattern.sub("[EXCLUDED_OBJECT]", sanitized)

    return sanitized


def _check_column_exclusion(
    col_node: exp.Column,
    query_tables: list[str],
    excluded_patterns: list[str],
) -> str | None:
    """Helper to check if a single column node matches any excluded patterns."""
    c_name = col_node.name
    if not c_name:
        return None
    table_qual = col_node.table
    if table_qual:
        if is_object_excluded(c_name, excluded_patterns, parent_table=table_qual):
            return f"excluded_object: SQL references excluded column '{col_node.sql()}'"
        return None

    if is_object_excluded(c_name, excluded_patterns):
        return f"excluded_object: SQL references excluded column '{c_name}'"
    for q_table in query_tables:
        if is_object_excluded(c_name, excluded_patterns, parent_table=q_table):
            return f"excluded_object: SQL references excluded column '{q_table}.{c_name}'"
    return None


def _check_sqlglot_exclusions(
    parsed: Any,
    excluded_patterns: list[str],
) -> str | None:
    """Check tables and columns in parsed AST against excluded patterns."""
    for table_node in parsed.find_all(exp.Table):
        t_name = table_node.name
        if t_name and is_object_excluded(t_name, excluded_patterns):
            return f"excluded_object: SQL references excluded table '{t_name}'"

    query_tables = [t.name for t in parsed.find_all(exp.Table) if t.name]
    for col_node in parsed.find_all(exp.Column):
        err = _check_column_exclusion(col_node, query_tables, excluded_patterns)
        if err:
            return err
    return None


def _fallback_regex_exclusions(sql: str, excluded_patterns: list[str]) -> str | None:
    """Fallback word-boundary regex check for unparseable statements."""
    for pat in excluded_patterns:
        for part in _split_ident(pat):
            if re.search(rf"\b{re.escape(part)}\b", sql, re.IGNORECASE):
                return f"excluded_object: SQL references excluded object '{part}'"
    return None


def check_proposed_sql_exclusions(
    sql: str,
    excluded_patterns: list[str],
) -> tuple[bool, str | None]:
    """Check if model-proposed SQL references any excluded objects (D-142)."""
    if not excluded_patterns:
        return True, None

    try:
        parsed = sqlglot.parse_one(sql)
        err = _check_sqlglot_exclusions(parsed, excluded_patterns)
    except Exception:
        err = _fallback_regex_exclusions(sql, excluded_patterns)

    if err:
        return False, err
    return True, None


def calculate_usage_cost(
    usage: TokenUsage,
    model: str,
    pricing_table: dict[str, dict[str, float]] | None = None,
) -> float | None:
    """Calculate turn cost in USD if model pricing is configured (D-143)."""
    if not pricing_table or model not in pricing_table:
        return None

    rates = pricing_table[model]
    inp_rate = rates.get("input_per_million", 0.0)
    out_rate = rates.get("output_per_million", 0.0)

    cost = (usage.input_tokens / 1_000_000 * inp_rate) + (
        usage.output_tokens / 1_000_000 * out_rate
    )
    return cost


def format_usage_summary(
    usage: TokenUsage,
    model: str,
    pricing_table: dict[str, dict[str, float]] | None = None,
) -> str:
    """Format provider token usage and optional cost for TUI/CLI display (D-143)."""
    base = (
        f"Tokens: {usage.input_tokens:,} in, "
        f"{usage.output_tokens:,} out ({usage.total_tokens:,} total)"
    )
    cost = calculate_usage_cost(usage, model, pricing_table=pricing_table)
    if cost is not None:
        formatted_cost = f"{cost:.4f}"
        if formatted_cost.endswith("00"):
            cost_str = f"${formatted_cost}".rstrip("0").rstrip(".")
        else:
            cost_str = f"${formatted_cost}"
        return f"{base} | Cost: {cost_str}"
    return base
