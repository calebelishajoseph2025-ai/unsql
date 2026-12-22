"""Unit tests for Phase 19 Packet 19.6: Sessions (D-139, D-93).

Covers:
- `list_audit_sessions`: lists past sessions from audit storage (ID, start, connection,
  turn count, outcome counts).
- `get_session_transcript`: replays the transcript read-only from the audit log
  without resume (D-93).
- Formatting of session summaries and transcripts.
- Integration with AppService (`list_sessions`, `get_session_transcript`, `/sessions`).
- Integration with CLI (`unsql sessions`, `unsql sessions show <id>`).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.cli import run_cli
from unsql.domain.ids import EventID, SessionID, StepID, TurnID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import compute_event_hash
from unsql.runtime.gateway import ExecutionGateway
from unsql.workflow.app_service import AppService
from unsql.workflow.sessions import (
    get_session_transcript,
    list_audit_sessions,
)


def _create_test_session_log(
    audit_dir: Path,
    session_id: str,
    connection_name: str,
    turns: list[dict],
) -> Path:
    """Helper to create a valid audit log file with chained events."""
    audit_dir.mkdir(parents=True, exist_ok=True)
    log_path = audit_dir / f"{session_id}.jsonl"
    events: list[dict] = []
    prev_hash = "0" * 64

    seq = 0
    # Session started event
    seq += 1
    start_evt = {
        "schema_version": "1.0",
        "event_id": EventID.generate().value,
        "correlation_id": session_id,
        "session_id": session_id,
        "turn_id": None,
        "plan_id": None,
        "step_id": None,
        "timestamp": "2026-11-07T10:00:00Z",
        "actor": {"kind": "operator", "id": "test_user"},
        "event_type": "session.started",
        "payload": {"connection": connection_name},
        "seq": seq,
        "prev_hash": prev_hash,
    }
    start_evt["event_hash"] = compute_event_hash(start_evt)
    prev_hash = str(start_evt["event_hash"])
    events.append(start_evt)

    for turn in turns:
        turn_id = turn["turn_id"]
        prompt = turn.get("prompt", "Execute query")
        terminal_state = turn.get("state", "TURN_SUCCEEDED")

        # turn.started
        seq += 1
        t_start = {
            "schema_version": "1.0",
            "event_id": EventID.generate().value,
            "correlation_id": turn_id,
            "session_id": session_id,
            "turn_id": turn_id,
            "plan_id": None,
            "step_id": None,
            "timestamp": "2026-11-07T10:01:00Z",
            "actor": {"kind": "operator", "id": "test_user"},
            "event_type": "turn.started",
            "payload": {"user_prompt": prompt},
            "seq": seq,
            "prev_hash": prev_hash,
        }
        t_start["event_hash"] = compute_event_hash(t_start)
        prev_hash = str(t_start["event_hash"])
        events.append(t_start)

        # sql proposed
        sql = turn.get("sql", "SELECT 1;")
        seq += 1
        t_sql = {
            "schema_version": "1.0",
            "event_id": EventID.generate().value,
            "correlation_id": turn_id,
            "session_id": session_id,
            "turn_id": turn_id,
            "plan_id": None,
            "step_id": StepID.generate().value,
            "timestamp": "2026-11-07T10:01:05Z",
            "actor": {"kind": "operator", "id": "test_user"},
            "event_type": "sql.proposed",
            "payload": {"sql": sql},
            "seq": seq,
            "prev_hash": prev_hash,
        }
        t_sql["event_hash"] = compute_event_hash(t_sql)
        prev_hash = str(t_sql["event_hash"])
        events.append(t_sql)

        # machine state terminal
        seq += 1
        t_end = {
            "schema_version": "1.0",
            "event_id": EventID.generate().value,
            "correlation_id": turn_id,
            "session_id": session_id,
            "turn_id": turn_id,
            "plan_id": None,
            "step_id": None,
            "timestamp": "2026-11-07T10:01:10Z",
            "actor": {"kind": "operator", "id": "test_user"},
            "event_type": "machine.state",
            "payload": {"to": terminal_state},
            "seq": seq,
            "prev_hash": prev_hash,
        }
        t_end["event_hash"] = compute_event_hash(t_end)
        prev_hash = str(t_end["event_hash"])
        events.append(t_end)

    with open(log_path, "w", encoding="utf-8") as f:
        for evt in events:
            f.write(json.dumps(evt) + "\n")

    return log_path


def test_list_sessions_empty(tmp_path: Path) -> None:
    """When audit dir is empty or nonexistent, list_audit_sessions returns empty list."""
    res = list_audit_sessions(data_dir=tmp_path)
    assert res == []


def test_list_sessions_with_multiple_sessions(tmp_path: Path) -> None:
    """list_audit_sessions parses sessions and aggregates turn counts and outcomes."""
    audit_dir = tmp_path / "audit"
    sid_1 = SessionID.generate().value
    sid_2 = SessionID.generate().value
    trn_1 = TurnID.generate().value
    trn_2 = TurnID.generate().value
    trn_3 = TurnID.generate().value
    trn_4 = TurnID.generate().value

    _create_test_session_log(
        audit_dir=audit_dir,
        session_id=sid_1,
        connection_name="sqlite:prod",
        turns=[
            {"turn_id": trn_1, "prompt": "Count users", "state": "TURN_SUCCEEDED"},
            {"turn_id": trn_2, "prompt": "Count orders", "state": "TURN_SUCCEEDED"},
        ],
    )
    _create_test_session_log(
        audit_dir=audit_dir,
        session_id=sid_2,
        connection_name="postgres:analytics",
        turns=[
            {"turn_id": trn_3, "prompt": "Drop table", "state": "CANCELLED"},
            {"turn_id": trn_4, "prompt": "Broken query", "state": "TURN_FAILED"},
        ],
    )

    sessions = list_audit_sessions(data_dir=tmp_path)
    assert len(sessions) == 2
    session_map = {s.session_id: s for s in sessions}

    s1 = session_map[sid_1]
    assert s1.connection == "sqlite:prod"
    assert s1.turn_count == 2
    assert s1.outcome_counts.get("succeeded") == 2
    assert s1.start_time == "2026-11-07T10:00:00Z"

    s2 = session_map[sid_2]
    assert s2.connection == "postgres:analytics"
    assert s2.turn_count == 2
    assert s2.outcome_counts.get("cancelled") == 1
    assert s2.outcome_counts.get("failed") == 1


def test_get_session_transcript_read_only(tmp_path: Path) -> None:
    """get_session_transcript reconstructs turn prompts, SQL, and outcomes read-only."""
    audit_dir = tmp_path / "audit"
    sid = SessionID.generate().value
    tid = TurnID.generate().value

    _create_test_session_log(
        audit_dir=audit_dir,
        session_id=sid,
        connection_name="sqlite:test.db",
        turns=[
            {
                "turn_id": tid,
                "prompt": "Find top customers",
                "sql": "SELECT name FROM customers LIMIT 5;",
                "state": "TURN_SUCCEEDED",
            }
        ],
    )

    transcript = get_session_transcript(sid, data_dir=tmp_path)
    assert f"- **Session**: `{sid}`" in transcript
    assert "- **Connection**: `sqlite:test.db`" in transcript
    assert "Find top customers" in transcript
    assert "SELECT name FROM customers LIMIT 5;" in transcript
    assert "TURN_SUCCEEDED" in transcript


def test_get_session_transcript_nonexistent(tmp_path: Path) -> None:
    """Attempting to get transcript of nonexistent session raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        get_session_transcript("nonexistent_session", data_dir=tmp_path)


