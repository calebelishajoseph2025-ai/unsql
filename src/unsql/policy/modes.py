"""Execution modes and TrustedSession grants.

Enforces PROMPT.md §8, D-81, D-82, and INV-07:
- read-only
- ask-on-mutation
- ask-on-elevated-risk
- TrustedSession limits and expiring fingerprint grants
- Mandatory fresh approval for destructive operations
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from unsql.domain.contracts import AnalyzedStatement, PolicyDecision
from unsql.policy.broker import TrustedSessionManager
from unsql.policy.classifier import RiskAssessment, classify_statement_risk

ExecutionMode = Literal["read-only", "ask-on-mutation", "ask-on-elevated-risk"]


def _evaluate_read_only(
    analyzed: AnalyzedStatement,
    ass: RiskAssessment,
    targets: list[str],
    now_iso: str,
) -> PolicyDecision:
    if ass.risk_class == "read":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="allow",
            winning_rule_id="mode.read_only.read_allow",
            competing_deny_rule_id=None,
            reason="Read allowed in read-only mode",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )
    return PolicyDecision(
        step_id=analyzed.step_id,
        effect="deny",
        winning_rule_id="mode.read_only.mutation_denied",
        competing_deny_rule_id=None,
        reason="All mutations are denied in read-only mode (INV-07)",
        required_approval_type="none",
        action_fingerprint=analyzed.action_fingerprint,
        target_resources=targets,
        decision_time=now_iso,
    )


def evaluate_mode_policy(  # noqa: PLR0913
    analyzed: AnalyzedStatement,
    mode: ExecutionMode = "ask-on-mutation",
    *,
    schema_fingerprint: str = "0" * 64,
    assessment: RiskAssessment | None = None,
    trusted_session: TrustedSessionManager | None = None,
    now: float | None = None,
) -> PolicyDecision:
    """Evaluate policy under a specific ExecutionMode and active TrustedSession.

    Enforces INV-07:
    - In read-only mode, mutations are denied.
    - Destructive operations always require fresh explicit approval.
    - TrustedSession grants cover only bounded-write and structural operations.
    """
    ass = assessment or classify_statement_risk(analyzed)
    targets = analyzed.write_resources or analyzed.read_resources or ["*"]
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Hard invariant: unknown or dynamic is unconditionally denied
    if ass.risk_class == "unknown":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="deny",
            winning_rule_id="mode.unknown_denied",
            competing_deny_rule_id=None,
            reason="Unknown or dynamic constructs are denied in all modes (INV-04, PROMPT.md §7.1)",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # 2. Mode: read-only
    if mode == "read-only":
        return _evaluate_read_only(analyzed, ass, targets, now_iso)

    # 3. Read statements are allowed in all remaining modes
    if ass.risk_class == "read":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="allow",
            winning_rule_id="mode.read_allowed",
            competing_deny_rule_id=None,
            reason="Read allowed by policy",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # 4. Check active TrustedSession grant (D-82, INV-07)
    if (
        trusted_session is not None
        and ass.risk_class not in (
            "destructive_structural", "privileged",
            "programmable_definition", "programmable_execution",
        )
        and trusted_session.check_and_consume(
            analyzed.statement_fingerprint, ass.risk_class, now=now
        )
    ):
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="allow",
            winning_rule_id="mode.trusted_session_grant",
            competing_deny_rule_id=None,
            reason="Covered by active in-memory TrustedSession grant (D-82)",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # 5. Mode: ask-on-elevated-risk
    if mode == "ask-on-elevated-risk" and ass.risk_class == "bounded_write":
        return PolicyDecision(
            step_id=analyzed.step_id,
            effect="allow",
            winning_rule_id="mode.ask_on_elevated.bounded_allowed",
            competing_deny_rule_id=None,
            reason="Bounded write permitted in ask-on-elevated-risk mode",
            required_approval_type="none",
            action_fingerprint=analyzed.action_fingerprint,
            target_resources=targets,
            decision_time=now_iso,
        )

    # 6. Mode: ask-on-mutation (default) or elevated risk statement
    approval_type: Literal["none", "simple", "typed_confirmation"] = (
        "typed_confirmation" if ass.requires_typed_confirmation else "simple"
    )
    return PolicyDecision(
        step_id=analyzed.step_id,
        effect="ask",
        winning_rule_id=f"mode.{mode}.ask",
        competing_deny_rule_id=None,
        reason=f"Approval required for {ass.risk_class} under {mode} mode",
        required_approval_type=approval_type,
        action_fingerprint=analyzed.action_fingerprint,
        target_resources=targets,
        decision_time=now_iso,
    )
