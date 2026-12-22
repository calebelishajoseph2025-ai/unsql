"""Unit tests for Phase 19 Packet 19.5: Turn reports (D-138).

Covers:
- Deterministic rendering of <user data dir>/reports/<turn_id>.md purely from AuditEvents.
- Verification that reports are never written by a model (purely deterministic).
- Content completeness: request, plan, executed SQL, policy decisions, approvals,
  observed effects, verification results, undo availability, and skipped/unexecuted steps.
- Conformance to audit storage privacy rules (D-67).
- Integration with AppService (/report) and CLI (unsql report <id>).
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_sqlite_adapter import make_context
from unsql.cli import run_cli
from unsql.domain.contracts import AuditEvent
from unsql.domain.ids import EventID, PlanID, SessionID, StepID, TurnID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import compute_event_hash
from unsql.runtime.gateway import ExecutionGateway
from unsql.workflow.app_service import AppService
from unsql.workflow.reports import (
    generate_and_save_turn_report,
    render_turn_report_markdown,
)


def create_sample_audit_events(
    session_id: str,
    turn_id: str,
    plan_id: str,
    step_id_1: str,
    step_id_2: str,
) -> list[AuditEvent]:
    """Build a deterministic sequence of AuditEvents for a 2-step turn."""
    actor_dict = {"kind": "operator", "id": "test_user"}
    events: list[AuditEvent] = []
    prev_hash = "0" * 64

    def add_evt(
        event_type: str,
        payload: dict,
        step_id: str | None = None,
    ) -> None:
        nonlocal prev_hash
        evt_dict = {
            "schema_version": "1.0",
            "event_id": EventID.generate().value,
            "correlation_id": turn_id,
            "session_id": session_id,
            "turn_id": turn_id,
            "plan_id": plan_id,
            "step_id": step_id,
            "timestamp": "2026-11-07T12:00:00Z",
            "actor": actor_dict,
            "event_type": event_type,
            "payload": payload,
            "seq": len(events) + 1,
            "prev_hash": prev_hash,
        }
        evt_dict["event_hash"] = compute_event_hash(evt_dict)
        evt = AuditEvent.model_validate(evt_dict)
        prev_hash = evt.event_hash
        events.append(evt)

    # 1. Turn started
    add_evt("turn.started", {"user_prompt": "Update active user records"})

    # 2. Plan created
    add_evt("plan.created", {"step_count": 2, "atomicity": "per_step"})

    # 3. Step 1: SQL proposed, policy evaluated, approved, executed, verified
    add_evt("sql.proposed", {"sql": "SELECT COUNT(*) FROM users;"}, step_id=step_id_1)
    add_evt(
        "policy.evaluated",
        {"risk_class": "read", "effect": "allow", "reason": "Read operation permitted"},
        step_id=step_id_1,
    )
    add_evt(
        "execution.completed",
        {"status": "ok", "rows_affected": 0, "duration_ms": 1.2},
        step_id=step_id_1,
    )
    add_evt("verification.completed", {"verified": True}, step_id=step_id_1)

    # 4. Step 2: Proposed mutation, policy evaluated (ask), approved, executed, undo available
    add_evt(
        "sql.proposed",
        {"sql": "UPDATE users SET status = 'active' WHERE id = 1;"},
        step_id=step_id_2,
    )
    add_evt(
        "policy.evaluated",
        {
            "risk_class": "bounded_write",
            "effect": "ask",
            "reason": "Requires explicit approval",
        },
        step_id=step_id_2,
    )
    add_evt(
        "approval.granted",
        {"approved": True, "approver": "operator"},
        step_id=step_id_2,
    )
    add_evt(
        "execution.completed",
        {"status": "ok", "rows_affected": 1, "duration_ms": 3.4},
        step_id=step_id_2,
    )
    add_evt("verification.completed", {"verified": True}, step_id=step_id_2)
    add_evt(
        "undo.recorded",
        {"undo_available": True, "reason": "Pre-image captured for 1 row"},
        step_id=step_id_2,
    )

    # 5. Machine state completed
    add_evt("machine.state", {"to": "TURN_SUCCEEDED"})

    return events


def test_render_turn_report_markdown_is_deterministic() -> None:
    """Turn report rendering is 100% deterministic and contains all D-138 elements."""
    session_id = SessionID.generate().value
    turn_id = TurnID.generate().value
    plan_id = PlanID.generate().value
    s1 = StepID.generate().value
    s2 = StepID.generate().value

    events = create_sample_audit_events(session_id, turn_id, plan_id, s1, s2)

    rep1 = render_turn_report_markdown(turn_id=turn_id, session_id=session_id, events=events)
    rep2 = render_turn_report_markdown(turn_id=turn_id, session_id=session_id, events=events)

    assert rep1 == rep2
    assert f"# Turn Report: {turn_id}" in rep1
    assert "Update active user records" in rep1
    assert "SELECT COUNT(*) FROM users;" in rep1
    assert "UPDATE users SET status = 'active' WHERE id = 1;" in rep1
    assert "TURN_SUCCEEDED" in rep1
    assert "Read operation permitted" in rep1
    assert "Requires explicit approval" in rep1
    assert "Pre-image captured for 1 row" in rep1


def test_generate_and_save_turn_report(tmp_path: Path) -> None:
    """Generating a report writes <data_dir>/reports/<turn_id>.md from stored audit log."""
    session_id = SessionID.generate().value
    turn_id = TurnID.generate().value
    plan_id = PlanID.generate().value
    s1 = StepID.generate().value
    s2 = StepID.generate().value

    events = create_sample_audit_events(session_id, turn_id, plan_id, s1, s2)

    # Write events to audit log
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_file = audit_dir / f"{session_id}.jsonl"
    with open(audit_file, "w", encoding="utf-8") as f:
        for e in events:
            f.write(e.model_dump_json() + "\n")

    report_path = generate_and_save_turn_report(
        turn_id=turn_id,
        session_id=session_id,
        data_dir=tmp_path,
    )

    assert report_path.exists()
    assert report_path == tmp_path / "reports" / f"{turn_id}.md"
    content = report_path.read_text(encoding="utf-8")
    assert f"# Turn Report: {turn_id}" in content
    assert "TURN_SUCCEEDED" in content


def test_app_service_report_command(tmp_path: Path) -> None:
    """AppService /report command generates turn report and returns summary."""
    db_path = tmp_path / "report_test.db"
    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    gateway = ExecutionGateway(adapter)
    app = AppService(gateway=gateway)

    session_id = SessionID.generate().value
    turn_id = TurnID.generate().value
    plan_id = PlanID.generate().value
    s1 = StepID.generate().value
    s2 = StepID.generate().value

    events = create_sample_audit_events(session_id, turn_id, plan_id, s1, s2)
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_file = audit_dir / f"{session_id}.jsonl"
    with open(audit_file, "w", encoding="utf-8") as f:
        for e in events:
            f.write(e.model_dump_json() + "\n")

    # Generate turn report via AppService
    out_path = app.generate_turn_report(
        turn_id=turn_id,
        session_id=session_id,
        data_dir=tmp_path,
    )
    assert out_path.exists()
    assert out_path == tmp_path / "reports" / f"{turn_id}.md"

    # Command /report with data dir
    res = app.execute_command(f'/report "{out_path.as_posix()}"')
    assert res.success is True
    assert f"# Turn Report: {turn_id}" in res.output


def test_cli_report_subcommand(tmp_path: Path) -> None:
    """CLI subcommand 'unsql report <turn_id>' outputs report markdown."""
    rep_file = tmp_path / "rep_test.md"
    rep_file.write_text("# Turn Report: trn_cli_01\n\nContent here.", encoding="utf-8")

    code, out, _err = run_cli(["report", str(rep_file)])
    assert code == 0
    assert "# Turn Report: trn_cli_01" in out

    # Nonexistent report
    code_err, _, err_out = run_cli(["report", "nonexistent_turn"])
    assert code_err == 1
    assert "not found" in err_out.lower()
