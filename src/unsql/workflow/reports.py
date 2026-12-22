"""Deterministic turn report generation purely from AuditEvents (D-138).

Enforces:
- Deterministic rendering to <user data dir>/reports/<turn_id>.md.
- Never written by a model.
- Contains only facts recorded in audit events (D-67): request, plan, executed SQL,
  policy decisions, approvals, observed effects, verification results, undo availability,
  and unexecuted/skipped steps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import AuditEvent
from unsql.events.audit import AuditReader, ReconstructedStep


@dataclass
class _StepReportContext:
    approvals: dict[str, str] = field(default_factory=dict)
    executions: dict[str, str] = field(default_factory=dict)
    verifications: dict[str, str] = field(default_factory=dict)
    undos: dict[str, str] = field(default_factory=dict)


def _process_step_event(
    e: AuditEvent,
    step: ReconstructedStep,
    ctx: _StepReportContext,
) -> None:
    """Helper to process step-specific events for turn reporting."""
    step.events.append(e)
    step_id = e.step_id or ""

    if e.event_type in {"sql.proposed", "exec.intent"}:
        step.proposed_sql = e.payload.get("sql") or e.payload.get("raw_sql")
    elif e.event_type in {"policy.evaluated", "policy.decision"}:
        step.risk_class = e.payload.get("risk_class")
        step.policy_effect = e.payload.get("effect")
        step.policy_reason = e.payload.get("reason")
    elif e.event_type == "approval.granted":
        step.approval_granted = True
        approver = e.payload.get("approver", "unknown")
        ctx.approvals[step_id] = f"Approved by {approver}"
    elif e.event_type == "approval.denied":
        step.approval_granted = False
        reason = e.payload.get("reason", "denied")
        ctx.approvals[step_id] = f"Denied: {reason}"
    elif e.event_type == "approval.resolved":
        step.approval_granted = bool(e.payload.get("approved"))
        ctx.approvals[step_id] = "Approved" if step.approval_granted else "Denied"
    elif e.event_type in {"execution.completed", "exec.outcome"}:
        step.executed = True
        status = e.payload.get("status", "ok")
        rows = e.payload.get("rows_affected", 0)
        dur = e.payload.get("duration_ms", e.payload.get("execution_time_ms", 0.0))
        step.outcome = str(status)
        ctx.executions[step_id] = f"Status: {status} | Rows affected: {rows} | Duration: {dur}ms"
    elif e.event_type in {"verification.completed", "exec.verification"}:
        verified = e.payload.get("verified", e.payload.get("passed", False))
        ctx.verifications[step_id] = "Verified successfully" if verified else "Verification failed"
    elif e.event_type == "undo.recorded":
        avail = e.payload.get("undo_available", False)
        reason = e.payload.get("reason", "")
        ctx.undos[step_id] = (
            f"Undo available ({reason})" if avail else f"Undo not available ({reason})"
        )


def render_turn_report_markdown(
    turn_id: str,
    session_id: str,
    events: list[AuditEvent],
) -> str:
    """Render a deterministic turn report from raw or reconstructed AuditEvents."""
    turn_events = [e for e in events if e.turn_id == turn_id]

    started_at: str | None = None
    completed_at: str | None = None
    terminal_state: str = "UNKNOWN"
    user_prompt: str = "*No prompt recorded.*"
    plan_info: str = "*No plan recorded.*"

    steps_dict: dict[str, ReconstructedStep] = {}
    ctx = _StepReportContext()

    for e in turn_events:
        if started_at is None:
            started_at = e.timestamp
        completed_at = e.timestamp

        if e.event_type == "turn.started":
            user_prompt = e.payload.get("user_prompt", user_prompt)
        elif e.event_type == "plan.proposed":
            plan_info = f"Plan {e.plan_id} with {e.payload.get('step_count', 0)} step(s)"
        elif e.event_type == "plan.created":
            step_count = e.payload.get("step_count", 0)
            atomicity = e.payload.get("atomicity", "per_step")
            plan_info = f"Plan with {step_count} step(s) (atomicity: {atomicity})"
        elif e.event_type == "turn.completed":
            terminal_state = str(e.payload.get("outcome", "UNKNOWN"))
        elif e.event_type == "machine.state":
            state = e.payload.get("to")
            if state in {
                "TURN_SUCCEEDED",
                "TURN_FAILED",
                "CANCELLED",
                "UNKNOWN",
                "STEP_FAILED",
            }:
                terminal_state = str(state)

        if e.step_id:
            step = steps_dict.setdefault(e.step_id, ReconstructedStep(step_id=e.step_id))
            _process_step_event(e, step, ctx)

    lines: list[str] = [
        f"# Turn Report: {turn_id}",
        "",
        "## Overview",
        f"- **Session ID**: `{session_id}`",
        f"- **Status**: `{terminal_state}`",
        f"- **Started**: {started_at or 'N/A'}",
        f"- **Completed**: {completed_at or 'N/A'}",
        f"- **Steps Tracked**: {len(steps_dict)}",
        "",
        "## User Request",
        f"> {user_prompt}",
        "",
        "## Plan",
        f"- {plan_info}",
        "",
        "## Statement History",
    ]

    if not steps_dict:
        lines.append("- *No statements executed during this turn.*")
    else:
        for step_id, step in steps_dict.items():
            decision = f"{step.policy_effect or 'N/A'} ({step.policy_reason or 'None'})"
            lines.extend(
                [
                    "",
                    f"### Step `{step_id}`",
                    f"- **Risk Class**: {step.risk_class or 'unknown'}",
                    f"- **Policy Decision**: {decision}",
                    f"- **Approval Status**: {ctx.approvals.get(step_id, 'Not required / None')}",
                    f"- **Execution**: {ctx.executions.get(step_id, 'Not executed')}",
                    f"- **Verification**: {ctx.verifications.get(step_id, 'None')}",
                    f"- **Undo Availability**: {ctx.undos.get(step_id, 'None')}",
                ]
            )
            if step.proposed_sql:
                lines.extend(
                    [
                        "- **Executed SQL**:",
                        "```sql",
                        step.proposed_sql.strip(),
                        "```",
                    ]
                )

    lines.append("")
    return "\n".join(lines)


def generate_and_save_turn_report(
    turn_id: str,
    session_id: str,
    data_dir: Path | str | None = None,
) -> Path:
    """Read session audit log, reconstruct turn, and save report markdown (D-138)."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    audit_dir = base_dir / "audit"
    reports_dir = base_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    reader = AuditReader(session_id=session_id, base_dir=audit_dir)
    events = reader.read_all()

    report_content = render_turn_report_markdown(
        turn_id=turn_id,
        session_id=session_id,
        events=events,
    )

    out_file = reports_dir / f"{turn_id}.md"
    out_file.write_text(report_content, encoding="utf-8")
    return out_file
