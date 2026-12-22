"""Append-only local audit sink, cryptographic event chaining, and turn reconstruction (D-30, D-66).

Features:
- One JSONL file per session: <user data dir>/audit/<session_id>.jsonl
- Atomic sibling head record: <session_id>.head holding {"seq": ..., "hash": ...}
- Exclusive creation on writer open to prevent multi-process log corruption.
- Cryptographic SHA-256 chaining (prev_hash, event_hash).
- Fsync policy: exec.intent, policy.decision, approval.resolved, exec.outcome are fsynced;
  others are flushed.
- Reader integrity verification reporting: ok, modified, reordered, gap, truncated_vs_head,
  head_missing.
- Deterministic turn reconstruction from recorded audit events.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from threading import Lock
from typing import Any

from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.ids import generate_id
from unsql.domain.redaction import RedactorProtocol
from unsql.events.bus import Event

# Event types that must be fsynced with sibling head update before/after execution (D-66)
FSYNC_EVENT_TYPES = frozenset(
    {
        "exec.intent",
        "policy.decision",
        "approval.resolved",
        "exec.outcome",
    }
)


class AuditVerificationStatus(StrEnum):
    """Integrity verification states for an audit session log (D-66)."""

    OK = "ok"
    MODIFIED = "modified"
    REORDERED = "reordered"
    GAP = "gap"
    TRUNCATED_VS_HEAD = "truncated_vs_head"
    HEAD_MISSING = "head_missing"


@dataclass(frozen=True)
class AuditVerificationResult:
    """Outcome of verifying an audit log file against cryptographic chaining and head."""

    status: AuditVerificationStatus
    verified_events_count: int
    details: str
    expected_head: dict[str, Any] | None = None
    actual_head: dict[str, Any] | None = None


@dataclass
class ReconstructedStep:
    """Step execution state reconstructed from audit events."""

    step_id: str
    proposed_sql: str | None = None
    risk_class: str | None = None
    policy_effect: str | None = None
    policy_reason: str | None = None
    approval_required: bool = False
    approval_granted: bool | None = None
    executed: bool = False
    outcome: str | None = None
    events: list[AuditEvent] = field(default_factory=list)


@dataclass
class ReconstructedTurn:
    """Full turn execution lifecycle reconstructed from audit events."""

    turn_id: str
    session_id: str
    started_at: str | None = None
    completed_at: str | None = None
    terminal_state: str | None = None
    events: list[AuditEvent] = field(default_factory=list)
    steps: dict[str, ReconstructedStep] = field(default_factory=dict)


def canonical_json_bytes(data: dict[str, Any]) -> bytes:
    """Produce deterministic UTF-8 bytes without whitespace, keys sorted."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def compute_event_hash(event_data: dict[str, Any]) -> str:
    """Compute SHA-256 hex digest over canonical JSON representation without event_hash."""
    data_to_hash = {k: v for k, v in event_data.items() if k != "event_hash"}
    return hashlib.sha256(canonical_json_bytes(data_to_hash)).hexdigest()


