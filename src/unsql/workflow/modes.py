"""Plan and build workflow modes, mode management, and two-axis status (D-115).

Enforces:
- plan mode: ReadOnly policy mode + plan-file output; no mutation, no programmable execution
- build mode: last chosen non-ReadOnly mode (default: ask-on-mutation)
- Tab / /mode plan|build toggles workflow mode
- Two-axis status data:
  1. access: read-only | read-write | schema (enforced by database vs policy)
  2. approvals: read-only | ask-on-mutation | ask-on-elevated-risk (under plan vs build)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from unsql.policy.managed import (
    ManagedPolicy,
    ManagedPolicyStatus,
    clamp_mode_to_floor,
)
from unsql.policy.modes import ExecutionMode

WorkflowMode = Literal["plan", "build"]
TwoAxisAccess = Literal["read-only", "read-write", "schema"]
EnforcedBy = Literal["database", "policy"]


@dataclass(frozen=True)
class TwoAxisStatus:
    """Two-axis status line facts (D-115).

    Axis 1: access (level of access allowed, and whether enforced by database or policy)
    Axis 2: approvals (the active policy approval mode and workflow mode)
    """

    access: TwoAxisAccess
    access_enforced_by: EnforcedBy
    policy_mode: ExecutionMode
    workflow_mode: WorkflowMode

    def summary(self) -> str:
        """Render concise human-readable two-axis status line."""
        return (
            f"access: {self.access} ({self.access_enforced_by}) | "
            f"approvals: {self.policy_mode} ({self.workflow_mode})"
        )


class WorkflowModeManager:
    """Manages workflow mode transitions between plan and build (D-115)."""

    def __init__(
        self,
        initial_mode: WorkflowMode = "plan",
        initial_policy_mode: ExecutionMode = "ask-on-mutation",
        managed_policy: ManagedPolicy | None = None,
    ) -> None:
        self.workflow_mode: WorkflowMode = initial_mode
        self._last_non_readonly_mode: ExecutionMode = (
            initial_policy_mode if initial_policy_mode != "read-only" else "ask-on-mutation"
        )
        self.managed_policy = managed_policy

    def set_workflow_mode(self, mode: WorkflowMode) -> None:
        """Switch workflow mode directly to 'plan' or 'build'."""
        self.workflow_mode = mode

    def set_policy_mode(self, mode: ExecutionMode) -> None:
        """Set underlying policy mode, updating workflow mode and restoring defaults."""
        floor = self.managed_policy.min_mode if self.managed_policy else None
        clamped = clamp_mode_to_floor(mode, floor)

        if clamped == "read-only":
            self.workflow_mode = "plan"
        else:
            self._last_non_readonly_mode = clamped
            self.workflow_mode = "build"

    def toggle(self) -> WorkflowMode:
        """Toggle between plan and build modes (e.g. on Tab or /mode)."""
        if self.workflow_mode == "plan":
            self.workflow_mode = "build"
        else:
            self.workflow_mode = "plan"
        return self.workflow_mode

    def get_effective_policy_mode(self) -> ExecutionMode:
        """Determine effective runtime policy mode based on workflow state and managed policy."""
        if (
            self.managed_policy is not None
            and self.managed_policy.status == ManagedPolicyStatus.INVALID
        ):
            return "read-only"

        floor = self.managed_policy.min_mode if self.managed_policy else None

        if self.workflow_mode == "plan":
            return "read-only"

        return clamp_mode_to_floor(self._last_non_readonly_mode, floor)

    def compute_two_axis_status(
        self,
        *,
        read_only_connection: bool = False,
    ) -> TwoAxisStatus:
        """Compute the current two-axis status facts (D-115)."""
        effective_policy = self.get_effective_policy_mode()

        if read_only_connection:
            access: TwoAxisAccess = "read-only"
            enforced_by: EnforcedBy = "database"
        elif effective_policy == "read-only":
            access = "read-only"
            enforced_by = "policy"
        else:
            access = "read-write"
            enforced_by = "policy"

        return TwoAxisStatus(
            access=access,
            access_enforced_by=enforced_by,
            policy_mode=effective_policy,
            workflow_mode=self.workflow_mode,
        )
