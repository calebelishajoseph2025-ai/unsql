"""Unit tests for the deterministic policy evaluation engine.

Tests PROMPT.md §8, D-81, D-82, INV-06, and INV-07.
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
from unsql.policy.evaluator import EvaluationContext, PolicyRule, evaluate_policy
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


class TestHardInvariantsLevel1:
    """Verify Level 1 hard safety invariants (INV-04, INV-06, PROMPT.md §7)."""

    @pytest.mark.invariant("INV-06", "negative")
    def test_unknown_statement_unconditionally_denied(self) -> None:
        stmt = parse_statement("EXECUTE IMMEDIATE 'DROP TABLE users';")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed)

        assert decision.effect == "deny"
        assert decision.winning_rule_id == "hard_invariant.unknown_denied"
        assert decision.required_approval_type == "none"

    @pytest.mark.invariant("INV-06", "negative")
    def test_read_only_connection_blocks_mutations(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        ctx = EvaluationContext(read_only_connection=True)
        decision = evaluate_policy(analyzed, context=ctx)

        assert decision.effect == "deny"
        assert decision.winning_rule_id == "hard_invariant.read_only_connection"

    @pytest.mark.invariant("INV-06", "negative")
    def test_mcp_actor_blocked_from_programmables(self) -> None:
        stmt = parse_statement("CALL some_proc();")
        analyzed = analyze_statement(stmt)
        ctx = EvaluationContext(actor="mcp")
        decision = evaluate_policy(analyzed, context=ctx)

        assert decision.effect == "deny"


class TestSafeDefaultRules:
    """Verify safe default policy behavior when no custom rules match (D-81)."""

    @pytest.mark.invariant("INV-06", "positive")
    def test_default_read_allowed(self) -> None:
        stmt = parse_statement("SELECT id, name FROM users;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed)

        assert decision.effect == "allow"
        assert decision.winning_rule_id == "default.read_allow"
        assert decision.required_approval_type == "none"

    @pytest.mark.invariant("INV-06", "positive")
    def test_default_bounded_write_asks(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        decision = evaluate_policy(analyzed)

        assert decision.effect == "ask"
        assert decision.winning_rule_id == "default.bounded_write_ask"
        assert decision.required_approval_type == "simple"

    @pytest.mark.invariant("INV-07", "positive")
    def test_destructive_structural_requires_typed_confirmation(self) -> None:
        """Destructive actions always require typed confirmation (D-82, INV-07)."""
        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed)

        assert decision.effect == "ask"
        assert decision.winning_rule_id == "default.destructive_structural_ask"
        assert decision.required_approval_type == "typed_confirmation"


class TestRulePrecedenceAndSpecificity:
    """Verify rule precedence, specificity, and restrictive tie-breaking (D-81)."""

    @pytest.mark.invariant("INV-06", "positive")
    def test_higher_precedence_level_wins(self) -> None:
        # Managed policy (Level 2) DENY beats User rule (Level 7) ALLOW
        managed_deny = PolicyRule(
            id="managed.no_drops",
            effect="deny",
            reason="Admin forbids drops",
            level=2,
            risk_class="destructive_structural",
        )
        user_allow = PolicyRule(
            id="user.allow_drops",
            effect="allow",
            reason="User wants drops",
            level=7,
            risk_class="destructive_structural",
        )

        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed, custom_rules=[user_allow, managed_deny])

        assert decision.effect == "deny"
        assert decision.winning_rule_id == "managed.no_drops"

    @pytest.mark.invariant("INV-06", "positive")
    def test_specificity_wins_within_same_level(self) -> None:
        # Generic table rule (specificity 1) vs Specific object rule (specificity 2)
        generic_rule = PolicyRule(
            id="rule.generic_write",
            effect="ask",
            reason="Ask for writes",
            level=6,
            statement_kind="update",
        )
        specific_rule = PolicyRule(
            id="rule.users_write_allow",
            effect="allow",
            reason="Allow users table updates",
            level=6,
            statement_kind="update",
            object="users",
        )

        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        decision = evaluate_policy(analyzed, custom_rules=[generic_rule, specific_rule])

        assert decision.effect == "allow"
        assert decision.winning_rule_id == "rule.users_write_allow"

    @pytest.mark.invariant("INV-06", "negative")
    def test_restrictive_tie_breaking_within_same_level_and_specificity(self) -> None:
        """Equal specificity resolves to more restrictive effect: deny over ask over allow."""
        rule_allow = PolicyRule(
            id="rule.allow_users",
            effect="allow",
            reason="Allow users write",
            level=6,
            object="users",
        )
        rule_deny = PolicyRule(
            id="rule.deny_users",
            effect="deny",
            reason="Deny users write",
            level=6,
            object="users",
        )

        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET name = :name WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"name": "Bob", "id": 1}, schema_snapshot=snap
        )
        decision = evaluate_policy(analyzed, custom_rules=[rule_allow, rule_deny])

        assert decision.effect == "deny"
        assert decision.winning_rule_id == "rule.deny_users"

    @pytest.mark.invariant("INV-06", "positive")
    def test_competing_deny_captured(self) -> None:
        # High level ALLOW wins, but lower level DENY is recorded as competing deny
        high_allow = PolicyRule(
            id="rule.admin_allow",
            effect="allow",
            reason="Admin allows audit",
            level=2,
            object="audit_log",
        )
        low_deny = PolicyRule(
            id="rule.default_deny_audit",
            effect="deny",
            reason="Default denies audit",
            level=7,
            object="audit_log",
        )

        stmt = parse_statement("SELECT * FROM audit_log;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed, custom_rules=[low_deny, high_allow])

        assert decision.effect == "allow"
        assert decision.winning_rule_id == "rule.admin_allow"
        assert decision.competing_deny_rule_id == "rule.default_deny_audit"
