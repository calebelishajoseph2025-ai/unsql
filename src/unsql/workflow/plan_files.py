"""Plan file rendering, storage, and fingerprint verification (D-137).

Enforces:
- Deterministic rendering to <user data dir>/plans/<plan_id>.md (readable) and .json (machine).
- Schema fingerprint verification on plan approval in build mode.
- Regeneration under schema drift rules (PROMPT.md §6.2).
- Plan approval does not bypass individual statement policy and approval (INV-02).
"""

from __future__ import annotations

import json
from pathlib import Path

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Plan, PlanStep
from unsql.runtime.recovery import load_active_workflow, write_active_workflow  # noqa: F401


def render_plan_markdown(plan: Plan) -> str:
    """Render a validated plan to deterministic, human-readable Markdown."""
    lines: list[str] = [
        f"# Plan: {plan.plan_id}",
        "",
        "## Overview",
        f"- **Schema Version**: {plan.schema_version}",
        f"- **Schema Fingerprint**: `{plan.schema_fingerprint}`",
        f"- **Atomicity Strategy**: {plan.atomicity}",
        f"- **Failure Policy**: {plan.failure_policy}",
        f"- **Total Steps**: {len(plan.steps)}",
        "",
        "## Assumptions",
    ]

    if plan.assumptions:
        for assumption in plan.assumptions:
            lines.append(f"- {assumption}")
    else:
        lines.append("- *No assumptions declared.*")

    lines.extend(
        [
            "",
            "## Steps Summary",
            "| Step ID | Category | Purpose | Targets | Dependencies |",
            "|---|---|---|---|---|",
        ]
    )

    for step in plan.steps:
        targets_str = ", ".join(f"{t.name} ({t.kind})" for t in step.targets) or "None"
        deps_str = ", ".join(step.dependencies) or "None"
        lines.append(
            f"| `{step.step_id}` | {step.category} | {step.purpose} | {targets_str} | {deps_str} |"
        )

    lines.extend(["", "## Detailed Steps"])

    for step in plan.steps:
        targets_str = ", ".join(f"{t.name} ({t.kind})" for t in step.targets) or "None"
        deps_str = ", ".join(step.dependencies) or "None"
        pre_str = ", ".join(step.preconditions) or "None"
        post_items = [
            f"{p.type}({p.parameters})" if hasattr(p, "type") else str(p)
            for p in step.postconditions
        ]
        post_str = ", ".join(post_items) or "None"
        writes_str = ", ".join(step.declared_write_set or ()) or "None"

        lines.extend(
            [
                "",
                f"### Step `{step.step_id}`: {step.purpose}",
                f"- **Category**: {step.category}",
                f"- **Targets**: {targets_str}",
                f"- **Dependencies**: {deps_str}",
                f"- **Preconditions**: {pre_str}",
                f"- **Postconditions**: {post_str}",
                f"- **Declared Write Set**: {writes_str}",
                f"- **Consumes Prior Results**: {step.consumes_prior_results}",
            ]
        )

        if step.preview:
            lines.extend(
                [
                    "- **Preview Effect**:",
                    f"  - status: {step.preview.status}",
                    f"  - rows affected: {step.preview.total_rows_affected}",
                    f"  - observed: {step.preview.is_observed}",
                ]
            )

    lines.append("")
    return "\n".join(lines)


def render_plan_json(plan: Plan) -> str:
    """Render a validated plan to deterministic canonical JSON with sorted keys."""
    data = plan.model_dump(mode="json")
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def write_plan_files(
    plan: Plan,
    data_dir: Path | str | None = None,
) -> tuple[Path, Path]:
    """Write plan to <data_dir>/plans/<plan_id>.md and .json deterministically."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    plans_dir = base_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)

    md_path = plans_dir / f"{plan.plan_id}.md"
    json_path = plans_dir / f"{plan.plan_id}.json"

    md_content = render_plan_markdown(plan)
    json_content = render_plan_json(plan)

    md_path.write_text(md_content, encoding="utf-8")
    json_path.write_text(json_content, encoding="utf-8")

    return md_path, json_path


def load_plan_from_file(
    path_or_id: str | Path,
    data_dir: Path | str | None = None,
) -> Plan:
    """Load a Plan object from a .json file path or plan ID."""
    candidate_path = Path(path_or_id)
    if candidate_path.exists() and candidate_path.is_file():
        target_path = candidate_path
    else:
        base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
        plan_id_str = str(path_or_id).removesuffix(".json").removesuffix(".md")
        target_path = base_dir / "plans" / f"{plan_id_str}.json"

    if not target_path.exists():
        raise FileNotFoundError(f"Plan file not found: {target_path}")

    raw_json = target_path.read_text(encoding="utf-8")
    return Plan.model_validate_json(raw_json)


def verify_plan_fingerprint(
    plan: Plan,
    current_fingerprint: str,
) -> tuple[bool, str | None]:
    """Check if the plan's schema fingerprint matches the live database schema (D-137).

    Returns:
        (True, None) if fingerprints match.
        (False, error_message) if schema drift is detected.
    """
    if plan.schema_fingerprint == current_fingerprint:
        return True, None

    return (
        False,
        f"Schema drift detected: plan was created against schema fingerprint "
        f"'{plan.schema_fingerprint}', but live schema fingerprint is "
        f"'{current_fingerprint}'. Affected steps must be regenerated (PROMPT.md §6.2).",
    )


def identify_drifted_steps(
    plan: Plan,
    modified_objects: set[str],
) -> list[PlanStep]:
    """Identify which steps in a plan are invalidated by schema drift on specific objects."""
    affected: list[PlanStep] = []
    for step in plan.steps:
        target_names = {t.name for t in step.targets}
        write_names = set(step.declared_write_set or ())
        if target_names.intersection(modified_objects) or write_names.intersection(
            modified_objects
        ):
            affected.append(step)
    return affected
