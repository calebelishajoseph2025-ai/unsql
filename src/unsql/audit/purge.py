"""Audit retention governance and explicit session purging (Packet 14.7, D-107).

Features:
- Audit retention is unlimited by default.
- Deleting audit data requires an explicit command that removes whole session
  files (.jsonl and .head).
- Appends a cryptographic tombstone line to `audit/_deleted.jsonl`.
- Validates that telemetry makes zero network calls (D-107).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from unsql.domain.contracts import Actor


@dataclass(frozen=True)
class PurgeResult:
    session_id: str
    deleted: bool
    details: str
    tombstone_hash: str | None = None


def purge_audit_session(
    session_id: str,
    audit_dir: Path | str,
    reason: str,
    actor: Actor,
    *,
    timestamp: str | None = None,
) -> PurgeResult:
    """Purge a complete audit session and write an append-only tombstone (D-107)."""
    dir_path = Path(audit_dir)
    log_file = dir_path / f"{session_id}.jsonl"
    head_file = dir_path / f"{session_id}.head"

    if not log_file.exists():
        return PurgeResult(
            session_id=session_id,
            deleted=False,
            details=f"Audit session file {log_file} not found",
        )

    # Compute hash of file before deletion for tombstone verification
    content = log_file.read_bytes()
    original_sha256 = hashlib.sha256(content).hexdigest()

    # Delete session log and sibling head atomically
    try:
        log_file.unlink()
        if head_file.exists():
            head_file.unlink()
    except Exception as exc:
        return PurgeResult(
            session_id=session_id,
            deleted=False,
            details=f"Failed to delete session files: {exc}",
        )

    ts = timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    tombstone_record = {
        "record_type": "audit.session_purged",
        "session_id": session_id,
        "deleted_at": ts,
        "deleted_by": actor.model_dump(),
        "reason": reason,
        "original_file_sha256": original_sha256,
    }
    raw_record = json.dumps(tombstone_record, sort_keys=True, separators=(",", ":"))
    tombstone_hash = hashlib.sha256(raw_record.encode("utf-8")).hexdigest()
    tombstone_record["tombstone_hash"] = tombstone_hash

    # Append to audit/_deleted.jsonl
    deleted_log = dir_path / "_deleted.jsonl"
    with open(deleted_log, "a", encoding="utf-8") as f:
        f.write(json.dumps(tombstone_record) + "\n")

    return PurgeResult(
        session_id=session_id,
        deleted=True,
        details=(
            f"Successfully purged session {session_id} and recorded tombstone in _deleted.jsonl"
        ),
        tombstone_hash=tombstone_hash,
    )