class AuditWriter:
    """Append-only local audit sink with cryptographic chaining and fsync (D-30, D-66)."""

    def __init__(
        self,
        session_id: str,
        base_dir: Path | str,
        redactor: RedactorProtocol | None = None,
        *,
        exclusive: bool = True,
    ) -> None:
        self.session_id = session_id
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.base_dir / f"{session_id}.jsonl"
        self.head_path = self.base_dir / f"{session_id}.head"
        self.redactor = redactor

        self._lock = Lock()
        self._current_seq = 0
        self._prev_hash: str | None = None

        flags = os.O_WRONLY | os.O_CREAT
        if exclusive:
            flags |= os.O_EXCL
        else:
            flags |= os.O_APPEND

        # Open file descriptor with OS-level flags
        self._fd = os.open(str(self.log_path), flags, 0o600)
        self._file = open(self._fd, "w", encoding="utf-8", buffering=1, closefd=False)  # noqa: SIM115

    def close(self) -> None:
        """Flush, fsync, and close the audit file."""
        with self._lock:
            if not self._file.closed:
                self._file.flush()
                os.fsync(self._fd)
                self._file.close()
                os.close(self._fd)

    def __enter__(self) -> AuditWriter:
        return self

    def __exit__(self, _exc_type: Any, _exc_val: Any, _exc_tb: Any) -> None:
        self.close()

    def _write_head_atomic(self, seq: int, event_hash: str) -> None:
        """Write sibling .head file atomically using temp file and os.replace (D-66)."""
        head_data = {"seq": seq, "hash": event_hash}
        tmp_path = self.base_dir / f"{self.session_id}.head.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(head_data, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.head_path)

    def append(  # noqa: PLR0913, PLR0917
        self,
        event_type: str,
        payload: dict[str, Any],
        correlation_id: str,
        actor: Actor,
        turn_id: str | None = None,
        plan_id: str | None = None,
        step_id: str | None = None,
        timestamp: str | None = None,
    ) -> AuditEvent:
        """Append a new audited event with cryptographic chaining and fsync policy."""
        with self._lock:
            clean_payload = self.redactor.redact(payload) if self.redactor else payload

            event_id = generate_id("evt_")
            if timestamp is None:
                timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

            seq = self._current_seq
            prev_hash = self._prev_hash

            event_dict: dict[str, Any] = {
                "schema_version": "1.0",
                "event_id": event_id,
                "correlation_id": correlation_id,
                "session_id": self.session_id,
                "turn_id": turn_id,
                "plan_id": plan_id,
                "step_id": step_id,
                "timestamp": timestamp,
                "actor": actor.model_dump(),
                "event_type": event_type,
                "payload": clean_payload,
                "seq": seq,
                "prev_hash": prev_hash,
            }

            event_hash = compute_event_hash(event_dict)
            event_dict["event_hash"] = event_hash

            # Construct validated AuditEvent contract
            audit_event = AuditEvent.model_validate(event_dict)

            # Write canonical JSON line
            line = canonical_json_bytes(event_dict).decode("utf-8") + "\n"
            self._file.write(line)

            # Fsync vs flush policy (D-30, D-66)
            if event_type in FSYNC_EVENT_TYPES:
                self._file.flush()
                os.fsync(self._fd)
                self._write_head_atomic(seq, event_hash)
            else:
                self._file.flush()

            self._prev_hash = event_hash
            self._current_seq += 1

            return audit_event

    def as_subscriber(self) -> Any:
        """Return a subscriber callable suitable for EventBus registration."""

        def handler(event: Event | AuditEvent) -> None:
            raw_actor = event.actor
            actor = raw_actor if isinstance(raw_actor, Actor) else Actor.model_validate(raw_actor)

            self.append(
                event_type=event.event_type,
                payload=event.payload,
                correlation_id=event.correlation_id,
                actor=actor,
                turn_id=event.turn_id,
                plan_id=event.plan_id,
                step_id=event.step_id,
                timestamp=event.timestamp,
            )

        return handler


