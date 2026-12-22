"""Deterministic policy evaluation and rule matching engine.

Enforces PROMPT.md §8, D-81, D-82, INV-06, and INV-07.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from unsql.domain.contracts import AnalyzedStatement, PolicyDecision, RiskClass
from unsql.policy.classifier import RiskAssessment, classify_statement_risk


@dataclass(frozen=True)
class PolicyRule:
    """Configurable policy rule with matching criteria and precedence (D-81)."""

    id: str
    effect: Literal["allow", "ask", "deny"]
    reason: str
    # 1=hard, 2=managed, 3=explicit_deny, 4=session, 5=connection, 6=project, 7=user, 8=default
    level: int = 7
    actor: str | None = None
    interface: str | None = None
    engine: str | None = None
    connection: str | None = None
    database: str | None = None
    schema: str | None = None
    object: str | None = None
    statement_kind: str | None = None
    risk_class: RiskClass | None = None
    environment_tag: str | None = None

    def specificity(self) -> int:
        """Count of non-wildcard match fields (D-81)."""
        fields = [
            self.actor,
            self.interface,
            self.engine,
            self.connection,
            self.database,
            self.schema,
            self.object,
            self.statement_kind,
            self.risk_class,
            self.environment_tag,
        ]
        return sum(1 for f in fields if f is not None and f != "*")

    def matches(self, ctx: EvaluationContext, analyzed: AnalyzedStatement, target: str) -> bool:
        """Determine if all non-wildcard criteria match the evaluation context and statement."""
        checks: tuple[tuple[str | None, str], ...] = (
            (self.actor, ctx.actor),
            (self.interface, ctx.interface),
            (self.engine, ctx.engine),
            (self.connection, ctx.connection),
            (self.database, ctx.database),
            (self.schema, ctx.schema),
            (self.object, target),
            (self.statement_kind, analyzed.parsed_kind),
            (self.environment_tag, ctx.environment_tag),
        )
        for rule_val, ctx_val in checks:
            if rule_val and rule_val != "*" and rule_val.lower() != ctx_val.lower():
                return False
        return not (self.risk_class and self.risk_class != analyzed.risk_class)


@dataclass(frozen=True)
class EvaluationContext:
    """Contextual dimension values for policy rule evaluation (§8.1)."""

    actor: str = "operator"
    interface: str = "cli"
    engine: str = "sqlite"
    connection: str = "default"
    database: str = "main"
    schema: str = "public"
    environment_tag: str = "development"
    read_only_connection: bool = False
    session_grants: dict[str, Any] = field(default_factory=dict)


_EFFECT_RESTRICTIVENESS: dict[str, int] = {
    "deny": 3,
    "ask": 2,
    "allow": 1,
}

_SAFE_DEFAULT_RULES: list[PolicyRule] = [
    PolicyRule(
        id="default.read_allow",
        effect="allow",
        reason="Reads are allowed by default",
        level=8,
        risk_class="read",
    ),
    PolicyRule(
        id="default.bounded_write_ask",
        effect="ask",
        reason="Bounded writes require approval by default",
        level=8,
        risk_class="bounded_write",
    ),
    PolicyRule(
        id="default.broad_write_ask",
        effect="ask",
        reason="Broad writes require approval by default",
        level=8,
        risk_class="broad_write",
    ),
    PolicyRule(
        id="default.structural_ask",
        effect="ask",
        reason="Structural DDL requires approval by default",
        level=8,
        risk_class="structural",
    ),
    PolicyRule(
        id="default.destructive_structural_ask",
        effect="ask",
        reason="Destructive DDL requires typed approval by default",
        level=8,
        risk_class="destructive_structural",
    ),
    PolicyRule(
        id="default.privileged_ask",
        effect="ask",
        reason="Privileged operations require typed approval by default",
        level=8,
        risk_class="privileged",
    ),
    PolicyRule(
        id="default.programmable_definition_ask",
        effect="ask",
        reason="Programmable definitions require approval by default (D-117)",
        level=8,
        risk_class="programmable_definition",
    ),
    PolicyRule(
        id="default.programmable_execution_ask",
        effect="ask",
        reason="Programmable executions require approval by default (D-117, D-123)",
        level=8,
        risk_class="programmable_execution",
    ),
    PolicyRule(
        id="default.unknown_deny",
        effect="deny",
        reason="Unknown or dynamic constructs are denied by default",
        level=8,
        risk_class="unknown",
    ),
]


def _check_hard_invariants(
    analyzed: AnalyzedStatement,
    assessment: RiskAssessment,
    ctx: EvaluationContext,
) -> PolicyDecision | None:
    """Evaluate Level 1 Hard Invariants (INV-04, INV-06, PROMPT.md §7.1, §7.3)."""
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    targets = analyzed.write_resources or analyzed.read_resources or ["*"]

    # Hard Invariant: Unknown / dynamic is unconditionally denied
    if assessment.risk_class == "unknown":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="deny",
            winning_rule_id="hard_invariant.unknown_denied",
            competing_deny_rule_id=None,
            reason=(
                "Unknown, dynamic, or unparseable constructs are unconditionally denied "
                "(INV-04, PROMPT.md §7.1)"
            ),
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # Hard Invariant: Read-only connection blocks mutating statements
    if ctx.read_only_connection and assessment.risk_class != "read":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="deny",
            winning_rule_id="hard_invariant.read_only_connection",
            competing_deny_rule_id=None,
            reason="Connection is configured in read-only mode; mutating actions are blocked",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # Hard Invariant: MCP actors cannot execute programmable definitions/executions (D-117)
    actor_kind = (ctx.actor or "").lower()
    interface_kind = (ctx.interface or "").lower()
    is_mcp = actor_kind == "mcp" or actor_kind.startswith("mcp:") or interface_kind == "mcp"
    if is_mcp and assessment.risk_class in (
        "programmable_definition",
        "programmable_execution",
    ):
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="deny",
            winning_rule_id="hard_invariant.mcp_programmable_denied",
            competing_deny_rule_id=None,
            reason=("Programmable definitions and executions are denied for MCP actors (D-117)"),
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    if is_mcp and assessment.risk_class == "privileged":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="deny",
            winning_rule_id="hard_invariant.mcp_privileged_denied",
            competing_deny_rule_id=None,
            reason="Privileged operations are denied for MCP actors (D-117)",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    return None


def evaluate_policy(
    analyzed: AnalyzedStatement,
    *,
    custom_rules: list[PolicyRule] | None = None,
    context: EvaluationContext | None = None,
    assessment: RiskAssessment | None = None,
) -> PolicyDecision:
    """Evaluate policy deterministically per PROMPT.md §8, D-81, D-82, and INV-06."""
    ctx = context or EvaluationContext()
    ass = assessment or classify_statement_risk(analyzed)

    hard_decision = _check_hard_invariants(analyzed, ass, ctx)
    if hard_decision is not None:
        return hard_decision

    all_rules: list[PolicyRule] = list(custom_rules or []) + _SAFE_DEFAULT_RULES
    target_names = analyzed.write_resources or analyzed.read_resources or ["*"]

    matching_rules: list[PolicyRule] = []
    for r in all_rules:
        for t in target_names:
            if r.matches(ctx, analyzed, t):
                matching_rules.append(r)
                break

    if not matching_rules:
        matching_rules = [
            PolicyRule(
                id="default.fallback_deny",
                effect="deny",
                reason="No matching rule found; safe default is deny",
                level=8,
            )
        ]

    def rule_sort_key(rule: PolicyRule) -> tuple[int, int, int]:
        return (
            rule.level,
            -rule.specificity(),
            -_EFFECT_RESTRICTIVENESS.get(rule.effect, 0),
        )

    sorted_rules = sorted(matching_rules, key=rule_sort_key)
    winning_rule = sorted_rules[0]

    competing_deny_id: str | None = None
    if winning_rule.effect != "deny":
        for r in sorted_rules[1:]:
            if r.effect == "deny":
                competing_deny_id = r.id
                break

    if winning_rule.effect == "deny":
        approval_type: Literal["none", "simple", "typed_confirmation"] = "none"
    elif winning_rule.effect == "allow":
        approval_type = "none"
    else:  # ask
        approval_type = "typed_confirmation" if ass.requires_typed_confirmation else "simple"

    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return PolicyDecision(
        step_id=analyzed.step_id,
        effect=winning_rule.effect,
        winning_rule_id=winning_rule.id,
        competing_deny_rule_id=competing_deny_id,
        reason=winning_rule.reason,
        required_approval_type=approval_type,
        action_fingerprint=analyzed.action_fingerprint,
        target_resources=target_names,
        decision_time=now_iso,
    )
