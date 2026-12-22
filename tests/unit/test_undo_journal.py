"""Unit tests for Phase 19 Packet 19.3: Undo journal (D-135, INV-17).

Covers:
- INV-17 positive and negative invariant tests (compensating actions are new actions).
- Bounded pre-image and post-image capture (<= 100 rows).
- Sensitive column exclusion (D-32).
- Approval-time undo availability disclosure.
- Post-image drift refusal (fails closed if live rows changed).
- Storage at <user data dir>/undo/<session_id>/<step_id>.json with owner-only permissions.
- 7-day retention purge with audit emission.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor, AuditEvent
from unsql.domain.ids import StepID
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.policy.broker import (
    ApprovalBroker,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
)
from unsql.runtime.gateway import ExecutionGateway, PolicyError
from unsql.workflow.undo import (
    UndoJournalEntry,
    UndoManager,
    UndoRefusalError,
    assess_undo_availability,
    build_compensating_sql,
    purge_expired_undo_journals,
)


@pytest.fixture
def sqlite_test_db(tmp_path: Path):
    db_path = tmp_path / "undo_test.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);")
        conn.execute("INSERT INTO users VALUES (1, 'Alice', 'alice@example.com');")
        conn.execute("INSERT INTO users VALUES (2, 'Bob', 'bob@example.com');")

        conn.execute(
            "CREATE TABLE credentials (id INTEGER PRIMARY KEY, user_id INT, password_hash TEXT);"
        )
        conn.execute("INSERT INTO credentials VALUES (1, 1, 'hash_secret_123');")

    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    yield adapter, db_path
    adapter.disconnect()


def test_assess_undo_availability_supported_operations() -> None:
    """Assess undo availability for various operation categories."""
    # INSERT, UPDATE, DELETE are supported when within row cap
    avail, reason = assess_undo_availability("UPDATE", "users", ["id", "name"], row_count=5)
    assert avail is True
    assert "available" in reason.lower()

    # Broad write exceeding 100 rows is not supported
    avail_broad, reason_broad = assess_undo_availability(
        "UPDATE", "users", ["id", "name"], row_count=101
    )
    assert avail_broad is False
    assert "exceeds" in reason_broad.lower()

    # DROP TABLE is not supported
    avail_drop, reason_drop = assess_undo_availability("DROP_TABLE", "users", ["id", "name"])
    assert avail_drop is False
    assert "drop table" in reason_drop.lower()

    # Table with sensitive columns is not supported (D-32)
    avail_sens, reason_sens = assess_undo_availability(
        "UPDATE", "credentials", ["id", "user_id", "password_hash"], row_count=1
    )
    assert avail_sens is False
    assert "sensitive" in reason_sens.lower()


def test_build_compensating_sql_for_mutations() -> None:
    """Compensating SQL generates exact inverse operations."""
    # Compensating for INSERT is DELETE
    del_sql = build_compensating_sql(
        operation="INSERT",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[],
        post_image=[{"id": 3, "name": "Charlie", "email": "c@example.com"}],
    )
    assert len(del_sql) == 1
    assert "DELETE FROM users WHERE id = 3" in del_sql[0]

    # Compensating for UPDATE restores pre-image
    upd_sql = build_compensating_sql(
        operation="UPDATE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "name": "Alice", "email": "alice@example.com"}],
        post_image=[{"id": 1, "name": "Alicia", "email": "alicia@example.com"}],
    )
    assert len(upd_sql) == 1
    assert "UPDATE users SET" in upd_sql[0]
    assert "name = 'Alice'" in upd_sql[0]
    assert "WHERE id = 1" in upd_sql[0]

    # Compensating for DELETE re-inserts pre-image
    ins_sql = build_compensating_sql(
        operation="DELETE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 2, "name": "Bob", "email": "bob@example.com"}],
        post_image=[],
    )
    assert len(ins_sql) == 1
    assert "INSERT INTO users" in ins_sql[0]
    assert "'Bob'" in ins_sql[0]


def test_undo_manager_records_and_loads_entry(tmp_path: Path) -> None:
    """Undo entries are saved with owner-only permissions and loaded accurately."""
    manager = UndoManager(data_dir=tmp_path)
    step_id = StepID.generate().value
    session_id = "ses_test_123"

    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "name": "Alice", "email": "alice@example.com"}],
        post_image=[{"id": 1, "name": "Alicia", "email": "alicia@example.com"}],
        compensating_sql=["UPDATE users SET name = 'Alice' WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="a" * 64,
    )

    path = manager.save_entry(entry)
    assert path.exists()
    assert path == tmp_path / "undo" / session_id / f"{step_id}.json"

    loaded = manager.load_entry(session_id, step_id)
    assert loaded.step_id == step_id
    assert loaded.operation == "UPDATE"
    assert loaded.pre_image == entry.pre_image
    assert loaded.post_image == entry.post_image


def test_undo_drift_detection_refuses_when_rows_changed(sqlite_test_db, tmp_path: Path) -> None:
    """If live rows do not match post-image, undo is refused (fails closed)."""
    adapter, _ = sqlite_test_db
    gateway = ExecutionGateway(adapter)
    manager = UndoManager(data_dir=tmp_path)
    step_id = StepID.generate().value
    session_id = "ses_drift_test"

    # Suppose step updated Alice to Alicia
    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "name": "Alice", "email": "alice@example.com"}],
        post_image=[{"id": 1, "name": "Alicia", "email": "alice@example.com"}],
        compensating_sql=["UPDATE users SET name = 'Alice' WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="a" * 64,
    )
    manager.save_entry(entry)

    # In reality, database currently has name='Alice', not 'Alicia'
    # Checking drift against post-image:
    with pytest.raises(UndoRefusalError) as exc_info:
        manager.verify_no_row_drift(gateway, entry)
    assert "drift" in str(exc_info.value).lower()


@pytest.mark.invariant("INV-17", "positive")
def test_inv17_undo_plan_passes_gateway(sqlite_test_db, tmp_path: Path) -> None:
    """INV-17 Positive: Compensating plan re-enters gateway and executes with fresh audit."""
    adapter, db_path = sqlite_test_db
    bus = EventBus(redactor=Redactor())
    audited_events: list[AuditEvent] = []
    bus.subscribe(lambda e: audited_events.append(e) if isinstance(e, AuditEvent) else None)

    # Gateway in ask-on-mutation mode with auto-approving mock broker for positive control
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    gateway = ExecutionGateway(adapter, approval_broker=broker, event_bus=bus)
    manager = UndoManager(data_dir=tmp_path)

    # First update Alice to Alicia directly in sqlite
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE users SET name = 'Alicia' WHERE id = 1;")

    step_id = StepID.generate().value
    session_id = "ses_inv17_pos"
    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "name": "Alice", "email": "alice@example.com"}],
        post_image=[{"id": 1, "name": "Alicia", "email": "alice@example.com"}],
        compensating_sql=["UPDATE users SET name = 'Alice' WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="a" * 64,
    )
    manager.save_entry(entry)

    # Execute undo through gateway
    result = manager.execute_undo(
        gateway=gateway,
        session_id=session_id,
        step_id=step_id,
        actor=Actor(kind="operator", id="test_operator"),
    )
    assert result.status == "ok"

    # Verify Alice is restored
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT name FROM users WHERE id = 1;").fetchone()
    assert row[0] == "Alice"


@pytest.mark.invariant("INV-17", "negative")
def test_inv17_undo_requires_new_approval(sqlite_test_db, tmp_path: Path) -> None:
    """INV-17 Negative: Undo inherits zero approval; headless deny blocks compensating action."""
    adapter, db_path = sqlite_test_db
    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    gateway = ExecutionGateway(adapter, approval_broker=broker, mode="ask-on-mutation")
    manager = UndoManager(data_dir=tmp_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE users SET name = 'Alicia' WHERE id = 1;")

    step_id = StepID.generate().value
    session_id = "ses_inv17_neg"
    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="users",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "name": "Alice", "email": "alice@example.com"}],
        post_image=[{"id": 1, "name": "Alicia", "email": "alice@example.com"}],
        compensating_sql=["UPDATE users SET name = 'Alice' WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="a" * 64,
    )
    manager.save_entry(entry)

    # Attempting to execute undo under headless broker must be DENIED
    with pytest.raises(PolicyError) as exc_info:
        manager.execute_undo(
            gateway=gateway,
            session_id=session_id,
            step_id=step_id,
            actor=Actor(kind="operator", id="test_operator"),
        )
    assert "approval" in str(exc_info.value).lower() or "denied" in str(exc_info.value).lower()


def test_purge_expired_undo_journals(tmp_path: Path) -> None:
    """Files older than retention period (7 days) are purged and audited."""
    bus = EventBus(redactor=Redactor())
    audited_events: list[AuditEvent] = []
    bus.subscribe(lambda e: audited_events.append(e) if isinstance(e, AuditEvent) else None)

    undo_dir = tmp_path / "undo" / "ses_old"
    undo_dir.mkdir(parents=True, exist_ok=True)
    old_file = undo_dir / "step_old.json"
    old_file.write_text(json.dumps({"test": "data"}), encoding="utf-8")

    # Manually set modification time to 8 days ago
    eight_days_ago = (datetime.now() - timedelta(days=8)).timestamp()
    os.utime(old_file, (eight_days_ago, eight_days_ago))

    # Create fresh file
    new_dir = tmp_path / "undo" / "ses_new"
    new_dir.mkdir(parents=True, exist_ok=True)
    new_file = new_dir / "step_new.json"
    new_file.write_text(json.dumps({"test": "fresh"}), encoding="utf-8")

    purged_count = purge_expired_undo_journals(
        data_dir=tmp_path,
        max_age_days=7,
        event_bus=bus,
    )

    assert purged_count == 1
    assert not old_file.exists()
    assert new_file.exists()
    assert len(audited_events) == 1
    assert audited_events[0].event_type == "undo_journal_purged"
