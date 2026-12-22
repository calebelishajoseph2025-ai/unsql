"""Database undo journal, pre-image rewind, and compensating execution (D-135, INV-17).

Enforces:
- Deterministic pre-image & post-image capture (capped at 100 rows).
- Owner-only storage at <user data dir>/undo/<session_id>/<step_id>.json.
- Sensitive-column exclusion (D-32): undo refused if table has sensitive columns.
- Approval-time undo availability disclosure.
- Post-image drift check before rewind (fails closed if live rows changed).
- Compensating actions re-enter the gateway as new actions with zero inherited approval (INV-17).
- 7-day retention purge with audit event emission.
- Journal files are never sent to a model.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.ids import EventID, SessionID
from unsql.domain.redaction import Redactor
from unsql.events.audit import compute_event_hash
from unsql.events.bus import EventBus
from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse

MAX_UNDO_ROWS: int = 100
DEFAULT_UNDO_RETENTION_DAYS: int = 7


class UndoRefusalError(RuntimeError):
    """Raised when undo cannot be executed safely (e.g. schema or row drift)."""


@dataclass
class UndoJournalEntry:
    """Recorded pre/post image snapshot for a single executed step."""

    session_id: str
    step_id: str
    operation: str
    table_name: str
    primary_key_columns: list[str]
    pre_image: list[dict[str, Any]]
    post_image: list[dict[str, Any]]
    compensating_sql: list[str]
    created_at: str
    schema_fingerprint: str
    object_definition: str | None = None


def assess_undo_availability(
    operation: str,
    table_name: str,
    columns: list[str],
    row_count: int | None = None,
    is_oracle_ddl: bool = False,
) -> tuple[bool, str]:
    """Determine if a proposed operation qualifies for undo journaling (D-135)."""
    op_upper = operation.upper()

    unavail_reasons = {
        "DROP_TABLE": "Undo: not available, because DROP TABLE is not reversible via undo journal",
        "TRUNCATE": "Undo: not available, because TRUNCATE is not reversible via undo journal",
    }
    if op_upper in unavail_reasons:
        return False, unavail_reasons[op_upper]
    if is_oracle_ddl:
        return False, "Undo: not available, because Oracle DDL affects data irreversibly"
    if row_count is not None and row_count > MAX_UNDO_ROWS:
        return (
            False,
            f"Undo: not available, because affected row count ({row_count}) exceeds "
            f"{MAX_UNDO_ROWS} rows limit",
        )

    redactor = Redactor()
    for col in columns:
        if redactor.is_sensitive_key(col):
            return (
                False,
                f"Undo: not available, because table '{table_name}' contains sensitive "
                f"column '{col}' (D-32)",
            )

    supported_ops = {
        "INSERT",
        "UPDATE",
        "DELETE",
        "CREATE_TABLE",
        "ADD_COLUMN",
        "REPLACE_CODE",
    }
    if op_upper in supported_ops:
        return True, "Undo: available"

    return False, f"Undo: not available, because operation '{operation}' is not supported"


def _format_sql_value(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    escaped = str(val).replace("'", "''")
    return f"'{escaped}'"


def build_compensating_sql(  # noqa: PLR0913
    operation: str,
    table_name: str,
    *,
    primary_key_columns: list[str],
    pre_image: list[dict[str, Any]],
    post_image: list[dict[str, Any]],
    object_definition: str | None = None,
) -> list[str]:
    """Generate exact compensating SQL statements for a completed mutation."""
    op_upper = operation.upper()
    statements: list[str] = []

    if op_upper == "INSERT":
        # Compensating action for INSERT is DELETE of inserted rows
        for row in post_image:
            where_clauses = [
                f"{pk} = {_format_sql_value(row.get(pk))}" for pk in primary_key_columns
            ]
            predicate = " AND ".join(where_clauses)
            statements.append(f"DELETE FROM {table_name} WHERE {predicate};")  # noqa: S608

    elif op_upper == "UPDATE":
        # Compensating action for UPDATE restores old column values
        for old_row in pre_image:
            where_clauses = [
                f"{pk} = {_format_sql_value(old_row.get(pk))}" for pk in primary_key_columns
            ]
            predicate = " AND ".join(where_clauses)
            set_clauses = [
                f"{col} = {_format_sql_value(val)}"
                for col, val in old_row.items()
                if col not in primary_key_columns
            ]
            if set_clauses:
                statements.append(
                    f"UPDATE {table_name} SET {', '.join(set_clauses)} WHERE {predicate};"  # noqa: S608
                )

    elif op_upper == "DELETE":
        # Compensating action for DELETE re-inserts deleted rows
        for old_row in pre_image:
            cols = list(old_row.keys())
            vals = [_format_sql_value(old_row[c]) for c in cols]
            statements.append(
                f"INSERT INTO {table_name} ({', '.join(cols)}) VALUES ({', '.join(vals)});"  # noqa: S608
            )

    elif op_upper == "CREATE_TABLE":
        statements.append(f"DROP TABLE {table_name};")

    elif op_upper == "ADD_COLUMN" and primary_key_columns:
        col_to_drop = primary_key_columns[0]
        statements.append(f"ALTER TABLE {table_name} DROP COLUMN {col_to_drop};")

    elif op_upper == "REPLACE_CODE" and object_definition:
        statements.append(object_definition)

    return statements


def _set_owner_only_permissions(path: Path) -> None:
    """Restrict file permissions to owner-only (D-135)."""
    with contextlib.suppress(Exception):
        if sys.platform == "win32":
            username = os.environ.get("USERNAME")
            sys_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
            icacls_bin = os.path.join(sys_root, "System32", "icacls.exe")
            if username and os.path.exists(icacls_bin):
                subprocess.run(  # noqa: S603
                    [icacls_bin, str(path), "/inheritance:r", "/grant:r", f"{username}:(F)"],
                    capture_output=True,
                    check=False,
                )
        else:
            os.chmod(path, 0o600)


class UndoManager:
    """Manages undo journal storage, live drift verification, and compensating execution."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
        self.undo_root = self.base_dir / "undo"

    def get_entry_path(self, session_id: str, step_id: str) -> Path:
        return self.undo_root / session_id / f"{step_id}.json"

    def save_entry(self, entry: UndoJournalEntry) -> Path:
        """Store an undo entry with owner-only permissions."""
        session_dir = self.undo_root / entry.session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            with contextlib.suppress(Exception):
                os.chmod(session_dir, 0o700)

        target_file = session_dir / f"{entry.step_id}.json"
        raw_data = json.dumps(asdict(entry), indent=2, sort_keys=True)
        target_file.write_text(raw_data, encoding="utf-8")
        _set_owner_only_permissions(target_file)
        return target_file

    def load_entry(self, session_id: str, step_id: str) -> UndoJournalEntry:
        """Load an undo entry from disk."""
        target_file = self.get_entry_path(session_id, step_id)
        if not target_file.exists():
            raise FileNotFoundError(f"Undo journal entry not found: {target_file}")

        data = json.loads(target_file.read_text(encoding="utf-8"))
        return UndoJournalEntry(**data)

    def verify_no_row_drift(
        self,
        gateway: ExecutionGateway,
        entry: UndoJournalEntry,
        actor: Actor | None = None,
    ) -> None:
        """Ensure current live database rows match the recorded post-image (D-135)."""
        if not entry.post_image:
            return

        actor_obj = actor or Actor(kind="system", id="unsql_undo_manager")
        for row in entry.post_image:
            where_clauses = [
                f"{pk} = {_format_sql_value(row.get(pk))}" for pk in entry.primary_key_columns
            ]
            check_sql = f"SELECT * FROM {entry.table_name} WHERE {' AND '.join(where_clauses)};"  # noqa: S608
            res = gateway.execute(
                check_sql,
                purpose=f"Verify no row drift on '{entry.table_name}' before undo",
                mode="read-only",
                actor=actor_obj,
            )
            if not res.rows:
                raise UndoRefusalError(
                    f"Undo refused: target row drift detected on table '{entry.table_name}'. "
                    f"Row matching primary key {where_clauses} no longer exists."
                )

            current_row = res.rows[0]
            for col, expected_val in row.items():
                if current_row.get(col) != expected_val:
                    raise UndoRefusalError(
                        f"Undo refused: target row drift detected on table '{entry.table_name}'. "
                        f"Column '{col}' was modified externally (expected '{expected_val}', "
                        f"found '{current_row.get(col)}')."
                    )

    def execute_undo(
        self,
        gateway: ExecutionGateway,
        session_id: str,
        step_id: str,
        actor: Actor,
    ) -> ExecutionGatewayResponse:
        """Execute compensating statements through the full gateway (INV-17)."""
        entry = self.load_entry(session_id, step_id)

        # 1. Verify no row drift before building compensating actions
        self.verify_no_row_drift(gateway, entry, actor=actor)

        # 2. Re-enter full gateway: compensating statements inherit NO prior approval (INV-17)
        last_response: ExecutionGatewayResponse | None = None
        for comp_sql in entry.compensating_sql:
            last_response = gateway.execute(
                raw_sql=comp_sql,
                purpose=f"Compensating action for step {step_id}",
                actor=actor,
            )

        if last_response is None:
            raise UndoRefusalError(f"No compensating statements found for step {step_id}")

        return last_response


