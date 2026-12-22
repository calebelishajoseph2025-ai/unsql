"""Unit tests for Phase 19 Packet 19.4: Safety-net export (D-136).

Covers:
- Pre-mutation export offer before DROP TABLE, TRUNCATE, or broad DELETE/UPDATE.
- Row thresholds: interactive offer up to 100,000 rows; auto-export up to 10,000 rows.
- Invariant: Never silent, never automatic unless always=true and <= 10,000 rows.
- Rejection of tables exceeding 100,000 rows.
- Execution through Phase 9 exporter and path policy (D-99).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.io.exporter import export_query_results
from unsql.io.paths import PathPolicy
from unsql.runtime.gateway import ExecutionGateway
from unsql.workflow.safety_net import (
    SafetyNetConfig,
    evaluate_safety_net,
    execute_safety_net_export,
)


def test_evaluate_safety_net_interactive_offer() -> None:
    """Operations on tables <= 100,000 rows trigger interactive safety-net offer."""
    cfg = SafetyNetConfig(always=False)

    # DROP TABLE on 50,000 rows
    dec_drop = evaluate_safety_net(
        operation="DROP TABLE",
        table_name="orders",
        row_count=50_000,
        config=cfg,
    )
    assert dec_drop.eligible is True
    assert dec_drop.auto_export is False
    assert dec_drop.offer_message is not None
    assert "orders" in dec_drop.offer_message
    assert "50,000" in dec_drop.offer_message

    # TRUNCATE on 8,000 rows (without always=true, it's interactive, never automatic)
    dec_trunc = evaluate_safety_net(
        operation="TRUNCATE",
        table_name="audit_log",
        row_count=8_000,
        config=cfg,
    )
    assert dec_trunc.eligible is True
    assert dec_trunc.auto_export is False

    # Broad DELETE on 99,000 rows
    dec_del = evaluate_safety_net(
        operation="DELETE",
        table_name="events",
        row_count=99_000,
        config=cfg,
        is_broad=True,
    )
    assert dec_del.eligible is True
    assert dec_del.auto_export is False


def test_evaluate_safety_net_always_setting() -> None:
    """When always=true, tables <= 10,000 rows auto-export; > 10,000 rows remain interactive."""
    cfg = SafetyNetConfig(always=True)

    # 5,000 rows with always=true -> auto_export = True
    dec_small = evaluate_safety_net(
        operation="DROP TABLE",
        table_name="temp_users",
        row_count=5_000,
        config=cfg,
    )
    assert dec_small.eligible is True
    assert dec_small.auto_export is True
    assert dec_small.offer_message is not None
    assert "automatically" in dec_small.offer_message.lower()

    # 25,000 rows with always=true -> auto_export = False (never automatic above 10,000 rows)
    dec_medium = evaluate_safety_net(
        operation="DROP TABLE",
        table_name="archive_users",
        row_count=25_000,
        config=cfg,
    )
    assert dec_medium.eligible is True
    assert dec_medium.auto_export is False
    assert dec_medium.offer_message is not None
    assert "automatically" not in dec_medium.offer_message.lower()


def test_evaluate_safety_net_ineligible_conditions() -> None:
    """Tables > 100,000 rows, empty tables, or bounded operations do not trigger safety-net."""
    cfg = SafetyNetConfig(always=True)

    # Exceeds 100,000 rows cap -> not eligible
    dec_large = evaluate_safety_net(
        operation="DROP TABLE",
        table_name="huge_log",
        row_count=100_001,
        config=cfg,
    )
    assert dec_large.eligible is False
    assert dec_large.auto_export is False
    assert dec_large.offer_message is None

    # Bounded DELETE (is_broad=False) -> handled by undo journal, not safety-net export
    dec_bounded = evaluate_safety_net(
        operation="DELETE",
        table_name="users",
        row_count=1,
        config=cfg,
        is_broad=False,
    )
    assert dec_bounded.eligible is False


def test_execute_safety_net_export(tmp_path: Path) -> None:
    """Safety-net export queries table and writes CSV through export path policy."""
    db_path = tmp_path / "safety_test.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, price REAL);")
        conn.execute("INSERT INTO products VALUES (1, 'Widget', 19.99);")
        conn.execute("INSERT INTO products VALUES (2, 'Gadget', 49.95);")

    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    gateway = ExecutionGateway(adapter)

    exports_dir = tmp_path / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    path_policy = PathPolicy(export_dir=exports_dir)

    try:
        report = execute_safety_net_export(
            gateway=gateway,
            table_name="products",
            export_dir=exports_dir,
            path_policy=path_policy,
            exporter_fn=export_query_results,
            actor=Actor(kind="operator", id="test_op"),
        )

        assert report.rows_exported == 2
        assert Path(report.output_path).exists()
        content = Path(report.output_path).read_text(encoding="utf-8")
        assert "Widget" in content
        assert "Gadget" in content
    finally:
        adapter.disconnect()
