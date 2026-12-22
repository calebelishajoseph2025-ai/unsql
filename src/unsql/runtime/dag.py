"""Plan DAG modeling, cycle detection, topological sorting, and result references (D-91, D-92).

Enforces:
- Directed Acyclic Graph validation over plan steps.
- Rejection of direct, indirect, and self-referencing cycles (INV-04).
- Deterministic topological ordering of dependency-ready steps.
- Cascade invalidation of dependent steps upon prerequisite failure.
- Result reference parsing and deterministic resolution: {"ref": "<step_id>.<column>[<row>]"}.
- Plan completeness and maximum step limits.
- Step groups preservation for UI and reporting (Exit Criterion 7).
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from unsql.domain.contracts import Plan, PlanStep

_REF_PATTERN = re.compile(r"^(stp_[0-9A-HJ-KM-NP-TV-Z]{26})\.([a-zA-Z0-9_]+)\[(\d+)\]$")


class PlanCycleError(Exception):
    """Raised when circular dependencies exist between plan steps."""


class PlanValidationError(Exception):
    """Raised when plan DAG structure violates completeness or integrity rules."""


@dataclass(frozen=True)
class ResultReference:
    """Parsed result reference to a prior step's executed output (D-92)."""

    step_id: str
    column: str
    row_index: int

    @classmethod
    def parse(cls, raw: str | dict[str, Any]) -> ResultReference | None:
        """Parse raw string or {"ref": "..."} dict into a ResultReference."""
        ref_text = raw.get("ref", "") if isinstance(raw, dict) else raw
        if not isinstance(ref_text, str):
            return None
        match = _REF_PATTERN.match(ref_text.strip())
        if not match:
            return None
        return cls(
            step_id=match.group(1),
            column=match.group(2),
            row_index=int(match.group(3)),
        )

    def format(self) -> str:
        """Format reference back to canonical string representation."""
        return f"{self.step_id}.{self.column}[{self.row_index}]"


def resolve_result_reference(
    ref: str | ResultReference | dict[str, Any],
    step_results: Mapping[str, Any],
) -> Any:
    """Deterministically resolve a result reference from recorded step results (D-92)."""
    parsed = ref if isinstance(ref, ResultReference) else ResultReference.parse(ref)
    if parsed is None:
        msg = f"Invalid result reference format: {ref}"
        raise ValueError(msg)

    if parsed.step_id not in step_results:
        msg = f"Referenced step '{parsed.step_id}' not found in step results / unexecuted"
        raise ValueError(msg)

    res = step_results[parsed.step_id]
    # Check step outcome/status
    status = res.get("status") if isinstance(res, dict) else getattr(res, "status", None)
    outcome = res.get("outcome") if isinstance(res, dict) else getattr(res, "outcome", None)
    if (status and status.lower() in {"failed", "error"}) or (
        outcome and outcome.lower() in {"failed", "error"}
    ):
        msg = f"Referenced step '{parsed.step_id}' failed"
        raise ValueError(msg)

    rows = res.get("rows") if isinstance(res, dict) else getattr(res, "rows", None)
    if rows is None:
        rows = []

    if parsed.row_index < 0 or parsed.row_index >= len(rows):
        msg = (
            f"Step '{parsed.step_id}' row index {parsed.row_index} "
            f"out of range (returned {len(rows)} rows)"
        )
        raise ValueError(msg)

    row = rows[parsed.row_index]
    if not isinstance(row, dict) or parsed.column not in row:
        msg = f"Column '{parsed.column}' not found in step '{parsed.step_id}' result rows"
        raise ValueError(msg)

    return row[parsed.column]


def resolve_parameter_references(
    params: dict[str, Any],
    step_results: Mapping[str, Any],
) -> dict[str, Any]:
    """Recursively resolve result references within execution parameter dictionary."""
    resolved: dict[str, Any] = {}
    for key, val in params.items():
        if isinstance(val, dict):
            if "ref" in val and len(val) == 1:
                resolved[key] = resolve_result_reference(val, step_results)
            else:
                resolved[key] = resolve_parameter_references(val, step_results)
        elif isinstance(val, str) and _REF_PATTERN.match(val.strip()):
            resolved[key] = resolve_result_reference(val, step_results)
        else:
            resolved[key] = val
    return resolved


