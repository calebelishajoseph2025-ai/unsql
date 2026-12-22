"""Deterministic static validation of execution plans and atomicity gate (D-91, INV-04, INV-05).

Enforces:
- Atomicity rules (D-91): all_or_nothing rejected if any step consumes prior results
  or engine lacks transactional DDL.
- Target verification against live grounding or earlier created tables (INV-05).
- Fail-closed rejection of hallucinated targets and unsafe identifiers (INV-04).
- Plan completeness, dependency integrity, and size limits.
"""

from __future__ import annotations

import re

from unsql.domain.contracts import Plan
from unsql.runtime.dag import PlanDAG, PlanValidationError
from unsql.runtime.grounding import GroundingSnapshot
from unsql.sql import is_system_catalog_object

_IDENTIFIER_PATTERN = re.compile(r"^#{0,2}[a-zA-Z_][a-zA-Z0-9_$]*(?:\.[a-zA-Z_][a-zA-Z0-9_$]*)?$")
MAX_IDENTIFIER_LENGTH: int = 128


class PlanValidator:
    """Validates multi-step execution plans against live grounding and safety rules."""

    def __init__(self, max_steps: int = 50) -> None:
        self.max_steps = max_steps

    def validate(self, plan: Plan, grounding: GroundingSnapshot) -> None:
        """Validate plan DAG, atomicity compatibility, identifier safety, and target grounding."""
        # 1. Validate DAG completeness, bounds, and acyclicity
        dag = PlanDAG(plan)
        dag.validate_completeness(max_steps=self.max_steps)

        # 2. Atomicity Gate (D-91)
        if plan.atomicity == "all_or_nothing":
            for step in plan.steps:
                if step.consumes_prior_results:
                    msg = (
                        f"Plan step '{step.step_id}' consumes prior results; "
                        "all_or_nothing execution requires fully prepared inputs. Use 'per_step'."
                    )
                    raise PlanValidationError(msg)

            has_ddl = any(
                s.category in {"structural", "destructive_structural"} for s in plan.steps
            )
            if has_ddl and not grounding.capabilities.ddl_transactions:
                msg = (
                    "Plan contains DDL steps but engine lacks transactional DDL capability; "
                    "cannot guarantee all_or_nothing atomicity. Use 'per_step'."
                )
                raise PlanValidationError(msg)

        # 3. Target verification & topological visibility (INV-04, INV-05)
        available_objects: set[str] = {t.name for t in grounding.schema_snapshot.tables}
        available_objects.update(v.name for v in grounding.schema_snapshot.views)
        available_objects.update(r.name for r in grounding.schema_snapshot.routines)
        available_objects.update(tr.name for tr in grounding.schema_snapshot.triggers)
        available_objects.add("schema")
        available_objects_lower: set[str] = {x.lower() for x in available_objects}

        for step in dag.topological_order():
            for target in step.targets:
                # Check identifier safety
                if (
                    not _IDENTIFIER_PATTERN.match(target.name)
                    or len(target.name) > MAX_IDENTIFIER_LENGTH
                ):
                    msg = f"Unsafe identifier '{target.name}' in plan step '{step.step_id}'"
                    raise PlanValidationError(msg)

                # If this step creates the target, make it visible to subsequent dependent steps
                clean_target = target.name.strip().strip("\"'[]`").lower()
                target_base = clean_target.split(".")[-1]
                target_pkg = clean_target.split(".")[0]
                if (
                    step.category in {"structural", "destructive_structural", "programmable_definition"}
                    or any(kw in step.purpose.lower() for kw in ("create ", "copy ", "into "))
                ):
                    available_objects.add(target.name)
                    available_objects_lower.add(target.name.lower())
                    available_objects_lower.add(clean_target)
                    available_objects_lower.add(target_base)
                elif (
                    clean_target not in available_objects_lower
                    and target_base not in available_objects_lower
                    and target_pkg not in available_objects_lower
                    and not is_system_catalog_object(clean_target)
                    and not is_system_catalog_object(target_base)
                    and not is_system_catalog_object(target_pkg)
                    and not clean_target.startswith("#")
                ):
                    msg = (
                        f"Plan target '{target.name}' of step '{step.step_id}' "
                        f"not found in grounded schema"
                    )
                    if step.category == "read":
                        msg += (
                            " (Note: a 'read' step cannot target a table that has not been created yet! "
                            "Either place the 'structural' CREATE TABLE step BEFORE this 'read' step, or use targets=[] if this step only returns design-suggestion text.)"
                        )
                    raise PlanValidationError(msg)
