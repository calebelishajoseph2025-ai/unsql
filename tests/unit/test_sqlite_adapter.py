"""Unit tests for SQLite engine adapter.

Enforces INV-02, INV-09, INV-13, D-13, D-15, D-73, and D-77.
"""

from __future__ import annotations

import pathlib
import threading
import time

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.sqlite import (
    BOOTSTRAP_READONLY_STATEMENTS,
    BOOTSTRAP_STATEMENTS,
    SqliteEngineAdapter,
)


def make_context(
    db_path: str = ":memory:",
    *,
    read_only: bool = False,
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=read_only,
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


def test_sqlite_bootstrap_statements_are_constant() -> None:
    """Bootstrap statements are constant and immutable per D-77."""
    assert isinstance(BOOTSTRAP_STATEMENTS, tuple)
    assert isinstance(BOOTSTRAP_READONLY_STATEMENTS, tuple)
    assert "PRAGMA foreign_keys = ON;" in BOOTSTRAP_STATEMENTS
    assert "PRAGMA busy_timeout = 5000;" in BOOTSTRAP_STATEMENTS
    assert "PRAGMA query_only = ON;" in BOOTSTRAP_READONLY_STATEMENTS


@pytest.mark.invariant("INV-02", "positive")
def test_sqlite_in_memory_lifecycle_and_health() -> None:
    """Connect to in-memory SQLite, verify health check, and disconnect cleanly."""
    ctx = make_context(":memory:")
    adapter = SqliteEngineAdapter(ctx)

    assert not adapter.is_connected()
    unconnected_health = adapter.health_check()
    assert unconnected_health.ok is False

    with adapter:
        assert adapter.is_connected()
        health = adapter.health_check()
        assert health.ok is True
        assert health.latency_ms >= 0.0
        assert health.server_version != ""

    assert not adapter.is_connected()


def test_sqlite_parameterized_crud_and_row_factory(tmp_path: pathlib.Path) -> None:
    """Execute parameterized DDL and DML statements with row formatting."""
    db_file = tmp_path / "test_crud.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        res_ddl = adapter.execute_unit(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, age INTEGER);"
        )
        assert res_ddl.status == "ok"

        res_ins1 = adapter.execute_unit(
            "INSERT INTO users (name, age) VALUES (?, ?);",
            ("Alice", 30),
        )
        assert res_ins1.status == "ok"
        assert res_ins1.rows_affected == 1

        res_ins2 = adapter.execute_unit(
            "INSERT INTO users (name, age) VALUES (:name, :age);",
            {"name": "Bob", "age": 25},
        )
        assert res_ins2.status == "ok"
        assert res_ins2.rows_affected == 1

        res_sel = adapter.execute_unit(
            "SELECT id, name, age FROM users WHERE age > ? ORDER BY id;",
            (20,),
        )
        assert res_sel.status == "ok"
        assert res_sel.columns == ["id", "name", "age"]
        assert len(res_sel.rows) == 2
        assert res_sel.rows[0]["name"] == "Alice"
        assert res_sel.rows[1]["name"] == "Bob"


def test_sqlite_transaction_commit_and_rollback(tmp_path: pathlib.Path) -> None:
    """Transactions commit changes or cleanly roll back on demand."""
    db_file = tmp_path / "test_tx.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT);")

        # Rollback test
        adapter.begin(immediate=True)
        adapter.execute_unit("INSERT INTO items (title) VALUES ('temp');")
        adapter.rollback()

        res_after_rb = adapter.execute_unit("SELECT COUNT(*) AS c FROM items;")
        assert res_after_rb.rows[0]["c"] == 0

        # Commit test
        adapter.begin(immediate=True)
        adapter.execute_unit("INSERT INTO items (title) VALUES ('persistent');")
        adapter.commit()

        res_after_commit = adapter.execute_unit("SELECT COUNT(*) AS c FROM items;")
        assert res_after_commit.rows[0]["c"] == 1


