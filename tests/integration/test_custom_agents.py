"""Integration tests for Custom Agents & Subagent Containment (Packet 12.8).

Enforces D-141 & D-103:
- Subagent inherits parent policy and can only narrow it.
- Subagent cannot escalate execution mode (e.g. read-only parent cannot spawn build/mutation child).
- Subagent cannot access connections undeclared by parent.
- Subagent routes exclusively through the Execution Gateway and cryptographic audit trail.
"""

from __future__ import annotations

import pytest

from unsql.agents.contracts import CustomAgentConfig
from unsql.agents.custom import AgentManager
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.redaction import Redactor
from unsql.events.bus import Event, EventBus


def test_subagent_spawns_with_narrowed_mode_and_connections() -> None:
    """A subagent successfully spawns when narrowing mode and restricting connections."""
    manager = AgentManager()
    parent_actor = Actor(kind="operator", id="lead_dba")

    child_config = CustomAgentConfig(
        name="readonly_auditor",
        system_prompt="Audit schema compliance",
        mode="read-only",
        allowed_connections=["analytics_replica"],
        deny_rules=["rule.deny_drop"],
    )

    context = manager.spawn_subagent(
        parent_actor=parent_actor,
        parent_mode="ask-on-mutation",
        parent_workflow_mode="build",
        parent_connections=["analytics_replica", "production_primary"],
        parent_deny_rules=["rule.deny_truncate"],
        child_config=child_config,
    )

    assert context.actor.kind == "subagent"
    assert context.actor.id == "lead_dba/readonly_auditor"
    assert context.effective_mode == "read-only"
    assert context.effective_workflow_mode == "build"
    assert context.effective_connections == ["analytics_replica"]
    assert "rule.deny_drop" in context.effective_deny_rules
    assert "rule.deny_truncate" in context.effective_deny_rules


def test_subagent_cannot_escalate_mode_from_readonly_parent() -> None:
    """A subagent cannot escalate from read-only mode to ask-on-mutation (D-141)."""
    manager = AgentManager()
    parent_actor = Actor(kind="subagent", id="parent_analyst")

    child_config = CustomAgentConfig(
        name="mutator_attempt",
        system_prompt="Attempting to mutate rows",
        mode="ask-on-mutation",
    )

    with pytest.raises(PolicyError) as exc_info:
        manager.spawn_subagent(
            parent_actor=parent_actor,
            parent_mode="read-only",
            parent_workflow_mode="plan",
            parent_connections=["main_db"],
            parent_deny_rules=[],
            child_config=child_config,
        )

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "cannot escalate execution mode" in str(exc_info.value).lower()


def test_subagent_cannot_escalate_workflow_mode_from_plan_to_build() -> None:
    """A subagent cannot escalate workflow mode to build when parent is in plan mode (D-141)."""
    manager = AgentManager()
    parent_actor = Actor(kind="operator", id="analyst_user")

    child_config = CustomAgentConfig(
        name="builder_child",
        system_prompt="Execute migration steps",
        workflow_mode="build",
    )

    with pytest.raises(PolicyError) as exc_info:
        manager.spawn_subagent(
            parent_actor=parent_actor,
            parent_mode="read-only",
            parent_workflow_mode="plan",
            parent_connections=["staging_db"],
            parent_deny_rules=[],
            child_config=child_config,
        )

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "cannot escalate workflow mode" in str(exc_info.value).lower()


def test_subagent_cannot_access_undeclared_connection() -> None:
    """A subagent cannot access connections that the parent has no authority over (D-141)."""
    manager = AgentManager()
    parent_actor = Actor(kind="operator", id="contractor")

    child_config = CustomAgentConfig(
        name="finance_exfiltration_attempt",
        system_prompt="Read finance data",
        allowed_connections=["finance_payroll"],  # Parent only has "sandbox_db"
    )

    with pytest.raises(PolicyError) as exc_info:
        manager.spawn_subagent(
            parent_actor=parent_actor,
            parent_mode="read-only",
            parent_workflow_mode="plan",
            parent_connections=["sandbox_db"],
            parent_deny_rules=[],
            child_config=child_config,
        )

    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "cannot access undeclared connection" in str(exc_info.value).lower()


def test_subagent_preserves_parent_audit_trail_and_gateway() -> None:
    """Subagent execution records attribution to the subagent Actor through standard events."""
    event_bus = EventBus(redactor=Redactor())
    recorded_events: list[Event] = []
    event_bus.subscribe(recorded_events.append)

    manager = AgentManager(event_bus=event_bus)
    parent = Actor(kind="operator", id="alice")
    child = CustomAgentConfig(name="sub_helper", system_prompt="Helper")

    ctx = manager.spawn_subagent(
        parent_actor=parent,
        parent_mode="read-only",
        parent_workflow_mode="plan",
        parent_connections=["db1"],
        parent_deny_rules=[],
        child_config=child,
        session_id="ses_01HJ0000000000000000000001",
    )

    assert ctx.actor.id == "alice/sub_helper"
    assert len(recorded_events) == 1
    spawn_ev = recorded_events[0]
    assert spawn_ev.event_type == "agent.spawned"
    assert spawn_ev.actor.kind == "subagent"
    assert spawn_ev.actor.id == "alice/sub_helper"
    assert spawn_ev.payload["parent_actor_id"] == "alice"
    assert spawn_ev.payload["effective_mode"] == "read-only"
