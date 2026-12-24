"""IBM Db2 static analyzer and deny-by-default validator (Packet 21.5, D-165).

Enforces:
- Whitelist-only statement admission: SELECT, INSERT, UPDATE, DELETE, MERGE,
  CREATE TABLE, ALTER TABLE, DROP TABLE, CREATE INDEX, DROP INDEX,
  CREATE VIEW, DROP VIEW, SAVEPOINT, ROLLBACK TO SAVEPOINT, RELEASE SAVEPOINT.
- Refusal of procedural objects (SQL PL): CREATE PROCEDURE, CREATE FUNCTION,
  CREATE TRIGGER, CREATE TYPE, BEGIN ... END, DECLARE, CALL (D-165).
- Refusal of administrative commands and bulk tools: ADMIN_CMD, LOAD, IMPORT,
  EXPORT, RUNSTATS, REORG, BACKUP, RESTORE (D-165).
- Function call validation against functions_db2.toml and denied_db2.toml.
- Fail-closed refusal of unknown or unsupported statement forms.
"""

from __future__ import annotations

import re
from typing import Any

from sqlglot import exp

from unsql.domain.contracts import (
    AnalyzedStatement,
    RiskClass,
    SchemaSnapshot,
)
from unsql.domain.errors import AnalysisError, ErrorCode, PolicyError
from unsql.sql.analyzer import (
    _classify_mutation_risk,
    _extract_resources,
    _validate_functions,
    compute_action_fingerprint,
    compute_parameter_digest,
)
from unsql.sql.parser import ParsedStatement

ALLOWED_DB2_COMMANDS = frozenset(
    {
        "select",
        "insert",
        "update",
        "delete",
        "merge",
        "create_table",
        "alter_table",
        "drop_table",
        "create_index",
        "drop_index",
        "create_view",
        "drop_view",
        "savepoint",
        "rollback_savepoint",
        "release_savepoint",
        "values",
    }
)

DENIED_DB2_COMMANDS = (
    "LOAD",
    "IMPORT",
    "EXPORT",
    "RUNSTATS",
    "REORG",
    "BACKUP",
    "RESTORE",
    "QUIESCE",
    "PRUNE",
    "TERMINATE",
    "FORCE APPLICATION",
    "ARCHIVE LOG",
)

DENIED_DB2_COMMAND_PATTERNS = tuple(
    (kw, re.compile(rf"(?:^|;)\s*{re.escape(kw)}\b", re.IGNORECASE)) for kw in DENIED_DB2_COMMANDS
)

ADMIN_CMD_PATTERN = re.compile(r"\bADMIN_CMD\b", re.IGNORECASE)


def validate_db2_syntax(raw_sql: str) -> list[str]:
    """Validate SQL string against Db2 allowlist and denylist constraints."""
    findings: list[str] = []
    clean = raw_sql.strip()

    # Refuse administrative commands and utilities
    if ADMIN_CMD_PATTERN.search(clean):
        findings.append("IBM Db2 administrative utility 'admin_cmd' is prohibited (D-165)")
        return findings

    for kw, pat in DENIED_DB2_COMMAND_PATTERNS:
        if pat.search(clean):
            findings.append(f"IBM Db2 administrative utility '{kw.lower()}' is prohibited (D-165)")
            return findings

    return findings