def test_app_service_sessions_integration(tmp_path: Path) -> None:
    """AppService exposes list_sessions, get_session_transcript, and /sessions slash command."""
    audit_dir = tmp_path / "audit"
    sid = SessionID.generate().value
    tid = TurnID.generate().value

    _create_test_session_log(
        audit_dir=audit_dir,
        session_id=sid,
        connection_name="sqlite:app.db",
        turns=[
            {"turn_id": tid, "prompt": "Check health", "state": "TURN_SUCCEEDED"},
        ],
    )

    ctx = make_context("app_service_test")
    adapter = SqliteEngineAdapter(ctx)
    gateway = ExecutionGateway(adapter=adapter, audit_writer=None)
    app = AppService(gateway=gateway, user_data_dir=tmp_path)

    # 1. list_sessions
    summaries = app.list_sessions()
    assert len(summaries) == 1
    assert summaries[0].session_id == sid

    # 2. get_session_transcript
    text = app.get_session_transcript(sid)
    assert sid in text
    assert "Check health" in text

    # 3. Slash command /sessions
    res = app.execute_command("/sessions")
    assert res.success is True
    assert sid in res.output
    assert "sqlite:app.db" in res.output

    # 4. Slash command /sessions show <id>
    res_show = app.execute_command(f"/sessions show {sid}")
    assert res_show.success is True
    assert f"- **Session**: `{sid}`" in res_show.output
    assert "Check health" in res_show.output


def test_cli_sessions_commands(tmp_path: Path, monkeypatch) -> None:
    """CLI unsql sessions and unsql sessions show <id> commands."""
    audit_dir = tmp_path / "audit"
    sid = SessionID.generate().value
    tid = TurnID.generate().value

    _create_test_session_log(
        audit_dir=audit_dir,
        session_id=sid,
        connection_name="sqlite:cli.db",
        turns=[
            {"turn_id": tid, "prompt": "List users", "state": "TURN_SUCCEEDED"},
        ],
    )

    # Monkeypatch default data dir to tmp_path
    monkeypatch.setattr("unsql.workflow.sessions.get_default_user_data_dir", lambda: tmp_path)
    monkeypatch.setattr("unsql.cli.get_default_user_data_dir", lambda: tmp_path)

    # unsql sessions
    code, out, _err = run_cli(["sessions"])
    assert code == 0
    assert sid in out
    assert "sqlite:cli.db" in out

    # unsql sessions show <sid>
    code_show, out_show, _err_show = run_cli(["sessions", "show", sid])
    assert code_show == 0
    assert f"- **Session**: `{sid}`" in out_show
    assert "List users" in out_show

    # unsql sessions show nonexistent
    code_err, _out_err, err_msg = run_cli(["sessions", "show", "nonexistent"])
    assert code_err == 1
    assert "not found" in err_msg.lower()
