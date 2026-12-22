"""Agent Manager & Subagent Containment Runtime (Packet 12.8, D-141, D-103).

Enforces:
- Subagent inherits parent policy and can only narrow it.
- Never escalate mode or workflow mode.
- Cannot access undeclared connections.
- Strict attribution in the cryptographic audit trail.
"""

from __future__ import annotations

from typing import Any

from unsql.agents.contracts import CustomAgentConfig, SubagentContext
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.events.bus import Event, EventBus
from unsql.policy.modes import ExecutionMode
from unsql.workflow.modes import WorkflowMode

_MODE_HIERARCHY: dict[ExecutionMode, int] = {
    "read-only": 1,
    "ask-on-elevated-risk": 2,
    "ask-on-mutation": 3,
}


class AgentManager:
    """Manages custom agent templates and enforces subagent containment boundaries (D-141)."""

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self.event_bus = event_bus
        self._configs: dict[str, CustomAgentConfig] = {}

    def register_agent(self, config: CustomAgentConfig) -> None:
        """Register a reusable named agent template."""
        self._configs[config.name] = config

    def get_agent(self, name: str) -> CustomAgentConfig | None:
        """Retrieve registered agent configuration by name."""
        return self._configs.get(name)

    def spawn_subagent(  # noqa: PLR0913, PLR0917
        self,
        parent_actor: Actor,
        parent_mode: ExecutionMode,
        parent_workflow_mode: WorkflowMode,
        parent_connections: list[str],
        parent_deny_rules: list[str],
        child_config: CustomAgentConfig,
        session_id: str | None = None,
        step_id: str | None = None,
        turn_id: str | None = None,
    ) -> SubagentContext:
        """Spawn and contain a subagent under strict inheritance rules (D-141)."""
        # 1. Mode escalation check
        if child_config.mode is not None:
            child_lvl = _MODE_HIERARCHY.get(child_config.mode, 3)
            parent_lvl = _MODE_HIERARCHY.get(parent_mode, 1)
            if child_lvl > parent_lvl:
                raise PolicyError(
                    message=(
                        f"Subagent '{child_config.name}' cannot escalate execution mode "
                        f"from '{parent_mode}' to '{child_config.mode}' (D-141)"
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                )
            effective_mode: ExecutionMode = child_config.mode
        else:
            effective_mode = parent_mode

        # 2. Workflow mode escalation check
        if parent_workflow_mode == "plan" and child_config.workflow_mode == "build":
            raise PolicyError(
                message=(
                    f"Subagent '{child_config.name}' cannot escalate workflow mode "
                    f"to 'build' while parent is in 'plan' mode (D-141)"
                ),
                error_code=ErrorCode.POLICY_DENIED,
            )
        effective_wf_mode: WorkflowMode = child_config.workflow_mode or parent_workflow_mode

        # 3. Connection restriction check
        if child_config.allowed_connections:
            for conn in child_config.allowed_connections:
                if conn not in parent_connections:
                    raise PolicyError(
                        message=(
                            f"Subagent '{child_config.name}' cannot access undeclared connection "
                            f"'{conn}' not held by parent (D-141)"
                        ),
                        error_code=ErrorCode.POLICY_DENIED,
                    )
            effective_connections = list(child_config.allowed_connections)
        else:
            effective_connections = list(parent_connections)

        # 4. Deny rules union
        effective_deny = sorted(set(parent_deny_rules).union(child_config.deny_rules))

        # 5. Cryptographic identity & lineage
        child_actor = Actor(kind="subagent", id=f"{parent_actor.id}/{child_config.name}")

        context = SubagentContext(
            actor=child_actor,
            effective_mode=effective_mode,
            effective_workflow_mode=effective_wf_mode,
            effective_connections=effective_connections,
            effective_deny_rules=effective_deny,
            system_prompt=child_config.system_prompt,
            model=child_config.model,
            parent_actor=parent_actor,
        )

        # 6. Audit Trail Emission
        if self.event_bus is not None:
            audit_payload: dict[str, Any] = {
                "child_agent": child_config.name,
                "parent_actor_id": parent_actor.id,
                "effective_mode": effective_mode,
                "effective_workflow_mode": effective_wf_mode,
                "connections": effective_connections,
                "deny_rules_count": len(effective_deny),
            }
            sid = session_id or "ses_01HJ0000000000000000000000"
            self.event_bus.publish(
                Event(
                    event_type="agent.spawned",
                    payload=audit_payload,
                    actor=child_actor,
                    correlation_id=sid,
                    session_id=sid,
                    step_id=step_id,
                    turn_id=turn_id,
                )
            )

        return context