def classify_db2_ast(ast: exp.Expression, raw_sql: str) -> str:  # noqa: PLR0911, PLR0912
    """Positively recognize allowed Db2 statement kinds or classify as unknown."""
    clean = raw_sql.strip()
    if re.match(
        r"^(?:(?:CREATE(?:\s+OR\s+REPLACE)?|DROP)\s+"
        r"(?:PROCEDURE|FUNCTION|TRIGGER|TYPE)|CALL|BEGIN|DECLARE)\b",
        clean,
        re.IGNORECASE,
    ):
        return "procedural"

    if isinstance(ast, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        if ast.find(exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Into, exp.Lock):
            return "unknown"
        return "select"
    if isinstance(ast, exp.Insert):
        return "insert"
    if isinstance(ast, exp.Update):
        return "update"
    if isinstance(ast, exp.Delete):
        return "delete"
    if isinstance(ast, exp.Merge):
        return "merge"
    if isinstance(ast, exp.Create):
        target = str(ast.args.get("kind", "")).lower()
        if "table" in target or not target:
            return "create_table"
        if "view" in target:
            return "create_view"
        if "index" in target:
            return "create_index"
    if isinstance(ast, exp.Drop):
        target = str(ast.args.get("kind", "")).lower()
        if "table" in target:
            return "drop_table"
        if "view" in target:
            return "drop_view"
        if "index" in target:
            return "drop_index"
    if isinstance(ast, exp.Alter):
        return "alter_table"

    upper = raw_sql.strip().upper()
    if upper.startswith("SAVEPOINT"):
        return "savepoint"
    if upper.startswith("ROLLBACK TO"):
        return "rollback_savepoint"
    if upper.startswith("RELEASE"):
        return "release_savepoint"
    if upper.startswith("VALUES"):
        return "select"

    return "unknown"


def analyze_db2_statement(
    statement: ParsedStatement,
    schema_snapshot: SchemaSnapshot | None = None,
    parameters: dict[str, Any] | None = None,
    step_id: str | None = None,
) -> AnalyzedStatement:
    """Analyze a single Db2 statement under the deny-by-default rules of D-165."""
    raw_sql = statement.raw_sql
    findings = validate_db2_syntax(raw_sql)

    # Fail closed immediately if procedural or administrative construct detected
    if findings:
        raise PolicyError(
            message=findings[0],
            error_code=ErrorCode.POLICY_DENIED,
        )

    # Classify against positively recognized whitelist
    stmt_kind = classify_db2_ast(statement.ast, raw_sql)
    if stmt_kind == "procedural":
        raise PolicyError(
            message="IBM Db2 procedural SQL is unsupported (D-165)",
            error_code=ErrorCode.POLICY_DENIED,
        )
    if stmt_kind not in ALLOWED_DB2_COMMANDS:
        raise AnalysisError(
            message=(
                f"IBM Db2 unrecognized statement form is denied fail-closed: "
                f"'{raw_sql[:40]}' (D-165)"
            ),
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        )

    # Validate function calls against functions_db2.toml
    func_findings, has_denied_func, _has_udf = _validate_functions(statement.ast, dialect="db2")
    findings.extend(func_findings)
    if has_denied_func:
        raise PolicyError(
            message=f"Denied Db2 function detected: {', '.join(func_findings)}",
            error_code=ErrorCode.POLICY_DENIED,
        )

    # Extract resources before deciding whether a mutation has a provable key bound.
    sqlglot_kind = stmt_kind
    if stmt_kind in ("create_table", "alter_table", "drop_table", "create_index", "drop_index"):
        sqlglot_kind = "ddl"
    elif stmt_kind == "merge":
        sqlglot_kind = "update"
    read_res, write_res, targets = _extract_resources(statement.ast, sqlglot_kind, dialect="db2")

    risk_class: RiskClass = "unknown"
    scope_evidence = None

    if stmt_kind in ("select", "values"):
        risk_class = "read"
    elif stmt_kind == "insert":
        risk_class = "bounded_write"
    elif stmt_kind in ("update", "delete", "merge"):
        risk_class, scope_evidence = _classify_mutation_risk(
            "delete" if stmt_kind == "delete" else "update",
            statement.ast,
            raw_sql,
            write_res[0] if write_res else None,
            schema_snapshot,
            findings,
        )
    elif stmt_kind in ("create_table", "alter_table", "create_index", "create_view"):
        risk_class = "structural"
    elif stmt_kind in ("drop_table", "drop_index", "drop_view"):
        risk_class = "destructive_structural"

    param_digest = compute_parameter_digest(parameters)
    action_fp = compute_action_fingerprint(
        statement.statement_fingerprint,
        param_digest,
        write_res,
    )
    sid = str(step_id) if step_id else f"stp_{'0' * 26}"

    return AnalyzedStatement(
        step_id=sid,
        parsed_kind=stmt_kind,
        statement_fingerprint=statement.statement_fingerprint,
        parameter_digest=param_digest,
        action_fingerprint=action_fp,
        resolved_targets=targets,
        read_resources=sorted(read_res),
        write_resources=sorted(write_res),
        risk_class=risk_class,
        scope_evidence=scope_evidence,
        analysis_confidence="full",
        effect_observability="observed",
        preview_rollback_safe=True,
        validation_findings=findings,
    )
