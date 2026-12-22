"""Unit tests for schema reference validation and drift checking.

Tests D-75, D-76, D-92, and INV-05.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import (
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
)
from unsql.domain.errors import AnalysisError, ErrorCode
from unsql.domain.ids import ConnectionID
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from unsql.sql.validator import (
    check_schema_drift,
    ensure_valid_for_execution,
    validate_schema_references,
)


def _make_snapshot(
    schema_fp: str = "0" * 64,
    users_fp: str = "1" * 64,
    accounts_fp: str = "2" * 64,
) -> SchemaSnapshot:
    """Create a mock SchemaSnapshot with users and accounts tables."""
    cid = ConnectionID.generate().value
    users_cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="email", data_type="TEXT", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="name", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    accounts_cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="user_id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="balance", data_type="REAL", nullable=False, default_value="0.0", sensitive=False
        ),
    ]

    t_users = TableMetadata(
        name="users",
        row_level_security=False,
        columns=users_cols,
        constraints=[TableConstraint(name="pk_users", type="primary_key", columns=["id"])],
        indexes=[TableIndex(name="idx_users_email", columns=["email"], unique=True, partial=False)],
        object_fingerprint=users_fp,
    )
    t_accounts = TableMetadata(
        name="accounts",
        row_level_security=False,
        columns=accounts_cols,
        constraints=[TableConstraint(name="pk_accounts", type="primary_key", columns=["id"])],
        indexes=[],
        object_fingerprint=accounts_fp,
    )

    return SchemaSnapshot(
        connection_id=cid,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint=schema_fp,
        tables=[t_users, t_accounts],
        views=[],
        triggers=[],
        routines=[],
    )


class TestSchemaReferenceValidation:
    """Verify validation of referenced tables, views, and columns."""

    @pytest.mark.invariant("INV-05", "positive")
    def test_valid_statement_passes_validation(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement("SELECT id, email, name FROM users WHERE id = :id;")
        analyzed = analyze_statement(stmt, parameters={"id": 1}, schema_snapshot=snap)

        res = validate_schema_references(analyzed, snap)
        assert res.is_valid is True
        assert res.missing_tables == []
        assert res.missing_columns == []
        assert res.ambiguous_columns == []

    @pytest.mark.invariant("INV-05", "negative")
    def test_unknown_table_detected(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement("SELECT * FROM non_existent_table;")
        res = validate_schema_references(stmt, snap)

        assert res.is_valid is False
        assert "non_existent_table" in res.missing_tables
        assert any("non_existent_table" in f for f in res.findings)

    @pytest.mark.invariant("INV-05", "negative")
    def test_unknown_column_on_known_table_detected(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement("SELECT non_existent_col FROM users;")
        res = validate_schema_references(stmt, snap)

        assert res.is_valid is False
        assert any("non_existent_col" in f for f in res.missing_columns)

    @pytest.mark.invariant("INV-05", "negative")
    def test_ambiguous_column_in_join_detected(self) -> None:
        snap = _make_snapshot()
        # Both users and accounts have column 'id'
        stmt = parse_statement("SELECT id FROM users JOIN accounts ON users.id = accounts.user_id;")
        res = validate_schema_references(stmt, snap)

        assert res.is_valid is False
        assert any("Ambiguous column 'id'" in f for f in res.ambiguous_columns)

    @pytest.mark.invariant("INV-05", "positive")
    def test_qualified_column_avoids_ambiguity(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement(
            "SELECT users.id, accounts.balance FROM users "
            "JOIN accounts ON users.id = accounts.user_id;"
        )
        res = validate_schema_references(stmt, snap)
        assert res.is_valid is True

    @pytest.mark.invariant("INV-05", "positive")
    def test_cte_aliases_not_flagged_as_missing_tables(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement(
            "WITH active_users AS (SELECT id, email FROM users) "
            "SELECT active_users.email FROM active_users;"
        )
        res = validate_schema_references(stmt, snap)
        assert res.is_valid is True
        assert res.missing_tables == []


class TestSchemaDriftChecking:
    """Verify schema drift detection and target isolation (INV-05, D-75, D-92)."""

    @pytest.mark.invariant("INV-05", "positive")
    def test_no_drift_when_fingerprints_match(self) -> None:
        snap = _make_snapshot(schema_fp="a" * 64)
        drift = check_schema_drift("a" * 64, snap)

        assert drift.drift_detected is False
        assert drift.affected_targets == []
        assert drift.details == []

    @pytest.mark.invariant("INV-05", "negative")
    def test_drift_detected_when_target_table_modified(self) -> None:
        snap_v1 = _make_snapshot(schema_fp="a" * 64, users_fp="1" * 64, accounts_fp="3" * 64)
        snap_v2 = _make_snapshot(schema_fp="b" * 64, users_fp="2" * 64, accounts_fp="3" * 64)

        # Statement touches users table only
        drift = check_schema_drift(
            proposed_schema_fingerprint="a" * 64,
            current_snapshot=snap_v2,
            target_resources=["users"],
            base_snapshot=snap_v1,
        )

        assert drift.drift_detected is True
        assert "users" in drift.affected_targets
        assert any("users" in d for d in drift.details)

    @pytest.mark.invariant("INV-05", "positive")
    def test_no_target_drift_when_unrelated_table_modified(self) -> None:
        # Accounts table modified, but proposal targets users table
        snap_v1 = _make_snapshot(schema_fp="a" * 64, users_fp="1" * 64, accounts_fp="3" * 64)
        snap_v2 = _make_snapshot(schema_fp="b" * 64, users_fp="1" * 64, accounts_fp="4" * 64)

        drift = check_schema_drift(
            proposed_schema_fingerprint="a" * 64,
            current_snapshot=snap_v2,
            target_resources=["users"],
            base_snapshot=snap_v1,
        )

        assert drift.drift_detected is True
        # Target 'users' was not modified
        assert "users" not in drift.affected_targets


class TestExecutionGatewayValidationGuard:
    """Verify ensure_valid_for_execution gating behavior (INV-05)."""

    @pytest.mark.invariant("INV-05", "positive")
    def test_ensure_valid_succeeds_on_matching_schema(self) -> None:
        snap = _make_snapshot(schema_fp="a" * 64)
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Alice", "id": 1}, schema_snapshot=snap
        )

        # Should not raise
        ensure_valid_for_execution(
            analyzed,
            current_snapshot=snap,
            proposed_schema_fingerprint="a" * 64,
        )

    @pytest.mark.invariant("INV-05", "negative")
    def test_ensure_valid_fails_on_schema_drift(self) -> None:
        snap_v1 = _make_snapshot(schema_fp="a" * 64, users_fp="1" * 64)
        snap_v2 = _make_snapshot(schema_fp="b" * 64, users_fp="2" * 64)
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Alice", "id": 1}, schema_snapshot=snap_v1
        )

        with pytest.raises(AnalysisError) as exc_info:
            ensure_valid_for_execution(
                analyzed,
                current_snapshot=snap_v2,
                proposed_schema_fingerprint="a" * 64,
                base_snapshot=snap_v1,
            )

        assert exc_info.value.error_code == ErrorCode.ANALYSIS_SCHEMA_DRIFT
        assert "users" in exc_info.value.details.get("affected_targets", [])

    @pytest.mark.invariant("INV-05", "negative")
    def test_ensure_valid_fails_on_unknown_resource(self) -> None:
        snap = _make_snapshot()
        stmt = parse_statement("SELECT * FROM non_existent;")
        analyzed = analyze_statement(stmt)

        with pytest.raises(AnalysisError) as exc_info:
            ensure_valid_for_execution(analyzed, current_snapshot=snap)

        assert exc_info.value.error_code == ErrorCode.VALIDATION_SCHEMA_INVALID

    def test_system_catalog_objects_recognized(self) -> None:
        from unsql.sql.validator import is_system_catalog_object

        assert is_system_catalog_object("information_schema")
        assert is_system_catalog_object("information_schema.tables")
        assert is_system_catalog_object("mysql")
        assert is_system_catalog_object("mysql.user")
        assert is_system_catalog_object("performance_schema")
        assert is_system_catalog_object("pg_catalog.pg_class")
        assert is_system_catalog_object("sys.all_tables")
        assert is_system_catalog_object("dual")
        assert is_system_catalog_object("sqlite_master")
        assert not is_system_catalog_object("my_custom_table")