class PlanDAG:
    """Directed Acyclic Graph over plan steps managing execution dependencies."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self.step_map: dict[str, PlanStep] = {s.step_id: s for s in plan.steps}

    def validate_completeness(self, max_steps: int = 50) -> None:
        """Validate step limits, unknown dependencies, and absence of cycles."""
        if len(self.plan.steps) > max_steps:
            msg = (
                f"Plan step count {len(self.plan.steps)} exceeds maximum allowed steps {max_steps}"
            )
            raise PlanValidationError(msg)

        for step in self.plan.steps:
            for dep_id in step.dependencies:
                if dep_id not in self.step_map:
                    msg = (
                        f"Step '{step.step_id}' has unknown/missing "
                        f"dependency '{dep_id}' not in plan"
                    )
                    raise PlanValidationError(msg)
                if dep_id == step.step_id:
                    msg = f"Step '{step.step_id}' has self-dependency cycle"
                    raise PlanCycleError(msg)

        # Ensure DAG is acyclic
        self.topological_order()

    def topological_order(self) -> list[PlanStep]:
        """Compute valid deterministic topological execution order of plan steps."""
        for step in self.plan.steps:
            if step.step_id in step.dependencies:
                msg = f"Step '{step.step_id}' has self-dependency cycle"
                raise PlanCycleError(msg)

        in_degree: dict[str, int] = {s.step_id: 0 for s in self.plan.steps}
        adj: dict[str, list[str]] = defaultdict(list)

        for step in self.plan.steps:
            for dep_id in step.dependencies:
                if dep_id in self.step_map:
                    adj[dep_id].append(step.step_id)
                    in_degree[step.step_id] += 1

        queue: deque[str] = deque([sid for sid, deg in in_degree.items() if deg == 0])
        ordered: list[PlanStep] = []

        while queue:
            curr_id = queue.popleft()
            ordered.append(self.step_map[curr_id])

            for nxt_id in adj[curr_id]:
                in_degree[nxt_id] -= 1
                if in_degree[nxt_id] == 0:
                    queue.append(nxt_id)

        if len(ordered) < len(self.plan.steps):
            msg = "Circular dependency cycle detected in plan DAG"
            raise PlanCycleError(msg)

        return ordered

    def get_ready_step_ids(
        self,
        completed: set[str],
        failed: set[str],
    ) -> list[str]:
        """Return IDs of steps whose prerequisites have completed and can now execute."""
        blocked = self.get_blocked_step_ids(failed)
        ready: list[str] = []

        for step in self.topological_order():
            sid = step.step_id
            if sid in completed or sid in failed or sid in blocked:
                continue
            if all(dep in completed for dep in step.dependencies):
                ready.append(sid)

        return ready

    def topological_waves(self) -> list[list[str]]:
        """Compute execution waves where each wave contains independent ready steps."""
        completed: set[str] = set()
        waves: list[list[str]] = []
        while len(completed) < len(self.plan.steps):
            ready = self.get_ready_step_ids(completed=completed, failed=set())
            if not ready:
                break
            waves.append(ready)
            completed.update(ready)
        return waves

    def get_blocked_step_ids(self, failed_or_unknown: set[str]) -> set[str]:
        """Return all downstream dependent step IDs that are transitively invalidated."""
        if not failed_or_unknown:
            return set()

        adj: dict[str, list[str]] = defaultdict(list)
        for step in self.plan.steps:
            for dep in step.dependencies:
                adj[dep].append(step.step_id)

        blocked: set[str] = set()
        queue: deque[str] = deque(list(failed_or_unknown))

        while queue:
            curr = queue.popleft()
            for dep_step in adj[curr]:
                if dep_step not in blocked:
                    blocked.add(dep_step)
                    queue.append(dep_step)

        return blocked

    def get_grouped_steps(self) -> dict[str, dict[str, Any]]:
        """Return plan steps organized by group_id for UI presentation (Exit Criterion 7)."""
        groups: dict[str, dict[str, Any]] = {}
        for step in self.plan.steps:
            gid = step.group_id or "default"
            if gid not in groups:
                groups[gid] = {
                    "group_id": gid,
                    "label": step.group_label or gid,
                    "steps": [],
                }
            groups[gid]["steps"].append(step)
        return groups
