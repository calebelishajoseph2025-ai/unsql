"""Unit tests for Phase 6 Packet 6.1: Plan DAG & Result References.

Enforces:
- Stable step IDs and explicit dependency tracking (D-91, D-92).
- Cycle detection (direct, indirect, and self-cycles) (INV-04).
- Deterministic topological ordering of ready steps.
- Cascade invalidation of dependent steps upon prerequisite failure.
- Result reference parsing and deterministic resolution: {"ref": "<step_id>.<column>[<row>]"}.
- Plan completeness and maximum step limits.
- Step groups preservation for UI (Exit Criterion 7).
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import (
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
)
from unsql.domain.ids import PlanID, StepID
from unsql.runtime.dag import (
    PlanCycleError,
    PlanDAG,
    PlanValidationError,
    ResultReference,
    resolve_parameter_references,
    resolve_result_reference,
)


def make_dummy_step(
    step_id: str,
    dependencies: list[str] | None = None,
    consumes_prior_results: bool = False,
    group_id: str | None = None,
    group_label: str | None = None,
) -> PlanStep:
    return PlanStep(
        step_id=step_id,
        category="bounded_write",
        purpose=f"Test purpose for {step_id}",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="row_exists", parameters={"table": "users"})],
        dependencies=dependencies or [],
        consumes_prior_results=consumes_prior_results,
        group_id=group_id,
        group_label=group_label,
    )


def make_plan(steps: list[PlanStep], atomicity: str = "per_step") -> Plan:
    return Plan(
        plan_id=PlanID.generate().value,
        schema_fingerprint="0" * 64,
        assumptions=["Test assumption"],
        atomicity=atomicity,  # type: ignore[arg-type]
        failure_policy="stop_on_first_error",
        steps=steps,
    )


def test_linear_dag_topological_sort() -> None:
    """Linear dependency chain (s1 -> s2 -> s3) preserves exact order."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value

    s1 = make_dummy_step(s1_id)
    s2 = make_dummy_step(s2_id, dependencies=[s1_id])
    s3 = make_dummy_step(s3_id, dependencies=[s2_id])

    plan = make_plan([s3, s1, s2])  # purposefully unsorted in list
    dag = PlanDAG(plan)

    ordered = dag.topological_order()
    ordered_ids = [s.step_id for s in ordered]
    assert ordered_ids == [s1_id, s2_id, s3_id]


def test_diamond_dag_topological_sort() -> None:
    """Diamond graph (s1 -> s2, s3 -> s4) executes s1 first and s4 last."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value
    s4_id = StepID.generate().value

    s1 = make_dummy_step(s1_id)
    s2 = make_dummy_step(s2_id, dependencies=[s1_id])
    s3 = make_dummy_step(s3_id, dependencies=[s1_id])
    s4 = make_dummy_step(s4_id, dependencies=[s2_id, s3_id])

    plan = make_plan([s4, s3, s2, s1])
    dag = PlanDAG(plan)

    ordered = dag.topological_order()
    ordered_ids = [s.step_id for s in ordered]

    assert ordered_ids[0] == s1_id
    assert ordered_ids[-1] == s4_id
    assert set(ordered_ids[1:3]) == {s2_id, s3_id}


def test_direct_cycle_rejection() -> None:
    """Direct circular dependency (A -> B -> A) raises PlanCycleError."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = make_dummy_step(s1_id, dependencies=[s2_id])
    s2 = make_dummy_step(s2_id, dependencies=[s1_id])

    plan = make_plan([s1, s2])
    dag = PlanDAG(plan)

    with pytest.raises(PlanCycleError, match="cycle"):
        dag.topological_order()


def test_indirect_cycle_rejection() -> None:
    """Indirect circular dependency (A -> B -> C -> A) raises PlanCycleError."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value

    s1 = make_dummy_step(s1_id, dependencies=[s3_id])
    s2 = make_dummy_step(s2_id, dependencies=[s1_id])
    s3 = make_dummy_step(s3_id, dependencies=[s2_id])

    plan = make_plan([s1, s2, s3])
    dag = PlanDAG(plan)

    with pytest.raises(PlanCycleError, match="cycle"):
        dag.topological_order()


def test_self_dependency_rejection() -> None:
    """Self-referencing dependency (A -> A) raises PlanCycleError."""
    s1_id = StepID.generate().value
    s1 = make_dummy_step(s1_id, dependencies=[s1_id])

    plan = make_plan([s1])
    dag = PlanDAG(plan)

    with pytest.raises(PlanCycleError, match=r"cycle|self"):
        dag.topological_order()


def test_missing_dependency_rejection() -> None:
    """Referencing non-existent step_id raises PlanValidationError."""
    s1_id = StepID.generate().value
    ghost_id = StepID.generate().value

    s1 = make_dummy_step(s1_id, dependencies=[ghost_id])
    plan = make_plan([s1])
    dag = PlanDAG(plan)

    with pytest.raises(PlanValidationError, match=r"unknown|missing"):
        dag.validate_completeness()


def test_ready_steps_and_cascade_invalidation() -> None:
    """Ready steps advance as dependencies complete; failure blocks dependents."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value
    s3_id = StepID.generate().value

    s1 = make_dummy_step(s1_id)
    s2 = make_dummy_step(s2_id, dependencies=[s1_id])
    s3 = make_dummy_step(s3_id, dependencies=[s2_id])

    plan = make_plan([s1, s2, s3])
    dag = PlanDAG(plan)

    # Initial state: only s1 is ready
    assert dag.get_ready_step_ids(completed=set(), failed=set()) == [s1_id]

    # After s1 completes: s2 becomes ready
    assert dag.get_ready_step_ids(completed={s1_id}, failed=set()) == [s2_id]

    # If s2 fails: s3 is downstream and blocked (cascade invalidation)
    blocked = dag.get_blocked_step_ids(failed_or_unknown={s2_id})
    assert blocked == {s3_id}
    # No more steps ready
    assert dag.get_ready_step_ids(completed={s1_id}, failed={s2_id}) == []