def test_sqlite_savepoint_rollback_and_release(tmp_path: pathlib.Path) -> None:
    """Savepoints allow partial rollback within active transactions."""
    db_file = tmp_path / "test_savepoint.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, msg TEXT);")

        adapter.begin(immediate=True)
        adapter.execute_unit("INSERT INTO audit_log (msg) VALUES ('step 1');")

        adapter.create_savepoint("sp_partial")
        adapter.execute_unit("INSERT INTO audit_log (msg) VALUES ('step 2 to rollback');")

        adapter.rollback_savepoint("sp_partial")
        adapter.commit()

        res = adapter.execute_unit("SELECT msg FROM audit_log ORDER BY id;")
        assert len(res.rows) == 1
        assert res.rows[0]["msg"] == "step 1"


def test_sqlite_savepoint_identifier_injection_prevention() -> None:
    """Savepoint names with injection payloads are rejected before execution."""
    ctx = make_context(":memory:")
    adapter = SqliteEngineAdapter(ctx)
    with adapter:
        with pytest.raises(EngineError) as exc_info:
            adapter.create_savepoint("sp1; DROP TABLE users;")
        assert exc_info.value.error_code == ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT


@pytest.mark.invariant("INV-09", "positive")
def test_sqlite_read_only_mode_enforcement(tmp_path: pathlib.Path) -> None:
    """Read-only SQLite connections reject write operations at engine level (D-15)."""
    db_file = tmp_path / "readonly_test.db"

    write_ctx = make_context(str(db_file), read_only=False)
    with SqliteEngineAdapter(write_ctx) as write_adapter:
        write_adapter.execute_unit("CREATE TABLE metrics (name TEXT, val INT);")
        write_adapter.execute_unit("INSERT INTO metrics VALUES ('cpu', 42);")

    ro_ctx = make_context(str(db_file), read_only=True)
    with SqliteEngineAdapter(ro_ctx) as ro_adapter:
        sel_res = ro_adapter.execute_unit("SELECT val FROM metrics WHERE name = 'cpu';")
        assert sel_res.status == "ok"
        assert sel_res.rows[0]["val"] == 42

        write_res = ro_adapter.execute_unit("INSERT INTO metrics VALUES ('mem', 80);")
        assert write_res.status == "error"
        assert write_res.error_code == ErrorCode.POLICY_DENIED.value

        with pytest.raises(EngineError) as exc_info:
            ro_adapter.execute_unit(
                "INSERT INTO metrics VALUES ('mem', 80);",
                raise_on_error=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED


def test_sqlite_foreign_key_and_constraint_normalization() -> None:
    """PRAGMA foreign_keys=ON is active and constraints map to ENGINE_CONSTRAINT_VIOLATION."""
    ctx = make_context(":memory:")
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE parents (id INTEGER PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE children ("
            "  id INTEGER PRIMARY KEY, "
            "  parent_id INTEGER NOT NULL REFERENCES parents(id), "
            "  email TEXT UNIQUE NOT NULL"
            ");"
        )

        res_fk = adapter.execute_unit(
            "INSERT INTO children (id, parent_id, email) VALUES (1, 999, 'child@test.com');"
        )
        assert res_fk.status == "error"
        assert res_fk.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION.value

        adapter.execute_unit("INSERT INTO parents (id) VALUES (1);")
        res_ok = adapter.execute_unit(
            "INSERT INTO children (id, parent_id, email) VALUES (1, 1, 'child@test.com');"
        )
        assert res_ok.status == "ok"

        res_uq = adapter.execute_unit(
            "INSERT INTO children (id, parent_id, email) VALUES (2, 1, 'child@test.com');"
        )
        assert res_uq.status == "error"
        assert res_uq.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION.value

        res_nn = adapter.execute_unit(
            "INSERT INTO children (id, parent_id, email) VALUES (3, 1, NULL);"
        )
        assert res_nn.status == "error"
        assert res_nn.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION.value


def test_sqlite_syntax_and_missing_resource_normalization() -> None:
    """Syntax errors and missing tables map to distinct ErrorCodes."""
    ctx = make_context(":memory:")
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        res_syn = adapter.execute_unit("SELECT 1 + *;")
        assert res_syn.status == "error"
        assert res_syn.error_code == ErrorCode.ANALYSIS_UNPARSEABLE.value

        res_nf = adapter.execute_unit("SELECT * FROM non_existent_table_xyz;")
        assert res_nf.status == "error"
        assert res_nf.error_code == ErrorCode.ANALYSIS_AMBIGUOUS_TARGET.value


def test_sqlite_lock_busy_detection(tmp_path: pathlib.Path) -> None:
    """Concurrent conflicting write transactions trigger ENGINE_LOCK_TIMEOUT."""
    db_file = tmp_path / "test_lock.db"
    ctx1 = make_context(str(db_file), connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FA1")
    ctx2 = make_context(str(db_file), connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FA2")

    adapter1 = SqliteEngineAdapter(ctx1)
    adapter2 = SqliteEngineAdapter(ctx2)

    with adapter1, adapter2:
        adapter1.execute_unit("CREATE TABLE counters (val INT);")
        adapter1.execute_unit("INSERT INTO counters VALUES (1);")

        adapter1.begin(immediate=True)
        adapter1.execute_unit("UPDATE counters SET val = 2;")

        if adapter2.raw_connection:
            adapter2.raw_connection.execute("PRAGMA busy_timeout = 50;")

        res_locked = adapter2.execute_unit("INSERT INTO counters VALUES (3);")
        assert res_locked.status == "error"
        assert res_locked.error_code == ErrorCode.ENGINE_LOCK_TIMEOUT.value

        adapter1.commit()


@pytest.mark.invariant("INV-13", "positive")
def test_sqlite_cancel_interrupt(tmp_path: pathlib.Path) -> None:
    """Calling adapter.cancel() invokes interrupt on underlying connection."""
    db_file = tmp_path / "test_cancel.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        assert adapter.raw_connection is not None

        def slow_calc(n: int) -> int:
            time.sleep(0.05)
            return n

        adapter.raw_connection.create_function("slow_calc", 1, slow_calc)
        adapter.execute_unit("CREATE TABLE big (x INT);")
        adapter.execute_unit(
            "INSERT INTO big VALUES (1), (2), (3), (4), (5), (6), (7), (8), (9), (10);"
        )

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


@pytest.mark.invariant("INV-13", "negative")
def test_negative_control_cannot_claim_cancellation_when_committed(tmp_path: pathlib.Path) -> None:
    """Negative control: committed statement cannot falsely claim driver_confirmed cancel."""
    db_file = tmp_path / "test_cancel_neg.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        # A fast statement that completes immediately
        res = adapter.execute_unit("SELECT 42 AS ans;")
        # Late cancellation signal after execution finished
        adapter.cancel()

        # The completed execution result honestly retains committed/ok state, NOT cancel
        assert res.status == "ok"
        assert res.cancellation_state != "driver_confirmed"
        assert res.cancellation_state == "not_cancelled"


def test_sqlite_full_contract_flow(tmp_path: pathlib.Path) -> None:
    """Full lifecycle: connect -> introspect -> execute parameterized -> verify -> disconnect."""
    db_file = tmp_path / "full_flow.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit(
            "CREATE TABLE products ("
            "  id INTEGER PRIMARY KEY, "
            "  name TEXT NOT NULL, "
            "  price REAL NOT NULL"
            ");"
        )
        adapter.execute_unit(
            "CREATE VIEW active_products AS SELECT * FROM products WHERE price > 0;"
        )

        snapshot = adapter.introspect()
        assert snapshot.connection_id == ctx.connection_id
        assert len(snapshot.tables) == 1
        assert snapshot.tables[0].name == "products"
        assert len(snapshot.views) == 1
        assert snapshot.views[0].name == "active_products"
        assert len(snapshot.schema_fingerprint) == 64

        ins_res = adapter.execute_unit(
            "INSERT INTO products (name, price) VALUES (?, ?);",
            ("Widget", 19.99),
        )
        assert ins_res.status == "ok"
        assert ins_res.rows_affected == 1

        sel_res = adapter.execute_unit("SELECT * FROM active_products;")
        assert sel_res.status == "ok"
        assert len(sel_res.rows) == 1
        assert sel_res.rows[0]["name"] == "Widget"
        assert sel_res.rows[0]["price"] == 19.99

    assert not adapter.is_connected()
