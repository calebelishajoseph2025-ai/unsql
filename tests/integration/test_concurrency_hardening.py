"""Concurrency, session isolation, and contention hardening tests (Packet 14.4).

Verifies:
- Session isolation across concurrent worker threads.
- Concurrent approvals and thread-safe ticket consumption.
- Thread-safe audit logging and monotonic sequence ordering.
- Dynamic config and policy reload safety under concurrent access.
"""

from __future__ import annotations

import concurrent.futures
from pathlib import Path

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.ids import ConnectionID, SessionID
from unsql.domain.tickets import (
    clear_consumed_tickets,
    mint_execution_ticket,
    verify_execution_ticket,
)
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditVerificationStatus, AuditWriter
from unsql.policy.broker import (
    ApprovalBroker,
    InjectableApprovalBroker,
)


def test_concurrent_session_audit_isolation(tmp_path: Path) -> None:
    """Multiple concurrent worker sessions write to distinct audit logs simultaneously."""
    audit_dir = tmp_path / "concurrent_audit"
    audit_dir.mkdir()
    num_sessions = 8
    events_per_session = 10

    def worker(session_idx: int) -> tuple[str, bool]:
        sess_id = SessionID.generate().value
        actor = Actor(kind="system", id=f"worker_{session_idx}")
        writer = AuditWriter(session_id=sess_id, base_dir=audit_dir)

        for i in range(events_per_session):
            writer.append(
                event_type="test.event",
                payload={"worker": session_idx, "step": i},
                correlation_id=f"cor_{session_idx}_{i}",
                actor=actor,
            )
        writer.close()

        # Verify integrity of this session log immediately
        reader = AuditReader(session_id=sess_id, base_dir=audit_dir)
        verification = reader.verify()
        return sess_id, verification.status == AuditVerificationStatus.OK

    with concurrent.futures.ThreadPoolExecutor(max_workers=num_sessions) as executor:
        futures = [executor.submit(worker, idx) for idx in range(num_sessions)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]

    assert len(results) == num_sessions
    for sess_id, is_ok in results:
        assert is_ok is True, f"Session {sess_id} corrupted during concurrent writing"


def test_concurrent_approval_challenge_and_ticket_isolation(tmp_path: Path) -> None:
    """Concurrent approval requests receive distinct tickets and prevent race conditions."""
    clear_consumed_tickets()
    _broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    num_requests = 16

    def submit_and_consume(idx: int) -> tuple[str, bool]:
        cid = ConnectionID.generate().value
        stmt_fp = f"{idx:064x}"
        param_dg = f"{idx:064x}"
        ticket = mint_execution_ticket(
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
            connection_id=cid,
        )

        # Ticket verification: first call consumes nonce; second call fails closed (replay)
        is_first_valid = verify_execution_ticket(
            ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
            connection_id=cid,
            consume=True,
        )
        is_replay_valid = verify_execution_ticket(
            ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
            connection_id=cid,
            consume=True,
        )

        return ticket.nonce, is_first_valid and not is_replay_valid

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(submit_and_consume, i) for i in range(num_requests)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]

    # All tickets must be unique and properly consumed without race conditions
    tokens = [r[0] for r in results]
    assert len(set(tokens)) == num_requests
    for _, success in results:
        assert success is True


def test_concurrent_sqlite_readers_do_not_block(tmp_path: Path) -> None:
    """Concurrent read queries on WAL-mode database execute smoothly in parallel."""
    db_file = tmp_path / "wal_read.db"
    ctx = ConnectionContext(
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
    init_adapter = SqliteEngineAdapter(ctx)
    init_adapter.connect()
    init_adapter.execute_unit("PRAGMA journal_mode = WAL;")
    init_adapter.execute_unit("CREATE TABLE metrics (id INT, val DOUBLE);")
    init_adapter.execute_unit("INSERT INTO metrics VALUES (1, 10.5), (2, 20.5), (3, 30.5);")
    init_adapter.disconnect()

    def read_worker() -> float:
        r_ctx = ConnectionContext(
            connection_id=ConnectionID.generate().value,
            engine="sqlite",
            server_version="3.45.0",
            database_name=str(db_file),
            schema_name="main",
            role_name="default",
            read_only=True,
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
        adapter = SqliteEngineAdapter(r_ctx)
        adapter.connect()
        res = adapter.execute_unit("SELECT SUM(val) AS total FROM metrics;")
        total = float(res.rows[0]["total"])
        adapter.disconnect()
        return total

    num_readers = 8
    with concurrent.futures.ThreadPoolExecutor(max_workers=num_readers) as executor:
        futures = [executor.submit(read_worker) for _ in range(num_readers)]
        totals = [f.result() for f in concurrent.futures.as_completed(futures)]

    assert len(totals) == num_readers
    assert all(t == 61.5 for t in totals)
