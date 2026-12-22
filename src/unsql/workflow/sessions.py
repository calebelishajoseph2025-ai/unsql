"""Audit session listing and read-only transcript replay (D-139, D-93).

Enforces:
- `unsql sessions` lists audit sessions (ID, start, connection, turn count, outcome counts).
- `unsql sessions show <id>` replays the transcript read-only from the audit log.
- Strictly NO resume of execution from past sessions (D-93).
- Conforms to audit storage privacy rules (D-67).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import AuditEvent
from unsql.events.audit import AuditReader


@dataclass(frozen=True)
class SessionSummary:
    """Summary of an audit session (D-139)."""

    session_id: str
    start_time: str
    connection: str
    turn_count: int
    outcome_counts: dict[str, int]


def _summarize_session_events(
    session_id: str,
    events: list[AuditEvent],
) -> SessionSummary:
    """Helper to aggregate start time, connection, and outcomes from events."""
    start_time = events[0].timestamp
    connection = "default"
    turns: dict[str, str] = {}

    for e in events:
        if e.event_type in {"session.started", "connection.opened"}:
            conn_val = e.payload.get("connection") or e.payload.get("dsn")
            if conn_val:
                connection = str(conn_val)

        if e.turn_id:
            curr_state = turns.get(e.turn_id, "RUNNING")
            if e.event_type == "machine.state":
                state = e.payload.get("to")
                if state in {
                    "TURN_SUCCEEDED",
                    "TURN_FAILED",
                    "CANCELLED",
                    "STEP_FAILED",
                }:
                    curr_state = str(state)
            if e.event_type == "turn.completed":
                curr_state = e.payload.get("outcome", curr_state)
            turns[e.turn_id] = curr_state

    outcome_counts: dict[str, int] = {}
    for state in turns.values():
        if state in {"TURN_SUCCEEDED", "Success"}:
            outcome_counts["succeeded"] = outcome_counts.get("succeeded", 0) + 1
        elif state in {"TURN_FAILED", "STEP_FAILED", "Failed"}:
            outcome_counts["failed"] = outcome_counts.get("failed", 0) + 1
        elif state in {"CANCELLED", "Cancelled"}:
            outcome_counts["cancelled"] = outcome_counts.get("cancelled", 0) + 1
        else:
            outcome_counts["other"] = outcome_counts.get("other", 0) + 1

    return SessionSummary(
        session_id=session_id,
        start_time=start_time,
        connection=connection,
        turn_count=len(turns),
        outcome_counts=outcome_counts,
    )


def list_audit_sessions(
    data_dir: Path | str | None = None,
) -> list[SessionSummary]:
    """Scan <user data dir>/audit/*.jsonl and extract SessionSummary for each session."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    audit_dir = base_dir / "audit"
    if not audit_dir.exists():
        return []

    summaries: list[SessionSummary] = []
    log_files = sorted(audit_dir.glob("*.jsonl"))

    for log_path in log_files:
        session_id = log_path.stem
        reader = AuditReader(session_id=session_id, base_dir=audit_dir)
        events = reader.read_all()
        if not events:
            continue

        summaries.append(_summarize_session_events(session_id, events))

    # Sort descending by start_time
    summaries.sort(key=lambda s: s.start_time, reverse=True)
    return summaries


def _format_turn_transcript(
    turn_num: int,
    turn_id: str,
    turn_events: list[AuditEvent],
) -> list[str]:
    """Helper to format a single turn's events into transcript markdown lines."""
    user_prompt = "*No prompt recorded.*"
    terminal_state = "UNKNOWN"
    statements: list[str] = []

    for e in turn_events:
        if e.event_type == "turn.started":
            user_prompt = e.payload.get("user_prompt", user_prompt)
        elif e.event_type == "machine.state":
            state = e.payload.get("to")
            if state in {
                "TURN_SUCCEEDED",
                "TURN_FAILED",
                "CANCELLED",
                "STEP_FAILED",
            }:
                terminal_state = str(state)
        elif e.event_type == "turn.completed":
            terminal_state = str(e.payload.get("outcome", "UNKNOWN"))
        elif e.event_type in {"sql.proposed", "exec.intent"}:
            sql = e.payload.get("sql") or e.payload.get("raw_sql")
            if sql:
                statements.append(sql.strip())

    lines = [
        f"## Turn {turn_num}: `{turn_id}`",
        f"- **Status**: `{terminal_state}`",
        f"- **User Prompt**: {user_prompt}",
    ]
    if statements:
        lines.append("- **Proposed / Executed Statements**:")
        for sql in statements:
            lines.extend(["```sql", sql, "```"])
    else:
        lines.append("- *No statements executed during this turn.*")
    lines.append("")
    return lines


def get_session_transcript(
    session_id: str,
    data_dir: Path | str | None = None,
) -> str:
    """Reconstruct a read-only transcript from session audit log (D-139, D-93)."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    audit_dir = base_dir / "audit"
    log_path = audit_dir / f"{session_id}.jsonl"
    if not log_path.exists():
        msg = f"Audit log for session '{session_id}' not found."
        raise FileNotFoundError(msg)

    reader = AuditReader(session_id=session_id, base_dir=audit_dir)
    events = reader.read_all()
    if not events:
        return f"# Session Transcript: `{session_id}`\n\n*Log is empty.*"

    start_time = events[0].timestamp
    connection = "default"
    for e in events:
        if e.event_type in {"session.started", "connection.opened"}:
            conn_val = e.payload.get("connection") or e.payload.get("dsn")
            if conn_val:
                connection = str(conn_val)
                break

    lines: list[str] = [
        f"# Session Transcript: `{session_id}`",
        "",
        "## Overview",
        f"- **Session**: `{session_id}`",
        f"- **Started**: {start_time}",
        f"- **Connection**: `{connection}`",
        f"- **Total Events**: {len(events)}",
        "",
        "---",
        "",
    ]

    # Group events by turn
    turns_order: list[str] = []
    events_by_turn: dict[str, list[AuditEvent]] = {}
    for e in events:
        if e.turn_id:
            if e.turn_id not in events_by_turn:
                turns_order.append(e.turn_id)
                events_by_turn[e.turn_id] = []
            events_by_turn[e.turn_id].append(e)

    if not turns_order:
        lines.append("*No interactive turns recorded in this session.*")
    else:
        for idx, turn_id in enumerate(turns_order, start=1):
            turn_lines = _format_turn_transcript(
                turn_num=idx,
                turn_id=turn_id,
                turn_events=events_by_turn[turn_id],
            )
            lines.extend(turn_lines)

    return "\n".join(lines)


def format_sessions_table(sessions: list[SessionSummary]) -> str:
    """Format a list of SessionSummary objects into a human-readable table."""
    if not sessions:
        return "No audit sessions found."

    header = (
        f"{'SESSION ID':<26}  {'START TIME':<20}  {'CONNECTION':<18}  {'TURNS':<6}  {'OUTCOMES'}"
    )
    sep = "-" * len(header)
    rows: list[str] = [header, sep]

    for s in sessions:
        outcomes_str = " ".join(f"{k}={v}" for k, v in s.outcome_counts.items())
        rows.append(
            f"{s.session_id:<26}  {s.start_time[:19]:<20}  "
            f"{s.connection:<18}  {s.turn_count:<6}  {outcomes_str}"
        )

    return "\n".join(rows)
