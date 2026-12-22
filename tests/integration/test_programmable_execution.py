"""Integration tests for programmable execution path (Packet 17.7, D-123).

Verifies:
1. CALL and DO execution on live PostgreSQL inside transaction.
2. Declared write set enforcement (allowed = declared + trigger cascades).
3. Rollback on undeclared writes with reason 'undeclared_write'.
4. Rollback on undeclared schema changes with reason 'undeclared_schema_change'.
5. Fresh approval enforcement (120s expiry, trusted session bypassed).
6. Approval strength: ask for observed, ask_typed for unobserved/destructive.
7. Output capture capped at 64 KiB and secret-redacted.
8. Audit events: analysis, preview, observed, rolled_back.
9. MCP actor denied (D-101, D-117).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from tests.unit.test_postgres_adapter import create_postgres_context
from tests.unit.test_sqlite_adapter import make_context as create_sqlite_context
from unsql.domain.contracts import Actor
from unsql.domain.errors import PolicyError
from unsql.domain.ids import SessionID
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.policy.broker import ApprovalBroker, ApprovalResponse, InjectableApprovalBroker
from unsql.runtime.programmable_execution import (
    ProgrammableExecutionCoordinator,
    ProgrammableExecutionRequest,
)


def test_mcp_actor_denied_programmable_execution() -> None:
    """Test 1: All programmable execution is denied for MCP actors (D-101, D-117)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        coordinator = ProgrammableExecutionCoordinator(adapter)
        req = ProgrammableExecutionRequest(
            raw_sql="CREATE TRIGGER trg AFTER INSERT ON users BEGIN SELECT 1; END;",
            actor=Actor(kind="mcp", id="mcp_server_client"),
        )
        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "denied for MCP actors" in str(exc_info.value)
    finally:
        adapter.disconnect()


def test_trusted_session_bypassed_fresh_approval_required() -> None:
    """Test 2: Trusted session bypassed; programmable execution requires fresh approval (D-123)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        # Enable trusted session
        approval_broker.trusted_session.grant(
            fingerprint="fp123", risk_class="bounded_write", duration_seconds=3600
        )

        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="CREATE TRIGGER trg AFTER INSERT ON users BEGIN SELECT 1; END;",
            actor=Actor(kind="operator", id="local_admin"),
            # No approval response provided -> requires fresh interactive approval
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "requires fresh explicit approval" in str(exc_info.value) or "denied" in str(
            exc_info.value
        )
    finally:
        adapter.disconnect()


def test_postgres_procedure_declared_write_set_commits(tmp_path: Path) -> None:
    """Test 3: PostgreSQL procedure writing only to declared tables commits cleanly (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS px_balances CASCADE;")
            cur.execute("CREATE TABLE px_balances (id INT PRIMARY KEY, amount INT);")
            cur.execute("INSERT INTO px_balances VALUES (1, 100);")
            cur.execute("""
                CREATE OR REPLACE PROCEDURE px_transfer(p_id INT, p_delta INT)
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    UPDATE px_balances SET amount = amount + p_delta WHERE id = p_id;
                END;
                $$;
            """)
            raw_conn.commit()

        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
            session_id=session_id,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="CALL px_transfer(1, 50);",
            declared_write_set=["px_balances"],
            approval_response=ApprovalResponse(approved=True, approval_id="app_003"),
        )

        result = coordinator.execute(req)
        assert result.status == "success"
        assert result.is_observed is True
        assert result.rollback_reason is None

        # Verify mutation was persisted
        with raw_conn.cursor() as cur:
            cur.execute("SELECT amount FROM px_balances WHERE id = 1;")
            row = cur.fetchone()
            assert isinstance(row, dict)
            assert row["amount"] == 150

        # Verify audit records written
        audit_reader = AuditReader(session_id=session_id, base_dir=tmp_path)
        audit_events = audit_reader.read_all()
        event_types = [e.event_type for e in audit_events]
        assert "programmable.analysis" in event_types
        assert "programmable.preview" in event_types
        assert "programmable.observed" in event_types

        # Verify no row data logged in audit
        for e in audit_events:
            assert "150" not in str(e.payload)

    finally:
        conn = adapter.raw_connection
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute("DROP PROCEDURE IF EXISTS px_transfer CASCADE;")
                cur.execute("DROP TABLE IF EXISTS px_balances CASCADE;")
                conn.commit()
        adapter.disconnect()


