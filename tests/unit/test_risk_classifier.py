"""Unit tests for deterministic risk classification.

Tests PROMPT.md §7, D-78, D-80, D-82, D-121, and INV-06.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import (
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
)
from unsql.domain.ids import ConnectionID
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def _mock_snapshot(with_trigger: bool = False) -> SchemaSnapshot:
    cid = ConnectionID.generate().value
    cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="name", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    constraints = [TableConstraint(name="pk_users", type="primary_key", columns=["id"])]
    indexes = [TableIndex(name="pk_idx", columns=["id"], unique=True, partial=False)]
    tbl = TableMetadata(
        name="users",
        row_level_security=False,
        columns=cols,
        constraints=constraints,
        indexes=indexes,
        object_fingerprint="1" * 64,
    )
    triggers: list[TriggerMetadata] = []
    if with_trigger:
        triggers.append(
            TriggerMetadata(
                name="tr_users_log",
                table_name="users",
                timing="after",
                events=["update"],
                source_hash="2" * 64,
                object_fingerprint="3" * 64,
            )
        )
    return SchemaSnapshot(
        connection_id=cid,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[tbl],
        views=[],
        triggers=triggers,
        routines=[],
    )


class TestRiskClassificationRules:
    """Verify classification per PROMPT.md §7, D-78, D-80, D-82, D-121."""

    @pytest.mark.invariant("INV-06", "positive")
    def test_read_classification(self) -> None:
        stmt = parse_statement("SELECT id, name FROM users;")
        analyzed = analyze_statement(stmt)
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "read"
        assert assessment.is_bounded is False
        assert assessment.requires_typed_confirmation is False

    @pytest.mark.invariant("INV-06", "positive")
    def test_bounded_write_classification(self) -> None:
        snap = _mock_snapshot(with_trigger=False)
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Alice", "id": 1}, schema_snapshot=snap
        )
        assessment = classify_statement_risk(analyzed, schema_snapshot=snap)

        assert assessment.risk_class == "bounded_write"
        assert assessment.is_bounded is True
        assert assessment.requires_typed_confirmation is False
        assert assessment.scope_evidence is not None
        assert assessment.scope_evidence["bounded_by"] == "primary_key"

    @pytest.mark.invariant("INV-06", "negative")
    def test_trigger_escalates_bounded_write_to_broad_write(self) -> None:
        """Every introspected trigger counts as unknown-write-set until Phase 17."""
        snap = _mock_snapshot(with_trigger=True)
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Alice", "id": 1}, schema_snapshot=snap
        )
        assessment = classify_statement_risk(analyzed, schema_snapshot=snap)

        assert assessment.risk_class == "broad_write"
        assert assessment.is_bounded is False
        assert any("triggers" in r.lower() for r in assessment.reasons)

    @pytest.mark.invariant("INV-06", "negative")
    def test_broad_write_classification(self) -> None:
        stmt = parse_statement("UPDATE users SET name = :name;")
        analyzed = analyze_statement(stmt, parameters={"name": "Alice"})
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "broad_write"
        assert assessment.is_bounded is False
        assert assessment.requires_typed_confirmation is False

    @pytest.mark.invariant("INV-06", "positive")
    def test_structural_ddl_classification(self) -> None:
        stmt = parse_statement("CREATE TABLE orders (id INTEGER PRIMARY KEY);")
        analyzed = analyze_statement(stmt)
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "structural"
        assert assessment.requires_typed_confirmation is False

    @pytest.mark.invariant("INV-06", "negative")
    def test_destructive_structural_requires_typed_confirmation(self) -> None:
        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "destructive_structural"
        assert assessment.requires_typed_confirmation is True

    @pytest.mark.invariant("INV-06", "negative")
    def test_privileged_operation_requires_typed_confirmation(self) -> None:
        stmt = parse_statement("PRAGMA foreign_keys = OFF;")
        analyzed = analyze_statement(stmt)
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "privileged"
        assert assessment.requires_typed_confirmation is True

    @pytest.mark.invariant("INV-06", "positive")
    def test_programmable_definition_and_execution_supported_in_phase_17(self) -> None:
        """Programmable definitions and executions are supported in Phase 17 (D-125, D-126)."""
        stmt_def = parse_statement("CREATE FUNCTION add_val(x INT) RETURNS INT;")
        analyzed_def = analyze_statement(stmt_def)
        assessment_def = classify_statement_risk(analyzed_def)

        assert assessment_def.risk_class == "programmable_definition"
        assert assessment_def.requires_typed_confirmation is False

        stmt_call = parse_statement("CALL my_procedure();")
        analyzed_call = analyze_statement(stmt_call)
        assessment_call = classify_statement_risk(analyzed_call)

        assert assessment_call.risk_class == "programmable_execution"
        assert assessment_call.requires_typed_confirmation is False

    @pytest.mark.invariant("INV-06", "negative")
    def test_dynamic_sql_denied_as_unknown(self) -> None:
        stmt = parse_statement("EXECUTE IMMEDIATE 'DROP TABLE users';")
        analyzed = analyze_statement(stmt)
        assessment = classify_statement_risk(analyzed)

        assert assessment.risk_class == "unknown"
