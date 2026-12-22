"""Unit tests for append-only audit sink, tamper checks, and turn reconstruction (D-30, D-66)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from unsql.domain.contracts import Actor
from unsql.domain.redaction import REDACTED, Redactor
from unsql.events.audit import (
    AuditReader,
    AuditVerificationStatus,
    AuditWriter,
)


@pytest.fixture
def test_actor() -> Actor:
    return Actor(kind="system", id="test_worker")


@pytest.mark.invariant("INV-10", "positive")
def test_audit_append_and_verify_ok(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        writer.append(
            event_type="session.started",
            payload={"user": "alice"},
            correlation_id="trn_1",
            actor=test_actor,
        )
        writer.append(
            event_type="exec.intent",
            payload={"sql": "SELECT 1"},
            correlation_id="trn_1",
            actor=test_actor,
        )
        writer.append(
            event_type="exec.outcome",
            payload={"outcome": "Success"},
            correlation_id="trn_1",
            actor=test_actor,
        )

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    res = reader.verify()
    assert res.status == AuditVerificationStatus.OK
    assert res.verified_events_count == 3
    assert res.actual_head is not None
    assert res.actual_head["seq"] == 2


def test_exclusive_creation_prevents_multi_process_overwrite(
    tmp_path: Path, test_actor: Actor
) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    writer1 = AuditWriter(session_id=session_id, base_dir=tmp_path, exclusive=True)
    writer1.append(
        event_type="session.started",
        payload={"started": True},
        correlation_id="trn_1",
        actor=test_actor,
    )

    # Second open on same session with exclusive=True must fail
    with pytest.raises(FileExistsError):
        AuditWriter(session_id=session_id, base_dir=tmp_path, exclusive=True)

    writer1.close()


def test_audit_redaction_keeps_secrets_out_of_audit_file(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    redactor = Redactor()

    with AuditWriter(session_id=session_id, base_dir=tmp_path, redactor=redactor) as writer:
        writer.append(
            event_type="policy.decision",
            payload={
                "password": "supersecretpassword123",
                "api_key": "sk-1234567890abcdef1234567890",
                "normal_field": "public_data",
            },
            correlation_id="trn_1",
            actor=test_actor,
        )

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    events = reader.read_all()
    assert len(events) == 1
    payload = events[0].payload
    assert payload["password"] == REDACTED
    assert payload["api_key"] == REDACTED
    assert payload["normal_field"] == "public_data"


@pytest.mark.invariant("INV-10", "negative")
def test_tamper_detection_content_modified(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        writer.append(
            event_type="exec.intent",
            payload={"sql": "SELECT 1"},
            correlation_id="trn_1",
            actor=test_actor,
        )
        writer.append(
            event_type="exec.outcome",
            payload={"outcome": "Success"},
            correlation_id="trn_1",
            actor=test_actor,
        )

    # Tamper with the first event payload
    log_file = tmp_path / f"{session_id}.jsonl"
    lines = log_file.read_text(encoding="utf-8").splitlines()
    first_event = json.loads(lines[0])
    first_event["payload"]["sql"] = "DROP TABLE users"
    lines[0] = json.dumps(first_event)
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    res = reader.verify()
    assert res.status == AuditVerificationStatus.MODIFIED


def test_tamper_detection_gap_in_sequence(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        for i in range(3):
            writer.append(
                event_type="exec.intent",
                payload={"step": i},
                correlation_id="trn_1",
                actor=test_actor,
            )

    # Remove the middle event (seq 1)
    log_file = tmp_path / f"{session_id}.jsonl"
    lines = log_file.read_text(encoding="utf-8").splitlines()
    del lines[1]
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    res = reader.verify()
    assert res.status == AuditVerificationStatus.GAP


def test_tamper_detection_truncated_vs_head(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        writer.append(
            event_type="exec.intent",
            payload={"step": 0},
            correlation_id="trn_1",
            actor=test_actor,
        )
        writer.append(
            event_type="exec.outcome",
            payload={"step": 1},
            correlation_id="trn_1",
            actor=test_actor,
        )

    # Remove the last line from log, but leave .head pointing to seq 1
    log_file = tmp_path / f"{session_id}.jsonl"
    lines = log_file.read_text(encoding="utf-8").splitlines()
    log_file.write_text(lines[0] + "\n", encoding="utf-8")

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    res = reader.verify()
    assert res.status == AuditVerificationStatus.TRUNCATED_VS_HEAD


def test_tamper_detection_head_missing(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        writer.append(
            event_type="exec.intent",
            payload={"step": 0},
            correlation_id="trn_1",
            actor=test_actor,
        )

    # Delete the sibling .head file
    head_file = tmp_path / f"{session_id}.head"
    head_file.unlink()

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    res = reader.verify()
    assert res.status == AuditVerificationStatus.HEAD_MISSING


def test_turn_reconstruction_from_audit(tmp_path: Path, test_actor: Actor) -> None:
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    turn_id = "trn_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    step_id = "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"

    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        writer.append(
            event_type="machine.state",
            payload={"from": "RECEIVED", "to": "ROUTED"},
            correlation_id=turn_id,
            turn_id=turn_id,
            actor=test_actor,
        )
        writer.append(
            event_type="sql.proposed",
            payload={"sql": "SELECT count(*) FROM users"},
            correlation_id=turn_id,
            turn_id=turn_id,
            step_id=step_id,
            actor=test_actor,
        )
        writer.append(
            event_type="sql.analyzed",
            payload={"risk_class": "read"},
            correlation_id=turn_id,
            turn_id=turn_id,
            step_id=step_id,
            actor=test_actor,
        )
        writer.append(
            event_type="policy.decision",
            payload={"effect": "allow", "reason": "Read operation allowed"},
            correlation_id=turn_id,
            turn_id=turn_id,
            step_id=step_id,
            actor=test_actor,
        )
        writer.append(
            event_type="exec.intent",
            payload={"sql": "SELECT count(*) FROM users"},
            correlation_id=turn_id,
            turn_id=turn_id,
            step_id=step_id,
            actor=test_actor,
        )
        writer.append(
            event_type="exec.outcome",
            payload={"outcome": "Success", "rows_returned": 1},
            correlation_id=turn_id,
            turn_id=turn_id,
            step_id=step_id,
            actor=test_actor,
        )
        writer.append(
            event_type="machine.state",
            payload={"from": "STEPS_IN_PROGRESS", "to": "TURN_SUCCEEDED"},
            correlation_id=turn_id,
            turn_id=turn_id,
            actor=test_actor,
        )

    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    reconstructed = reader.reconstruct_turn(turn_id)

    assert reconstructed.turn_id == turn_id
    assert reconstructed.terminal_state == "TURN_SUCCEEDED"
    assert len(reconstructed.events) == 7
    assert step_id in reconstructed.steps

    step = reconstructed.steps[step_id]
    assert step.proposed_sql == "SELECT count(*) FROM users"
    assert step.risk_class == "read"
    assert step.policy_effect == "allow"
    assert step.executed is True
    assert step.outcome == "Success"


def test_audit_append_fsync_performance_budget(tmp_path: Path, test_actor: Actor) -> None:
    """Audit append with fsync is at most 50 ms at p95 per D-105."""
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    latencies: list[float] = []

    with AuditWriter(session_id=session_id, base_dir=tmp_path) as writer:
        for i in range(50):
            t0 = time.perf_counter()
            writer.append(
                event_type="exec.intent",
                payload={"step": i},
                correlation_id="trn_1",
                actor=test_actor,
            )
            latencies.append((time.perf_counter() - t0) * 1000)

    latencies.sort()
    p95_index = int(len(latencies) * 0.95)
    p95_latency = latencies[p95_index]

    # Budget: at most 50 ms at p95
    assert p95_latency <= 50.0, f"p95 latency was {p95_latency:.2f} ms > 50 ms"
