"""Unit tests for SQL statement analysis, resource extraction, and risk classification.

Tests D-20, D-76, D-78, D-79, D-80, D-83, D-121, and INV-04.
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
from unsql.sql.analyzer import (
    analyze_statement,
    compute_action_fingerprint,
    compute_parameter_digest,
)
from unsql.sql.parser import parse_statement


def _mock_snapshot(with_trigger: bool = False) -> SchemaSnapshot:
    """Create a mock SchemaSnapshot with users table (id PK, email unique) and optional trigger."""
    cid = ConnectionID.generate().value
    cols = [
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
    constraints = [
        TableConstraint(name="pk_users", type="primary_key", columns=["id"]),
        TableConstraint(name="uq_users_email", type="unique", columns=["email"]),
    ]
    indexes = [
        TableIndex(name="idx_users_email", columns=["email"], unique=True, partial=False),
    ]
    tbl = TableMetadata(
        name="users",
        row_level_security=False,
        columns=cols,
        constraints=constraints,
        indexes=indexes,
        object_fingerprint="a" * 64,
    )
    triggers: list[TriggerMetadata] = []
    if with_trigger:
        triggers.append(
            TriggerMetadata(
                name="tr_users_audit",
                table_name="users",
                timing="after",
                events=["update"],
                source_hash="b" * 64,
                object_fingerprint="c" * 64,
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


class TestDigestsAndActionFingerprints:
    """Verify deterministic parameter digest and action fingerprinting (D-83)."""

    def test_parameter_digest_deterministic(self) -> None:
        p1 = {"b": 2, "a": 1}
        p2 = {"a": 1, "b": 2}
        assert compute_parameter_digest(p1) == compute_parameter_digest(p2)
        assert compute_parameter_digest(None) == compute_parameter_digest({})

    def test_action_fingerprint_changes_with_any_component(self) -> None:
        stmt_fp = "1" * 64
        param_d1 = "2" * 64
        param_d2 = "3" * 64
        targets = ["users"]

        af1 = compute_action_fingerprint(stmt_fp, param_d1, targets)
        af2 = compute_action_fingerprint(stmt_fp, param_d2, targets)
        af3 = compute_action_fingerprint("9" * 64, param_d1, targets)
        af4 = compute_action_fingerprint(stmt_fp, param_d1, ["orders"])

        assert len(af1) == 64
        assert af1 != af2
        assert af1 != af3
        assert af1 != af4


class TestStatementClassificationAndResources:
    """Verify statement kind classification and read/write resource extraction."""

    @pytest.mark.invariant("INV-04", "positive")
    def test_select_classification_and_cte_exclusion(self) -> None:
        sql = (
            "WITH recent_users AS (SELECT id FROM users WHERE id > :min_id) "
            "SELECT recent_users.id, orders.total FROM recent_users "
            "JOIN orders ON recent_users.id = orders.user_id;"
        )
        stmt = parse_statement(sql)
        analyzed = analyze_statement(stmt, parameters={"min_id": 10})

        assert analyzed.parsed_kind == "select"
        assert analyzed.risk_class == "read"
        assert analyzed.write_resources == []
        # CTE name 'recent_users' must not be reported as external read resource
        assert "recent_users" not in analyzed.read_resources
        assert "orders" in analyzed.read_resources
        assert "users" in analyzed.read_resources
        assert analyzed.analysis_confidence == "full"
        assert analyzed.preview_rollback_safe is True

    @pytest.mark.invariant("INV-04", "positive")
    def test_insert_values_bounded_write(self) -> None:
        sql = "INSERT INTO users (name, email) VALUES (:name, :email);"
        stmt = parse_statement(sql)
        analyzed = analyze_statement(stmt, parameters={"name": "Alice", "email": "a@example.com"})

        assert analyzed.parsed_kind == "insert"
        assert analyzed.risk_class == "bounded_write"
        assert analyzed.write_resources == ["users"]
        assert len(analyzed.resolved_targets) == 1
        assert analyzed.resolved_targets[0].name == "users"

    @pytest.mark.invariant("INV-04", "positive")
    def test_insert_select_is_broad_write(self) -> None:
        sql = "INSERT INTO users_archive SELECT * FROM users;"
        stmt = parse_statement(sql)
        analyzed = analyze_statement(stmt)

        assert analyzed.parsed_kind == "insert"
        assert analyzed.risk_class == "broad_write"
        assert analyzed.write_resources == ["users_archive"]
        assert "users" in analyzed.read_resources

    @pytest.mark.invariant("INV-04", "positive")
    def test_sqlite_readonly_pragma_classification(self) -> None:
        stmt = parse_statement("PRAGMA table_info(users);")
        analyzed = analyze_statement(stmt)
        assert analyzed.parsed_kind == "administrative"
        assert analyzed.risk_class == "read"

        stmt2 = parse_statement("PRAGMA foreign_keys = OFF;")
        analyzed2 = analyze_statement(stmt2)
        assert analyzed2.parsed_kind == "administrative"
        assert analyzed2.risk_class == "privileged"


class TestBoundedWriteProofD80:
    """Verify D-80 bounded-write proof logic against schema primary and unique keys."""

    @pytest.mark.invariant("INV-04", "positive")
    def test_update_proved_bounded_by_primary_key(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 42}, schema_snapshot=snap
        )

        assert analyzed.parsed_kind == "update"
        assert analyzed.risk_class == "bounded_write"
        assert analyzed.scope_evidence is not None
        assert analyzed.scope_evidence["bounded_by"] == "primary_key"
        assert analyzed.scope_evidence["key_columns"] == ["id"]

    @pytest.mark.invariant("INV-04", "positive")
    def test_update_proved_bounded_by_unique_constraint(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE email = :email;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "email": "b@example.com"}, schema_snapshot=snap
        )

        assert analyzed.parsed_kind == "update"
        assert analyzed.risk_class == "bounded_write"
        assert analyzed.scope_evidence is not None
        assert analyzed.scope_evidence["bounded_by"] in ("unique_constraint", "unique_index")

    @pytest.mark.invariant("INV-04", "negative")
    def test_update_on_non_key_column_is_broad_write(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET email = :email WHERE name = :name;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "email": "b@example.com"}, schema_snapshot=snap
        )

        assert analyzed.parsed_kind == "update"
        assert analyzed.risk_class == "broad_write"

    @pytest.mark.invariant("INV-04", "negative")
    def test_update_with_or_fails_bounded_proof(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id OR email = :email;")
        analyzed = analyze_statement(stmt, schema_snapshot=snap)

        assert analyzed.risk_class == "broad_write"
        assert any("OR" in f for f in analyzed.validation_findings)

    @pytest.mark.invariant("INV-04", "negative")
    def test_update_with_subquery_fails_bounded_proof(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = (SELECT 1);")
        analyzed = analyze_statement(stmt, schema_snapshot=snap)

        assert analyzed.risk_class == "broad_write"
        assert any("subquery" in f.lower() for f in analyzed.validation_findings)

    @pytest.mark.invariant("INV-04", "negative")
    def test_update_without_where_is_broad_write(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name;")
        analyzed = analyze_statement(stmt, schema_snapshot=snap)

        assert analyzed.risk_class == "broad_write"
        assert any("No WHERE clause" in f for f in analyzed.validation_findings)

    @pytest.mark.invariant("INV-04", "negative")
    def test_d121_trigger_forces_broad_write(self) -> None:
        """Target table with triggers cannot be bounded write (D-121)."""
        snap = _mock_snapshot(with_trigger=True)
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(stmt, schema_snapshot=snap)

        assert analyzed.risk_class == "broad_write"
        assert any("triggers" in f.lower() for f in analyzed.validation_findings)


class TestFunctionAllowlistD79:
    """Verify function allow-list and explicit deny-list enforcement (D-79)."""

    @pytest.mark.invariant("INV-04", "positive")
    def test_allowed_functions_pass(self) -> None:
        stmt = parse_statement(
            "SELECT count(*), max(id), upper(name), coalesce(name, 'anon') FROM users;"
        )
        analyzed = analyze_statement(stmt)
        assert analyzed.risk_class == "read"
        assert analyzed.analysis_confidence == "full"

    @pytest.mark.invariant("INV-04", "negative")
    def test_explicitly_denied_function_fails_closed(self) -> None:
        stmt = parse_statement("SELECT load_extension('malicious.so');")
        analyzed = analyze_statement(stmt)
        assert analyzed.risk_class == "unknown"
        assert analyzed.analysis_confidence == "opaque"
        assert any("Explicitly denied" in f for f in analyzed.validation_findings)

    @pytest.mark.invariant("INV-04", "negative")
    def test_unlisted_unknown_function_fails_closed(self) -> None:
        stmt = parse_statement("SELECT unknown_magic_function(name) FROM users;")
        analyzed = analyze_statement(stmt)
        assert analyzed.risk_class == "unknown"
        assert analyzed.analysis_confidence == "opaque"
        assert any("allow-list" in f for f in analyzed.validation_findings)


class TestSecurityFailClosedCases:
    """Verify transaction control, dynamic SQL, and destructive DDL classifications."""

    @pytest.mark.invariant("INV-04", "negative")
    def test_transaction_control_fails_closed_as_unknown(self) -> None:
        stmt = parse_statement("BEGIN TRANSACTION;")
        analyzed = analyze_statement(stmt)
        assert analyzed.parsed_kind == "transaction_control"
        assert analyzed.risk_class == "unknown"
        assert analyzed.analysis_confidence == "opaque"

    @pytest.mark.invariant("INV-04", "negative")
    def test_dynamic_sql_fails_closed_as_unknown(self) -> None:
        stmt = parse_statement("EXECUTE IMMEDIATE 'DROP TABLE users';")
        analyzed = analyze_statement(stmt)
        assert analyzed.parsed_kind == "dynamic_or_unknown"
        assert analyzed.risk_class == "unknown"
        assert analyzed.analysis_confidence == "opaque"

    @pytest.mark.invariant("INV-04", "positive")
    def test_ddl_risk_classification(self) -> None:
        create_stmt = parse_statement("CREATE TABLE orders (id INTEGER PRIMARY KEY);")
        assert analyze_statement(create_stmt).risk_class == "structural"

        drop_stmt = parse_statement("DROP TABLE orders;")
        assert analyze_statement(drop_stmt).risk_class == "destructive_structural"

        alter_drop = parse_statement("ALTER TABLE users DROP COLUMN name;")
        assert analyze_statement(alter_drop).risk_class == "destructive_structural"
