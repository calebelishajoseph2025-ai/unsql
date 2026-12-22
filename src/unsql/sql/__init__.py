"""SQL parsing, validation, resource extraction, and lexers (Rank 2)."""

from __future__ import annotations

from unsql.sql.analyzer import (
    AnalyzedStatement,
    StatementKind,
    analyze_statement,
    compute_action_fingerprint,
    compute_parameter_digest,
)
from unsql.sql.parser import (
    ParsedStatement,
    parse_statement,
    split_statements,
    validate_statement_parameters,
)
from unsql.sql.validator import (
    SchemaDriftValidation,
    SchemaValidationResult,
    check_schema_drift,
    ensure_valid_for_execution,
    is_system_catalog_object,
    validate_schema_references,
)

__all__ = [
    "AnalyzedStatement",
    "ParsedStatement",
    "SchemaDriftValidation",
    "SchemaValidationResult",
    "StatementKind",
    "analyze_statement",
    "check_schema_drift",
    "compute_action_fingerprint",
    "compute_parameter_digest",
    "ensure_valid_for_execution",
    "is_system_catalog_object",
    "parse_statement",
    "split_statements",
    "validate_schema_references",
    "validate_statement_parameters",
]
