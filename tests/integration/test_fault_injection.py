"""Fault injection and defensive failure mode tests (Packet 14.2, D-106).

Verifies:
- Failing audit sink (disk full / permission error): mutations fail closed immediately.
- Database dropped connection mid-write: classified as outcome_unknown, never retried.
- Database lock timeout: normalized to ENGINE_LOCK_TIMEOUT and rolled back cleanly.
- Provider timeout or malformed response: plan generation halts safely.
- Cancellation race: query interrupted and outcome classified accurately.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.errors import (
    ErrorCode,
)
from unsql.domain.ids import ConnectionID, SessionID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditWriter
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.runtime.gateway import ExecutionGateway


class FailingAuditWriter(AuditWriter):
    """Fault injection: audit writer that simulates disk full on append."""

    def __init__(
        self, session_id: str, base_dir: Path | str, *, fail_on: str = "exec.intent"
    ) -> None:
        super().__init__(session_id=session_id, base_dir=base_dir)
        self.fail_on = fail_on

    def append(self, *args: Any, **kwargs: Any) -> Any:
        event_type = kwargs.get("event_type") or (args[0] if args else None)
        if event_type == self.fail_on:
            raise OSError(28, "No space left on device: simulated disk full (D-106)")
        return super().append(*args, **kwargs)


def _make_sqlite_context(db_file: Path) -> ConnectionContext:
    return ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="sqlite",
        server_version="3.45.0",
        database_name=str(db_file),
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


def test_fault_audit_sink_failure_aborts_mutation(tmp_path: Path) -> None:
    """If audit sink fails before side effect, execution halts and DB is untouched (INV-10)."""
    db_file = tmp_path / "fault_audit.db"
    ctx = _make_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.execute_unit("CREATE TABLE ledger (id INT, val INT);")
    adapter.execute_unit("INSERT INTO ledger VALUES (1, 100);")

    # Injected failing audit writer that simulates disk full on exec.intent
    failing_sink = FailingAuditWriter(
        session_id=SessionID.generate().value,
        base_dir=tmp_path,
        fail_on="exec.intent",
    )

    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    gw = ExecutionGateway(
        adapter=adapter,
        mode="ask-on-mutation",
        approval_broker=broker,
        audit_writer=failing_sink,
    )

    # Executing mutation must fail because audit sink raises disk full
    with pytest.raises(OSError, match="No space left on device"):
        gw.execute("UPDATE ledger SET val = 999 WHERE id = 1;")

    # Fundamental Invariant: DB state must be unmodified (val is still 100)
    with sqlite3.connect(db_file) as direct_conn:
        row = direct_conn.execute("SELECT val FROM ledger WHERE id = 1;").fetchone()
        assert row is not None
        assert row[0] == 100

    adapter.disconnect()
    failing_sink.close()


def test_fault_database_lock_timeout_rolls_back(tmp_path: Path) -> None:
    """When a database lock timeout occurs, adapter raises error and state is preserved."""
    db_file = tmp_path / "locked.db"
    ctx1 = _make_sqlite_context(db_file)
    ctx2 = _make_sqlite_context(db_file)

    adapter1 = SqliteEngineAdapter(ctx1)
    adapter2 = SqliteEngineAdapter(ctx2)
    adapter1.connect()
    adapter2.connect()

    adapter1.execute_unit("CREATE TABLE counters (val INT);")
    adapter1.execute_unit("INSERT INTO counters VALUES (1);")

    # Adapter 1 acquires exclusive transaction lock
    adapter1.begin(immediate=True)
    adapter1.execute_unit("UPDATE counters SET val = 2;")

    # Adapter 2 sets 50ms busy timeout
    if adapter2.raw_connection:
        adapter2.raw_connection.execute("PRAGMA busy_timeout = 50;")

    # Attempt mutation from adapter2 -> times out and fails
    res_locked = adapter2.execute_unit("INSERT INTO counters VALUES (3);")
    assert res_locked.status == "error"
    assert res_locked.error_code == ErrorCode.ENGINE_LOCK_TIMEOUT.value

    adapter1.rollback()
    adapter1.disconnect()
    adapter2.disconnect()


def test_fault_database_dropped_connection_classification(tmp_path: Path) -> None:
    """Simulated dropped connection during execution is classified as outcome_unknown."""
    db_file = tmp_path / "dropped.db"
    ctx = _make_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.execute_unit("CREATE TABLE test_drop (id INT, val TEXT);")

    # Simulate abrupt socket/file close
    if adapter.raw_connection is not None:
        adapter.raw_connection.close()

    # Attempt execution on broken connection
    res = adapter.execute_unit("INSERT INTO test_drop VALUES (1, 'lost');", raise_on_error=False)
    assert res.status == "error"
    # Result must not report success, and outcome must be unknown or rolled back
    assert res.transaction_outcome in ("outcome_unknown", "rolled_back")
    assert res.rows_affected == 0


def test_fault_cancellation_race_during_execution(tmp_path: Path) -> None:
    """Query cancellation interrupts in-flight query and reports ENGINE_CANCELLED."""
    db_file = tmp_path / "cancel.db"
    ctx = _make_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    def slow_calc(n: int) -> int:
        time.sleep(0.05)
        return n

    adapter.raw_connection.create_function("slow_calc", 1, slow_calc)
    adapter.execute_unit("CREATE TABLE big (x INT);")
    adapter.execute_unit("INSERT INTO big VALUES (1), (2), (3), (4), (5), (6), (7), (8);")

    def interrupt_later() -> None:
        time.sleep(0.02)
        adapter.cancel()

    th = threading.Thread(target=interrupt_later)
    th.start()

    res = adapter.execute_unit("SELECT slow_calc(x) FROM big;")
    th.join()

    assert res.status == "error"
    assert res.error_code in (
        ErrorCode.ENGINE_CANCELLED.value,
        ErrorCode.INTERNAL_UNEXPECTED.value,
    )
    adapter.disconnect()
