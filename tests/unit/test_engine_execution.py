"""Unit tests for execution primitives and result bounds.

Enforces D-13, D-74, INV-02, and INV-10.
"""

from __future__ import annotations

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.engines.execution import (
    DEFAULT_LIMITS,
    HARD_MAX_CELL_BYTES,
    HARD_MAX_ROWS,
    ExecutionLimits,
    format_cell_value,
    format_execution_rows,
)
from unsql.engines.sqlite import SqliteEngineAdapter


def make_context() -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name=":memory:",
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


def test_execution_limits_boundary_validation() -> None:
    """ExecutionLimits enforces min/max bounds and rejects invalid limits per D-74."""
    assert DEFAULT_LIMITS.max_rows == 1000
    assert DEFAULT_LIMITS.max_cell_bytes == 65536

    # Valid custom limits
    custom = ExecutionLimits(max_rows=500, max_cell_bytes=1024)
    assert custom.max_rows == 500
    assert custom.max_cell_bytes == 1024

    # Invalid min
    with pytest.raises(ValueError, match="max_rows must be >= 1"):
        ExecutionLimits(max_rows=0)

    with pytest.raises(ValueError, match="max_cell_bytes must be >= 1"):
        ExecutionLimits(max_cell_bytes=0)

    # Invalid max (> 100,000 rows or > 1 MiB cell)
    with pytest.raises(ValueError, match="exceeds hard maximum"):
        ExecutionLimits(max_rows=HARD_MAX_ROWS + 1)

    with pytest.raises(ValueError, match="exceeds hard maximum"):
        ExecutionLimits(max_cell_bytes=HARD_MAX_CELL_BYTES + 1)


def test_cell_truncation_preserves_primitives_and_truncates_blobs() -> None:
    """Cell formatting preserves scalars and truncates oversized text/bytes."""
    # Scalars untouched
    assert format_cell_value(42, 100) == (42, False)
    assert format_cell_value(3.14, 100) == (3.14, False)
    assert format_cell_value(True, 100) == (True, False)
    assert format_cell_value(None, 100) == (None, False)

    # Short string untouched
    assert format_cell_value("hello world", 100) == ("hello world", False)

    # Long string truncated
    long_str = "x" * 200
    res_str, trunc_str = format_cell_value(long_str, max_cell_bytes=50)
    assert trunc_str is True
    assert res_str.endswith(" [TRUNCATED]")
    assert len(res_str.replace(" [TRUNCATED]", "").encode("utf-8")) <= 50

    # Long bytes truncated
    raw_bytes = b"\x01" * 200
    res_b, trunc_b = format_cell_value(raw_bytes, max_cell_bytes=64)
    assert trunc_b is True
    assert len(res_b) == 64


def test_format_execution_rows_row_capping_and_withheld_accounting() -> None:
    """Row bounds cap rows at max_rows and report rows withheld per D-74."""
    cols = ["id", "val"]
    raw = [{"id": i, "val": f"val_{i}"} for i in range(25)]

    limits = ExecutionLimits(max_rows=10, max_cell_bytes=1024)
    rows, truncated, withheld = format_execution_rows(cols, raw, limits=limits)

    assert len(rows) == 10
    assert truncated is True
    assert withheld == 15
    assert rows[0]["id"] == 0
    assert rows[9]["id"] == 9


def test_sqlite_integration_row_and_cell_bounds() -> None:
    """SQLite execution respects configured ExecutionLimits and flags truncation."""
    ctx = make_context()
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE big_data (id INT, payload TEXT);")

        # 1. Row limit test: Insert 20 rows, query with max_rows=5
        for i in range(20):
            adapter.execute_unit("INSERT INTO big_data VALUES (?, ?);", (i, f"payload_{i}"))

        res_rows = adapter.execute_unit(
            "SELECT * FROM big_data ORDER BY id;",
            limits=ExecutionLimits(max_rows=5, max_cell_bytes=1024),
        )
        assert res_rows.status == "ok"
        assert len(res_rows.rows) == 5
        assert res_rows.truncated is True

        # 2. Cell size limit test: Insert oversized string > 64 KiB
        large_text = "A" * (70 * 1024)  # 70 KiB
        adapter.execute_unit("INSERT INTO big_data VALUES (999, ?);", (large_text,))

        # Query with default limits (64 KiB cell limit)
        res_cell = adapter.execute_unit("SELECT payload FROM big_data WHERE id = 999;")
        assert res_cell.status == "ok"
        assert res_cell.truncated is True
        cell_val = res_cell.rows[0]["payload"]
        assert " [TRUNCATED]" in cell_val


def test_sqlite_execution_when_disconnected() -> None:
    """Executing on a disconnected adapter produces structured error result."""
    ctx = make_context()
    adapter = SqliteEngineAdapter(ctx)

    res = adapter.execute_unit("SELECT 1;")
    assert res.status == "error"
    assert res.rows_affected == 0
    assert res.transaction_outcome == "outcome_unknown"
    assert res.verification_result.passed is False