class AuditReader:
    """Reader for local session audit logs with tamper detection and turn reconstruction."""

    def __init__(self, session_id: str, base_dir: Path | str) -> None:
        self.session_id = session_id
        self.base_dir = Path(base_dir)
        self.log_path = self.base_dir / f"{session_id}.jsonl"
        self.head_path = self.base_dir / f"{session_id}.head"

    def read_all(self) -> list[AuditEvent]:
        """Read all events from the session log."""
        if not self.log_path.exists():
            return []
        events: list[AuditEvent] = []
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                data = json.loads(stripped)
                events.append(AuditEvent.model_validate(data))
        return events

    def _verify_chain(self, events: list[AuditEvent]) -> tuple[AuditVerificationStatus | None, str]:
        expected_prev_hash: str | None = None
        for expected_seq, event in enumerate(events):
            if event.seq < expected_seq:
                return (
                    AuditVerificationStatus.REORDERED,
                    f"Event seq {event.seq} out of order at position {expected_seq}",
                )
            if event.seq > expected_seq:
                return (
                    AuditVerificationStatus.GAP,
                    f"Sequence gap: expected {expected_seq}, got {event.seq}",
                )
            if event.prev_hash != expected_prev_hash:
                return (
                    AuditVerificationStatus.MODIFIED,
                    f"Broken hash chain at seq {event.seq}: expected {expected_prev_hash}",
                )
            raw_data = event.model_dump()
            recomputed = compute_event_hash(raw_data)
            if event.event_hash != recomputed:
                return (
                    AuditVerificationStatus.MODIFIED,
                    f"Modified content at seq {event.seq}: {event.event_hash} != {recomputed}",
                )
            expected_prev_hash = event.event_hash
        return None, ""

    def verify(self) -> AuditVerificationResult:  # noqa: PLR0911
        """Verify the cryptographic hash chain and sequence consistency (D-66)."""
        if not self.log_path.exists() or self.log_path.stat().st_size == 0:
            return AuditVerificationResult(
                status=AuditVerificationStatus.OK,
                verified_events_count=0,
                details="Log file is empty or does not exist",
            )

        events = self.read_all()
        if not events:
            return AuditVerificationResult(
                status=AuditVerificationStatus.OK,
                verified_events_count=0,
                details="No events in log file",
            )

        failure_status, failure_details = self._verify_chain(events)
        if failure_status is not None:
            return AuditVerificationResult(
                status=failure_status,
                verified_events_count=len(events),
                details=failure_details,
            )

        last_event = events[-1]
        if self.head_path.exists():
            with open(self.head_path, encoding="utf-8") as f:
                head_data = json.load(f)
            head_seq = head_data.get("seq")
            head_hash = head_data.get("hash")
            if head_seq is not None and head_seq > last_event.seq:
                return AuditVerificationResult(
                    status=AuditVerificationStatus.TRUNCATED_VS_HEAD,
                    verified_events_count=len(events),
                    details=f"Log mismatch vs head: head seq {head_seq}, log seq {last_event.seq}",
                    expected_head=head_data,
                    actual_head={"seq": last_event.seq, "hash": last_event.event_hash},
                )
            if head_seq is not None and head_seq < len(events):
                target_event = events[head_seq]
                if head_hash is not None and head_hash != target_event.event_hash:
                    return AuditVerificationResult(
                        status=AuditVerificationStatus.MODIFIED,
                        verified_events_count=len(events),
                        details=(
                            f"Log mismatch vs head at seq {head_seq}: "
                            f"head hash {head_hash}, log hash {target_event.event_hash}"
                        ),
                        expected_head=head_data,
                        actual_head={"seq": target_event.seq, "hash": target_event.event_hash},
                    )
        elif any(e.event_type in FSYNC_EVENT_TYPES for e in events):
            return AuditVerificationResult(
                status=AuditVerificationStatus.HEAD_MISSING,
                verified_events_count=len(events),
                details="Fsynced events exist in log, but sibling .head record is missing",
            )

        return AuditVerificationResult(
            status=AuditVerificationStatus.OK,
            verified_events_count=len(events),
            details=f"Successfully verified {len(events)} events in cryptographic chain",
            actual_head={"seq": last_event.seq, "hash": last_event.event_hash},
        )

    def reconstruct_turn(self, turn_id: str) -> ReconstructedTurn:
        """Deterministically reconstruct turn lifecycle and step history from audit events."""
        events = self.read_all()
        turn_events = [e for e in events if e.turn_id == turn_id]

        reconstructed = ReconstructedTurn(
            turn_id=turn_id,
            session_id=self.session_id,
            events=turn_events,
        )

        for e in turn_events:
            if reconstructed.started_at is None:
                reconstructed.started_at = e.timestamp
            reconstructed.completed_at = e.timestamp

            if e.event_type == "machine.state":
                state = e.payload.get("to")
                if state in {"TURN_SUCCEEDED", "TURN_FAILED", "CANCELLED", "UNKNOWN"}:
                    reconstructed.terminal_state = state

            # Associate step data
            if e.step_id:
                step = reconstructed.steps.setdefault(
                    e.step_id, ReconstructedStep(step_id=e.step_id)
                )
                step.events.append(e)

                if e.event_type == "sql.proposed":
                    step.proposed_sql = e.payload.get("sql")
                elif e.event_type == "sql.analyzed":
                    step.risk_class = e.payload.get("risk_class")
                elif e.event_type == "policy.decision":
                    step.policy_effect = e.payload.get("effect")
                    step.policy_reason = e.payload.get("reason")
                    req_app = e.payload.get("required_approval_type")
                    step.approval_required = req_app is not None and req_app != "none"
                elif e.event_type == "approval.resolved":
                    step.approval_granted = e.payload.get("decision") == "approved"
                elif e.event_type == "exec.intent":
                    step.executed = True
                elif e.event_type == "exec.outcome":
                    step.outcome = e.payload.get("outcome")

        return reconstructed