def test_result_reference_parsing_and_resolution() -> None:
    """Result reference parses format and extracts value from prior step result (D-92)."""
    s1_id = StepID.generate().value
    ref_str = f"{s1_id}.user_id[0]"

    ref = ResultReference.parse(ref_str)
    assert ref is not None
    assert ref.step_id == s1_id
    assert ref.column == "user_id"
    assert ref.row_index == 0

    mock_results = {
        s1_id: {
            "status": "success",
            "rows": [{"user_id": 42, "username": "alice"}],
        }
    }

    resolved = resolve_result_reference(ref_str, mock_results)
    assert resolved == 42


def test_result_reference_resolution_errors() -> None:
    """Result reference resolution fails closed on missing step, column, or out-of-bounds row."""
    s1_id = StepID.generate().value
    ref_str = f"{s1_id}.user_id[0]"

    # 1. Step not present in results
    with pytest.raises(ValueError, match=r"not found|unexecuted"):
        resolve_result_reference(ref_str, {})

    # 2. Step present but failed
    with pytest.raises(ValueError, match="failed"):
        resolve_result_reference(ref_str, {s1_id: {"status": "failed", "rows": []}})

    # 3. Column not found
    with pytest.raises(ValueError, match=r"(?i)column.*not found"):
        resolve_result_reference(
            f"{s1_id}.ghost_col[0]",
            {s1_id: {"status": "success", "rows": [{"user_id": 42}]}},
        )

    # 4. Row index out of range
    with pytest.raises(ValueError, match=r"(?i)row index.*out of range"):
        resolve_result_reference(
            f"{s1_id}.user_id[5]",
            {s1_id: {"status": "success", "rows": [{"user_id": 42}]}},
        )


def test_parameter_references_substitution() -> None:
    """resolve_parameter_references substitutes reference strings with resolved literals."""
    s1_id = StepID.generate().value
    params = {
        "uid": {"ref": f"{s1_id}.user_id[0]"},
        "static_str": "hello",
        "nested": {"target_id": f"{s1_id}.user_id[0]"},
    }
    step_results = {
        s1_id: {
            "status": "success",
            "rows": [{"user_id": 99}],
        }
    }

    resolved = resolve_parameter_references(params, step_results)
    assert resolved["uid"] == 99
    assert resolved["static_str"] == "hello"
    assert resolved["nested"]["target_id"] == 99


def test_step_groups_preservation() -> None:
    """Plan steps retain group_id and group_label for UI and reports (Exit Criterion 7)."""
    s1_id = StepID.generate().value
    s2_id = StepID.generate().value

    s1 = make_dummy_step(s1_id, group_id="grp_setup", group_label="Database Setup")
    s2 = make_dummy_step(
        s2_id,
        dependencies=[s1_id],
        group_id="grp_seed",
        group_label="Seed Initial Data",
    )

    plan = make_plan([s1, s2])
    dag = PlanDAG(plan)

    groups = dag.get_grouped_steps()
    assert "grp_setup" in groups
    assert groups["grp_setup"]["label"] == "Database Setup"
    assert len(groups["grp_setup"]["steps"]) == 1
    assert groups["grp_setup"]["steps"][0].step_id == s1_id

    assert "grp_seed" in groups
    assert groups["grp_seed"]["label"] == "Seed Initial Data"
    assert groups["grp_seed"]["steps"][0].step_id == s2_id


def test_plan_completeness_limit() -> None:
    """Plans with more steps than max_steps raise PlanValidationError."""
    steps = [make_dummy_step(StepID.generate().value) for _ in range(55)]
    plan = make_plan(steps)
    dag = PlanDAG(plan)

    with pytest.raises(PlanValidationError, match="exceeds maximum allowed steps"):
        dag.validate_completeness(max_steps=50)
