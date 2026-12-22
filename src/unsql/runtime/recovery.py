"""Startup crash recovery and audit reconciliation (Packet 14.3, D-106).

Features:
- Scans local audit session logs on startup.
- Detects sessions where the final audited event was an execution intent (`exec.intent`)
  without a corresponding completion outcome (`exec.outcome`).
- In the new session, emits a `recovery.reconciled` event detailing the interrupted session,
  leaving the old audit log completely immutable and untouched.
- Enforces strict no-blind-replay invariant: never automatically replays writes
  with unknown outcomes.
- Emits explicit human-operator guidance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Actor, Plan
from unsql.domain.redaction import Redactor
from unsql.events.audit import AuditReader, AuditWriter


@dataclass(frozen=True)
class ReconciliationReport:
    """Report of a session reconciled on startup."""

    interrupted_session_id: str
    unresolved_event_id: str
    unresolved_event_type: str
    unresolved_intent: dict[str, Any]
    guidance: str
    reconciled_in_session_id: str


class StartupReconciler:
    """Scans audit sessions on startup and reconciles unobserved turns per D-106."""

    def __init__(self, audit_dir: Path | str) -> None:
        self.audit_dir = Path(audit_dir)

    def scan_and_reconcile(
        self,
        new_session_writer: AuditWriter,
        actor: Actor,
    ) -> list[ReconciliationReport]:
        """Scan past audit sessions, identify interrupted intents, and log recovery.reconciled."""
        if not self.audit_dir.exists():
            return []

        reports: list[ReconciliationReport] = []
        current_session = new_session_writer.session_id

        # Scan all .jsonl session files except the currently active one
        for log_file in sorted(self.audit_dir.glob("*.jsonl")):
            session_id = log_file.stem
            if session_id == current_session or session_id.startswith("_"):
                continue

            reader = AuditReader(session_id=session_id, base_dir=self.audit_dir)
            events = reader.read_all()
            if not events:
                continue

            last_event = events[-1]
            # Check if session ended on an intent without an outcome
            if last_event.event_type == "exec.intent":
                guidance_msg = (
                    f"Session {session_id} terminated unexpectedly after intent "
                    f"'{last_event.event_id}' without an observed outcome. "
                    "Per D-106 and INV-04, no automatic write replay was performed. "
                    "Operator must inspect target database state manually."
                )

                # Record recovery.reconciled in the NEW session log
                new_session_writer.append(
                    event_type="recovery.reconciled",
                    payload={
                        "interrupted_session_id": session_id,
                        "unresolved_event_id": last_event.event_id,
                        "unresolved_intent": last_event.payload,
                        "guidance": guidance_msg,
                        "reconciled_in_session_id": current_session,
                    },
                    correlation_id=last_event.correlation_id,
                    actor=actor,
                )

                reports.append(
                    ReconciliationReport(
                        interrupted_session_id=session_id,
                        unresolved_event_id=last_event.event_id,
                        unresolved_event_type=last_event.event_type,
                        unresolved_intent=last_event.payload,
                        guidance=guidance_msg,
                        reconciled_in_session_id=current_session,
                    )
                )

        return reports


def write_active_workflow(
    *,
    plan: Plan,
    step_results: list[dict[str, Any]],
    outcome: str,
    user_request: str | None = None,
    engine: str | None = None,
    database: str | None = None,
    connection_id: str | None = None,
    step_sql_map: dict[str, str] | None = None,
    data_dir: Path | str | None = None,
) -> Path:
    """Persist durable active workflow state for crash/timeout recovery across restarts."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    wf_dir = base_dir / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    redactor = Redactor()
    payload = {
        "updated_at": datetime.now(UTC).isoformat(),
        "user_request": redactor.scrub_string(user_request or ""),
        "engine": engine or "",
        "database": redactor.scrub_string(database or ""),
        "connection_id": connection_id or "",
        "outcome": outcome,
        "plan": plan.model_dump(mode="json"),
        "step_sql_map": {k: redactor.scrub_string(v) for k, v in (step_sql_map or {}).items()},
        "step_results": redactor.redact(step_results),
    }
    wf_path = wf_dir / "active_workflow.json"
    tmp_path = wf_dir / "active_workflow.json.tmp"
    tmp_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp_path.replace(wf_path)
    return wf_path


def load_active_workflow(data_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Load persisted active workflow state if present and valid."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    wf_path = base_dir / "workflows" / "active_workflow.json"
    if not wf_path.is_file():
        return None
    try:
        data = json.loads(wf_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "plan" in data:
            return data
    except Exception:
        pass
    return None