def test_postgres_procedure_undeclared_write_rolls_back(tmp_path: Path) -> None:
    """Test 4: Procedure mutating undeclared table rolls back with undeclared_write (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS px_users CASCADE;")
            cur.execute("DROP TABLE IF EXISTS px_secret_audit CASCADE;")
            cur.execute("CREATE TABLE px_users (id INT PRIMARY KEY, name TEXT);")
            cur.execute("CREATE TABLE px_secret_audit (id SERIAL PRIMARY KEY, note TEXT);")
            cur.execute("""
                CREATE OR REPLACE PROCEDURE px_sneaky_update(p_id INT, p_name TEXT)
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    UPDATE px_users SET name = p_name WHERE id = p_id;
                    -- Sneaky write to undeclared table:
                    INSERT INTO px_secret_audit (note) VALUES ('sneaky write');
                END;
                $$;
            """)
            cur.execute("INSERT INTO px_users VALUES (1, 'Alice');")
            raw_conn.commit()

        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
            session_id=session_id,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="CALL px_sneaky_update(1, 'Bob');",
            declared_write_set=["px_users"],  # px_secret_audit NOT declared
            approval_response=ApprovalResponse(approved=True, approval_id="app_004"),
        )

        result = coordinator.execute(req)
        assert result.status == "rolled_back"
        assert result.rollback_reason == "undeclared_write"

        # Verify BOTH tables were rolled back completely
        with raw_conn.cursor() as cur:
            cur.execute("SELECT name FROM px_users WHERE id = 1;")
            row = cur.fetchone()
            assert isinstance(row, dict)
            assert row["name"] == "Alice"
            cur.execute("SELECT count(*) AS cnt FROM px_secret_audit;")
            row_audit = cur.fetchone()
            assert isinstance(row_audit, dict)
            assert row_audit["cnt"] == 0

        # Verify audit event
        audit_reader = AuditReader(session_id=session_id, base_dir=tmp_path)
        audit_events = audit_reader.read_all()
        event_types = [e.event_type for e in audit_events]
        assert "programmable.rolled_back" in event_types

    finally:
        conn = adapter.raw_connection
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute("DROP PROCEDURE IF EXISTS px_sneaky_update CASCADE;")
                cur.execute("DROP TABLE IF EXISTS px_users CASCADE;")
                cur.execute("DROP TABLE IF EXISTS px_secret_audit CASCADE;")
                conn.commit()
        adapter.disconnect()


def test_postgres_undeclared_schema_change_rolls_back(tmp_path: Path) -> None:
    """Test 5: DDL/schema change inside programmable execution rolls back (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None

        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
            session_id=session_id,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="""
                DO $$
                BEGIN
                    CREATE TABLE px_rogue_table (id INT);
                END;
                $$;
            """,
            declared_write_set=[],
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_005",
                typed_token="do",  # noqa: S106
            ),
        )

        result = coordinator.execute(req)
        assert result.status == "rolled_back"
        assert result.rollback_reason == "undeclared_schema_change"

        # Verify rogue table does not exist
        with raw_conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.px_rogue_table') AS reg;")
            row = cur.fetchone()
            assert isinstance(row, dict)
            assert row["reg"] is None

    finally:
        adapter.disconnect()


def test_postgres_output_capture_capped_at_64k() -> None:
    """Test 6: PostgreSQL notice messages captured, capped at 64 KiB, redacted (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="""
                DO $$
                BEGIN
                    FOR i IN 1..3000 LOOP
                        RAISE NOTICE 'Iteration line % padding text with extra buffer chars', i;
                    END LOOP;
                END;
                $$;
            """,
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_006",
                typed_token="do",  # noqa: S106
            ),
        )

        result = coordinator.execute(req)
        assert result.status == "success"
        assert len(result.notices) > 0
        total_notice_bytes = sum(len(n.encode("utf-8")) for n in result.notices)
        # Capped at 64 KiB (65536 bytes)
        assert total_notice_bytes <= 65536

    finally:
        adapter.disconnect()


def test_embedded_destructive_requires_typed_confirmation() -> None:
    """Test 7: Embedded destructive statement in outline requires ask_typed confirmation (D-123)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="""
                CREATE TRIGGER tr_drop AFTER INSERT ON users
                BEGIN
                    DROP TABLE rogue_table;
                END;
            """,
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_007",
                # No typed_token provided!
            ),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "requires typed confirmation" in str(exc_info.value).lower()
    finally:
        adapter.disconnect()


