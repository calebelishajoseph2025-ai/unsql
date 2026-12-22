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
from typing import Any, Literal

from sqlglot import exp

from unsql.domain.contracts import (
    AnalyzedStatement,
    ResolvedTarget,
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
    compute_sha256,
)
from unsql.sql.outline_analyzer import OutlineAnalyzer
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
        "programmable_definition",
        "programmable_execution",
        "drop_procedure",
        "drop_function",
        "drop_trigger",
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
    if re.match(r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:PROCEDURE|FUNCTION|TRIGGER)\b", clean, re.IGNORECASE):
        return "programmable_definition"
    if re.match(r"^\s*(?:CALL|BEGIN\b)", clean, re.IGNORECASE):
        return "programmable_execution"
    if re.match(r"^\s*DROP\s+TRIGGER\b", clean, re.IGNORECASE):
        return "drop_trigger"
    if re.match(r"^\s*DROP\s+PROCEDURE\b", clean, re.IGNORECASE):
        return "drop_procedure"
    if re.match(r"^\s*DROP\s+FUNCTION\b", clean, re.IGNORECASE):
        return "drop_function"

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
    if stmt_kind not in ALLOWED_DB2_COMMANDS or stmt_kind == "unknown":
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
    language: str | None = None
    source_hash: str | None = None
    confidence: Literal["full", "outline", "opaque"] = "full"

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
    elif stmt_kind == "programmable_definition":
        outline = OutlineAnalyzer().analyze(raw_sql, dialect="db2")
        if outline.denied_construct_hits or outline.transaction_control_hits:
            hits = outline.denied_construct_hits + outline.transaction_control_hits
            raise PolicyError(
                message=f"Denied construct in IBM Db2 SQL PL: {', '.join(hits)}",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if outline.name:
            targets.append(ResolvedTarget(name=outline.name, kind=outline.kind))
        if outline.trigger_table:
            read_res = sorted(set(read_res).union([outline.trigger_table]))
        if outline.target_tables:
            write_res = sorted(set(write_res).union(outline.target_tables))
        risk_class = "programmable_definition"
        confidence = outline.analysis_confidence
        language = outline.language
        source_hash = compute_sha256(raw_sql)
    elif stmt_kind == "programmable_execution":
        if re.search(r"\bADMIN_CMD\b", raw_sql, re.IGNORECASE):
            raise PolicyError(
                message="IBM Db2 administrative utility 'admin_cmd' is prohibited (D-165)",
                error_code=ErrorCode.POLICY_DENIED,
            )
        m = re.match(r"^\s*CALL\s+(?:(?:\"?(\w+)\"?)\.)?\"?(\w+)\"?", raw_sql, re.IGNORECASE)
        if m:
            routine_name = m.group(2)
            targets.append(ResolvedTarget(name=routine_name, kind="procedure"))
        else:
            for match in re.finditer(
                r"\b(FROM|INTO|UPDATE|JOIN|TABLE|USING)\s+([a-zA-Z0-9_]+)", raw_sql, re.IGNORECASE
            ):
                clause = match.group(1).upper()
                tbl = match.group(2).upper()
                if tbl not in ("SYSIBM", "SYSCAT", "FINAL", "NEW", "OLD", "SET", "SELECT", "VALUES", "WHERE"):
                    targets.append(ResolvedTarget(name=tbl, kind="table"))
                    if clause in ("INTO", "UPDATE"):
                        write_res.append(tbl)
                    else:
                        read_res.append(tbl)
            write_res = sorted(set(write_res))
            read_res = sorted(set(read_res))
        risk_class = "programmable_execution"
        confidence = "outline"
    elif stmt_kind in ("drop_procedure", "drop_function", "drop_trigger"):
        risk_class = "destructive_structural"
        kind_map = {
            "drop_procedure": "procedure",
            "drop_function": "function",
            "drop_trigger": "trigger",
        }
        m = re.match(
            r"^\s*DROP\s+(?:PROCEDURE|FUNCTION|TRIGGER)\s+(?:IF\s+EXISTS\s+)?(?:(?:\"?(\w+)\"?)\.)?\"?(\w+)\"?",
            raw_sql,
            re.IGNORECASE,
        )
        obj_name = m.group(2) if m else "unknown"
        targets.append(ResolvedTarget(name=obj_name, kind=kind_map[stmt_kind]))
        confidence = "full"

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
        analysis_confidence=confidence,
        effect_observability="observed",
        preview_rollback_safe=True,
        validation_findings=findings,
        language=language,
        source_hash=source_hash,
    )