def purge_expired_undo_journals(
    data_dir: Path | str | None = None,
    max_age_days: int = DEFAULT_UNDO_RETENTION_DAYS,
    event_bus: EventBus | None = None,
) -> int:
    """Purge undo journals older than retention limit and record audit event (D-135)."""
    base = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    undo_dir = base / "undo"
    if not undo_dir.exists():
        return 0

    cutoff = datetime.now() - timedelta(days=max_age_days)
    purged_count = 0
    purged_files: list[str] = []

    for session_folder in undo_dir.iterdir():
        if not session_folder.is_dir():
            continue
        for entry_file in session_folder.glob("*.json"):
            with contextlib.suppress(Exception):
                mtime = datetime.fromtimestamp(entry_file.stat().st_mtime)
                if mtime < cutoff:
                    purged_files.append(str(entry_file))
                    entry_file.unlink()
                    purged_count += 1

        # Clean up empty directory
        with contextlib.suppress(Exception):
            if not any(session_folder.iterdir()):
                session_folder.rmdir()

    if purged_count > 0 and event_bus is not None:
        evt_id = EventID.generate().value
        ses_id = SessionID.generate().value
        now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = {
            "purged_count": purged_count,
            "max_age_days": max_age_days,
            "purged_files": purged_files,
        }
        event_dict: dict[str, Any] = {
            "schema_version": "1.0",
            "event_id": evt_id,
            "correlation_id": evt_id,
            "session_id": ses_id,
            "turn_id": None,
            "plan_id": None,
            "step_id": None,
            "timestamp": now_str,
            "actor": {"kind": "system", "id": "unsql_undo_manager"},
            "event_type": "undo_journal_purged",
            "payload": payload,
            "seq": 1,
            "prev_hash": "0" * 64,
        }
        event_dict["event_hash"] = compute_event_hash(event_dict)
        event = AuditEvent(**event_dict)
        event_bus.publish(event)

    return purged_count
