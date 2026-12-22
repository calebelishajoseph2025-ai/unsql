"""Unit tests for ExecutionModes and TrustedSession grants.

Tests PROMPT.md §8, D-81, D-82, and INV-07.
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
from unsql.domain.ids import ConnectionID
from unsql.policy.broker import TrustedSessionManager
from unsql.policy.modes import evaluate_mode_policy
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def _mock_snapshot() -> SchemaSnapshot:
    cid = ConnectionID.generate().value
    cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="name", data_type="TEXT", nullable=True, default_value=None, sensitive=False
        ),
    ]
    tbl = TableMetadata(
        name="users",
        row_level_security=False,
        columns=cols,
        constraints=[TableConstraint(name="pk_users", type="primary_key", columns=["id"])],
        indexes=[TableIndex(name="pk_idx", columns=["id"], unique=True, partial=False)],
        object_fingerprint="1" * 64,
    )
    return SchemaSnapshot(
        connection_id=cid,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[tbl],
        views=[],
        triggers=[],
        routines=[],
    )


class TestExecutionModes:
    """Verify read-only, ask-on-mutation, and ask-on-elevated-risk modes."""

    @pytest.mark.invariant("INV-07", "negative")
    def test_read_only_mode_allows_reads_and_denies_mutations(self) -> None:
        snap = _mock_snapshot()
        read_stmt = parse_statement("SELECT id, name FROM users;")
        analyzed_read = analyze_statement(read_stmt)
        dec_read = evaluate_mode_policy(analyzed_read, mode="read-only")
        assert dec_read.effect == "allow"

        write_stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed_write = analyze_statement(
            write_stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        dec_write = evaluate_mode_policy(analyzed_write, mode="read-only")
        assert dec_write.effect == "deny"
        assert dec_write.winning_rule_id == "mode.read_only.mutation_denied"

    @pytest.mark.invariant("INV-07", "positive")
    def test_ask_on_mutation_mode_asks_all_mutations(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        dec = evaluate_mode_policy(analyzed, mode="ask-on-mutation")
        assert dec.effect == "ask"
        assert dec.required_approval_type == "simple"

    @pytest.mark.invariant("INV-07", "positive")
    def test_ask_on_elevated_risk_allows_bounded_and_asks_broad(self) -> None:
        snap = _mock_snapshot()
        bounded_stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed_bounded = analyze_statement(
            bounded_stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        dec_bounded = evaluate_mode_policy(analyzed_bounded, mode="ask-on-elevated-risk")
        assert dec_bounded.effect == "allow"

        broad_stmt = parse_statement("UPDATE users SET name = :name;")
        analyzed_broad = analyze_statement(broad_stmt, parameters={"name": "Bob"})
        dec_broad = evaluate_mode_policy(analyzed_broad, mode="ask-on-elevated-risk")
        assert dec_broad.effect == "ask"
        assert dec_broad.required_approval_type == "simple"


class TestTrustedSessionLimitsAndMandatoryFreshApproval:
    """Verify TrustedSession limits and mandatory fresh approval for destructive actions."""

    @pytest.mark.invariant("INV-07", "positive")
    def test_trusted_session_permits_bounded_write_within_limits(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )

        mgr = TrustedSessionManager(default_duration_seconds=100.0, default_uses=2)
        t0 = 5000.0
        mgr.grant(analyzed.statement_fingerprint, risk_class="bounded_write", now=t0)

        # First use -> allowed
        dec1 = evaluate_mode_policy(
            analyzed, mode="ask-on-mutation", trusted_session=mgr, now=t0 + 10.0
        )
        assert dec1.effect == "allow"
        assert dec1.winning_rule_id == "mode.trusted_session_grant"

        # Second use -> allowed
        dec2 = evaluate_mode_policy(
            analyzed, mode="ask-on-mutation", trusted_session=mgr, now=t0 + 20.0
        )
        assert dec2.effect == "allow"

        # Third use -> uses exhausted, reverts to ask
        dec3 = evaluate_mode_policy(
            analyzed, mode="ask-on-mutation", trusted_session=mgr, now=t0 + 30.0
        )
        assert dec3.effect == "ask"

    @pytest.mark.invariant("INV-07", "negative")
    def test_destructive_operation_always_requires_fresh_typed_approval(self) -> None:
        """Destructive operations always require fresh explicit approval in any mode."""
        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        mgr = TrustedSessionManager()

        for mode in ("ask-on-mutation", "ask-on-elevated-risk"):
            dec = evaluate_mode_policy(analyzed, mode=mode, trusted_session=mgr)
            assert dec.effect == "ask"
            assert dec.required_approval_type == "typed_confirmation"
