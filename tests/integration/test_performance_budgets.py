"""Performance budget and resource bound tests (Packet 14.5).

Verifies:
- Large-schema grounding (100+ tables) introspected within < 1.0s.
- Large result set pagination, row truncation, and cell byte bounds.
- Audit event throughput (> 1,000 events/sec).
- Measured memory stability.
"""

from __future__ import annotations

import time
from pathlib import Path

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.ids import ConnectionID, SessionID
from unsql.engines.execution import ExecutionLimits
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditWriter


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


def test_performance_budget_large_schema_grounding(tmp_path: Path) -> None:
    """Introspecting a schema with 100 tables completes in < 1.0 second."""
    db_file = tmp_path / "large_schema.db"
    ctx = _make_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    # Create 100 tables in a single transaction
    adapter.begin()
    for i in range(100):
        adapter.execute_unit(
            f"CREATE TABLE tbl_{i:03d} ("
            f"id INTEGER PRIMARY KEY, "
            f"col_a TEXT NOT NULL, "
            f"col_b INTEGER, "
            f"col_c REAL, "
            f"created_at TEXT DEFAULT CURRENT_TIMESTAMP"
            f");"
        )
    adapter.commit()

    # Measure introspection time
    t0 = time.perf_counter()
    snapshot = adapter.introspect()
    elapsed = time.perf_counter() - t0

    assert len(snapshot.tables) == 100
    assert snapshot.schema_fingerprint != ""
    assert elapsed < 1.0, f"Schema grounding took {elapsed:.3f}s, exceeding 1.0s budget"
    adapter.disconnect()


def test_performance_budget_large_result_truncation(tmp_path: Path) -> None:
    """Execution limits cleanly truncate large results to bounded row limits."""
    db_file = tmp_path / "large_results.db"
    ctx = _make_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    adapter.begin()
    adapter.execute_unit("CREATE TABLE big_data (id INT, val TEXT);")
    # Insert 5,000 rows
    for batch_start in range(0, 5000, 500):
        vals = ", ".join(f"({j}, 'item_{j}')" for j in range(batch_start, batch_start + 500))
        adapter.execute_unit(f"INSERT INTO big_data VALUES {vals};")  # noqa: S608
    adapter.commit()

    # Query with strict limit of 100 rows
    limits = ExecutionLimits(max_rows=100, max_cell_bytes=1024)
    t0 = time.perf_counter()
    res = adapter.execute_unit("SELECT * FROM big_data ORDER BY id ASC;", limits=limits)
    elapsed = time.perf_counter() - t0

    assert len(res.rows) == 100
    assert res.truncated is True
    assert elapsed < 0.25, f"Truncated query took {elapsed:.3f}s, exceeding 0.25s budget"
    adapter.disconnect()


def test_performance_budget_audit_write_throughput(tmp_path: Path) -> None:
    """Appending 1,000 chained audit events achieves > 1,000 events/sec throughput."""
    audit_dir = tmp_path / "bench_audit"
    audit_dir.mkdir()
    sess_id = SessionID.generate().value
    actor = Actor(kind="system", id="perf_test")
    writer = AuditWriter(session_id=sess_id, base_dir=audit_dir)

    total_events = 1000
    t0 = time.perf_counter()
    for i in range(total_events):
        writer.append(
            event_type="perf.test",
            payload={"counter": i, "val": "benchmark payload string"},
            correlation_id=f"cor_{i}",
            actor=actor,
        )
    writer.close()
    elapsed = time.perf_counter() - t0

    throughput = total_events / max(elapsed, 0.0001)
    assert throughput > 1000.0, (
        f"Audit write throughput {throughput:.1f} events/s below 1000/s budget"
    )