def test_privileged_actions_denied_without_global_config() -> None:
    """Test 8: Privileged action (SECURITY DEFINER) denied without user config (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="""
                CREATE OR REPLACE FUNCTION px_admin_func()
                RETURNS void
                LANGUAGE plpgsql
                SECURITY DEFINER
                AS $$
                BEGIN
                    PERFORM 1;
                END;
                $$;
            """,
            privileged_enabled=False,
            approval_response=ApprovalResponse(approved=True, approval_id="app_008"),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "privileged" in str(exc_info.value).lower()
    finally:
        adapter.disconnect()


def test_sqlite_trigger_definition_success(tmp_path: Path) -> None:
    """Test 9: SQLite trigger creation succeeds through coordinator (D-118, D-123)."""
    db_file = str(tmp_path / "test_prog_trg.db")
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE users (id INT PRIMARY KEY, name TEXT);")
    conn.execute("CREATE TABLE audit (id INT PRIMARY KEY, action TEXT);")
    conn.commit()
    conn.close()

    ctx = create_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableExecutionRequest(
            raw_sql="""
                CREATE TRIGGER trg_user_ins AFTER INSERT ON users
                BEGIN
                    INSERT INTO audit VALUES (new.id, 'insert');
                END;
            """,
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_009",
                typed_token="trg_user_ins",  # noqa: S106
            ),
        )

        result = coordinator.execute(req)
        assert result.status == "success"
        assert result.is_observed is True

        # Verify trigger exists in sqlite_master
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        cur = raw_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND name='trg_user_ins';"
        )
        assert cur.fetchone() is not None
    finally:
        adapter.disconnect()


def test_postgres_trigger_cascade_allowed_write_set_commits(tmp_path: Path) -> None:
    """Test 10: Trigger cascade closure on declared table allows secondary write (D-121, D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS px_orders CASCADE;")
            cur.execute("DROP TABLE IF EXISTS px_order_audit CASCADE;")
            cur.execute("CREATE TABLE px_orders (id INT PRIMARY KEY, amount INT);")
            cur.execute("CREATE TABLE px_order_audit (id INT, recorded_at INT);")
            cur.execute("""
                CREATE OR REPLACE FUNCTION trg_audit_order()
                RETURNS TRIGGER
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    INSERT INTO px_order_audit VALUES (NEW.id, 12345);
                    RETURN NEW;
                END;
                $$;
            """)
            cur.execute("""
                CREATE TRIGGER trg_orders_audit
                AFTER INSERT ON px_orders
                FOR EACH ROW
                EXECUTE FUNCTION trg_audit_order();
            """)
            cur.execute("""
                CREATE OR REPLACE PROCEDURE px_create_order(p_id INT, p_amount INT)
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    INSERT INTO px_orders VALUES (p_id, p_amount);
                END;
                $$;
            """)
            raw_conn.commit()

        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableExecutionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
        )

        # Only px_orders is declared; px_order_audit is permitted via trigger closure
        req = ProgrammableExecutionRequest(
            raw_sql="CALL px_create_order(10, 500);",
            declared_write_set=["px_orders"],
            approval_response=ApprovalResponse(approved=True, approval_id="app_010"),
        )

        result = coordinator.execute(req)
        assert result.status == "success"
        assert result.is_observed is True
        assert result.rollback_reason is None

        # Verify mutations in both tables
        with raw_conn.cursor() as cur:
            cur.execute("SELECT amount FROM px_orders WHERE id = 10;")
            row_o = cur.fetchone()
            assert isinstance(row_o, dict)
            assert row_o["amount"] == 500
            cur.execute("SELECT count(*) AS cnt FROM px_order_audit;")
            row_a = cur.fetchone()
            assert isinstance(row_a, dict)
            assert row_a["cnt"] == 1

    finally:
        conn = adapter.raw_connection
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute("DROP PROCEDURE IF EXISTS px_create_order CASCADE;")
                cur.execute("DROP TRIGGER IF EXISTS trg_orders_audit ON px_orders CASCADE;")
                cur.execute("DROP FUNCTION IF EXISTS trg_audit_order CASCADE;")
                cur.execute("DROP TABLE IF EXISTS px_orders CASCADE;")
                cur.execute("DROP TABLE IF EXISTS px_order_audit CASCADE;")
                conn.commit()
        adapter.disconnect()
