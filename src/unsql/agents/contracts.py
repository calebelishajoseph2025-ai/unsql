"""Contracts for Custom Agents and Subagent Containment (Packet 12.8, D-103, D-141)."""

from __future__ import annotations

from dataclasses import dataclass, field

from unsql.domain.contracts import Actor
from unsql.policy.modes import ExecutionMode
from unsql.workflow.modes import WorkflowMode


@dataclass
class CustomAgentConfig:
    """Declarative definition for a custom agent or subagent."""

    name: str
    system_prompt: str
    model: str | None = None
    mode: ExecutionMode | None = None
    workflow_mode: WorkflowMode | None = None
    allowed_connections: list[str] = field(default_factory=list)
    deny_rules: list[str] = field(default_factory=list)
    description: str = ""


@dataclass
class SubagentContext:
    """Operational containment context for an active subagent."""

    actor: Actor
    effective_mode: ExecutionMode
    effective_workflow_mode: WorkflowMode
    effective_connections: list[str]
    effective_deny_rules: list[str]
    system_prompt: str
    model: str | None = None
    parent_actor: Actor | None = None
