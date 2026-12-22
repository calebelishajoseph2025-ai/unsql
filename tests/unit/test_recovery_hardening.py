"""Unit tests for startup reconciliation and crash recovery (Packet 14.3, D-106).

Verifies:
- Startup reconciliation of incomplete events/turns.
- Old audit logs are left completely untouched.
- recovery.reconciled event is recorded in the new session.
- No automatic blind replay of writes.
- Explicit human operator guidance is emitted.
"""

from __future__ import annotations

from pathlib import Path

from unsql.domain.contracts import Actor
from unsql.domain.ids import SessionID
from unsql.events.audit import AuditReader, AuditVerificationStatus, AuditWriter
from unsql.runtime.recovery import StartupReconciler


def test_startup_recovery_reconciliation_of_interrupted_session(tmp_path: Path) -> None:
    """Startup reconciliation detects interrupted session and leaves old log untouched."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    actor = Actor(kind="system", id="test_agent")

    # 1. Simulate an interrupted session ending abruptly after exec.intent
    old_session_id = SessionID.generate().value
    writer_old = AuditWriter(session_id=old_session_id, base_dir=audit_dir)
    writer_old.append(
        event_type="session.start",
        payload={"started": True},
        correlation_id="cor_old_1",
        actor=actor,
    )
    writer_old.append(
        event_type="exec.intent",
        payload={"sql": "UPDATE accounts SET balance = balance + 100 WHERE id = 1;"},
        correlation_id="cor_old_1",
        actor=actor,
    )
    writer_old.close()

    # Read original bytes of old log to assert strict immutability
    old_log_file = audit_dir / f"{old_session_id}.jsonl"
    original_old_bytes = old_log_file.read_bytes()

    # 2. Start a fresh session and reconcile
    new_session_id = SessionID.generate().value
    writer_new = AuditWriter(session_id=new_session_id, base_dir=audit_dir)

    reconciler = StartupReconciler(audit_dir=audit_dir)
    reports = reconciler.scan_and_reconcile(new_session_writer=writer_new, actor=actor)
    writer_new.close()

    # 3. Assertions
    # Exactly 1 report produced
    assert len(reports) == 1
    rep = reports[0]
    assert rep.interrupted_session_id == old_session_id
    assert rep.unresolved_event_type == "exec.intent"
    assert "UPDATE accounts" in rep.unresolved_intent["sql"]
    assert "no automatic write replay" in rep.guidance.lower()

    # Old log file is completely untouched
    assert old_log_file.read_bytes() == original_old_bytes

    # Old log integrity verification remains pristine OK
    old_reader = AuditReader(session_id=old_session_id, base_dir=audit_dir)
    assert old_reader.verify().status == AuditVerificationStatus.OK

    # New log contains recovery.reconciled event
    new_reader = AuditReader(session_id=new_session_id, base_dir=audit_dir)
    new_events = new_reader.read_all()
    assert len(new_events) == 1
    rec_event = new_events[0]
    assert rec_event.event_type == "recovery.reconciled"
    assert rec_event.payload["interrupted_session_id"] == old_session_id
    assert rec_event.payload["reconciled_in_session_id"] == new_session_id
    assert new_reader.verify().status == AuditVerificationStatus.OK


def test_startup_recovery_clean_session_not_reconciled(tmp_path: Path) -> None:
    """Sessions that ended normally with exec.outcome or other final events are not flagged."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    actor = Actor(kind="system", id="test_agent")

    # Complete session ending with exec.outcome
    session_id = SessionID.generate().value
    writer = AuditWriter(session_id=session_id, base_dir=audit_dir)
    writer.append(event_type="session.start", payload={}, correlation_id="c1", actor=actor)
    writer.append(
        event_type="exec.intent", payload={"sql": "SELECT 1;"}, correlation_id="c1", actor=actor
    )
    writer.append(
        event_type="exec.outcome", payload={"status": "ok"}, correlation_id="c1", actor=actor
    )
    writer.close()

    # New session
    new_sess = SessionID.generate().value
    writer_new = AuditWriter(session_id=new_sess, base_dir=audit_dir)

    reconciler = StartupReconciler(audit_dir=audit_dir)
    reports = reconciler.scan_and_reconcile(new_session_writer=writer_new, actor=actor)
    writer_new.close()

    assert len(reports) == 0
