"""Integration tests for programmable definition path (Packet 17.8, D-125).

Verifies:
1. CREATE and CREATE OR REPLACE capturing old source and generating unified diff.
2. Approval binding to (old_source_hash, new_source_hash) with stale approval rejection.
3. Pre-execution transactional compile check catching procedural syntax errors.
4. Post-execution re-introspection verification matching new source hash.
5. DROP requiring typed confirmation of object name (destructive structural).
6. Exclusion from TrustedSession.
7. SQLite trigger creation and re-introspection.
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
from unsql.runtime.programmable_definition import (
    ProgrammableDefinitionCoordinator,
    ProgrammableDefinitionRequest,
)


def test_trusted_session_excluded_for_definitions() -> None:
    """Test 1: TrustedSession is bypassed; definition requires fresh explicit approval (D-125)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        approval_broker.trusted_session.grant(
            fingerprint="fp_def", risk_class="structural", duration_seconds=3600
        )

        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableDefinitionRequest(
            raw_sql="CREATE VIEW v_users AS SELECT 1 AS id;",
            actor=Actor(kind="operator", id="local_admin"),
            # No approval response provided -> requires fresh interactive approval
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "requires fresh explicit approval" in str(exc_info.value).lower()
    finally:
        adapter.disconnect()


def test_compile_check_catches_plpgsql_syntax_error() -> None:
    """Test 2: Pre-execution transactional compile check rejects syntax error (D-125)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableDefinitionRequest(
            raw_sql="""
                CREATE OR REPLACE FUNCTION pd_broken_func()
                RETURNS int
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    THIS IS NOT VALID PLPGSQL SYNTAX !!!
                END;
                $$;
            """,
            approval_response=ApprovalResponse(approved=True, approval_id="app_def_syntax"),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        err = str(exc_info.value).lower()
        assert "compile check failed" in err or "syntax" in err
    finally:
        adapter.disconnect()


def test_create_and_replace_function_with_diff_and_reintrospection(tmp_path: Path) -> None:
    """Test 3: Replacement captures old source, diffs, and verifies re-introspection (D-125)."""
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
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
            session_id=session_id,
        )

        # 1. Initial creation
        sql_v1 = """
            CREATE OR REPLACE FUNCTION pd_calc(x int)
            RETURNS int
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RETURN x + 10;
            END;
            $$;
        """
        req_v1 = ProgrammableDefinitionRequest(
            raw_sql=sql_v1,
            approval_response=ApprovalResponse(approved=True, approval_id="app_def_v1"),
        )

        res_v1 = coordinator.execute(req_v1)
        assert res_v1.status == "success"
        assert res_v1.is_replacement is False
        assert res_v1.compile_check_passed is True
        assert res_v1.reintrospection_verified is True

        # 2. Preparation of replacement: inspect diff
        sql_v2 = """
            CREATE OR REPLACE FUNCTION pd_calc(x int)
            RETURNS int
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RETURN x + 20;
            END;
            $$;
        """
        diff_info = coordinator.prepare_definition(sql_v2)
        assert diff_info.is_replacement is True
        assert diff_info.old_source is not None
        assert "x + 10" in diff_info.old_source
        assert "RETURN x + 20;" in diff_info.unified_diff
        assert "RETURN x + 10;" in diff_info.unified_diff

        # 3. Execution with bound hashes
        req_v2 = ProgrammableDefinitionRequest(
            raw_sql=sql_v2,
            bound_old_source_hash=diff_info.old_source_hash,
            bound_new_source_hash=diff_info.new_source_hash,
            approval_response=ApprovalResponse(approved=True, approval_id="app_def_v2"),
        )

        res_v2 = coordinator.execute(req_v2)
        assert res_v2.status == "success"
        assert res_v2.is_replacement is True
        assert res_v2.reintrospection_verified is True

        # Verify audit records written
        audit_reader = AuditReader(session_id=session_id, base_dir=tmp_path)
        events = audit_reader.read_all()
        types = [e.event_type for e in events]
        assert "programmable.definition" in types

    finally:
        if raw_conn is not None:
            with raw_conn.cursor() as cur:
                cur.execute("DROP FUNCTION IF EXISTS pd_calc(int) CASCADE;")
                raw_conn.commit()
        adapter.disconnect()


def test_stale_approval_rejection_when_old_source_changed() -> None:
    """Test 4: Stale approval rejected when stored source changes before execution (D-125)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None
        with raw_conn.cursor() as cur:
            cur.execute("""
                CREATE OR REPLACE FUNCTION pd_stale_test()
                RETURNS text
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RETURN 'original';
                END;
                $$;
            """)
            raw_conn.commit()

        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        sql_replacement = """
            CREATE OR REPLACE FUNCTION pd_stale_test()
            RETURNS text
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RETURN 'intended replacement';
            END;
            $$;
        """

        diff_info = coordinator.prepare_definition(sql_replacement)
        approved_old_hash = diff_info.old_source_hash

        # Intervening change on database to mutate stored source!
        with raw_conn.cursor() as cur:
            cur.execute("""
                CREATE OR REPLACE FUNCTION pd_stale_test()
                RETURNS text
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RETURN 'intervening sneak change';
                END;
                $$;
            """)
            raw_conn.commit()

        # Execute with now-stale approval bound to original old_source_hash
        req = ProgrammableDefinitionRequest(
            raw_sql=sql_replacement,
            bound_old_source_hash=approved_old_hash,
            bound_new_source_hash=diff_info.new_source_hash,
            approval_response=ApprovalResponse(approved=True, approval_id="app_stale"),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        stale_err = str(exc_info.value).lower()
        assert "stale approval" in stale_err or "source changed" in stale_err

    finally:
        if raw_conn is not None:
            with raw_conn.cursor() as cur:
                cur.execute("DROP FUNCTION IF EXISTS pd_stale_test() CASCADE;")
                raw_conn.commit()
        adapter.disconnect()


def test_drop_code_object_requires_typed_name() -> None:
    """Test 5: DROP of programmable object requires typed object name (D-125, D-78)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        req = ProgrammableDefinitionRequest(
            raw_sql="DROP TRIGGER tr_old_audit;",
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_drop",
                # Missing typed_token matching 'tr_old_audit'
            ),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req)
        assert "requires typed confirmation" in str(exc_info.value).lower()

    finally:
        adapter.disconnect()


def test_sqlite_trigger_definition_and_reintrospection(tmp_path: Path) -> None:
    """Test 6: SQLite trigger definition re-introspected and source hash verified (D-125)."""
    db_file = str(tmp_path / "test_prog_def.db")
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE products (id INT PRIMARY KEY, price INT);")
    conn.execute("CREATE TABLE price_audit (id INT, old_price INT);")
    conn.commit()
    conn.close()

    ctx = create_sqlite_context(db_file)
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
        )

        sql_trg = """
            CREATE TRIGGER trg_audit_price AFTER UPDATE OF price ON products
            BEGIN
                INSERT INTO price_audit VALUES (old.id, old.price);
            END;
        """

        req = ProgrammableDefinitionRequest(
            raw_sql=sql_trg,
            approval_response=ApprovalResponse(
                approved=True,
                approval_id="app_sqlite_trg",
                typed_token="trg_audit_price",  # noqa: S106
            ),
        )

        res = coordinator.execute(req)
        assert res.status == "success"
        assert res.reintrospection_verified is True
        assert res.object_name == "trg_audit_price"

    finally:
        adapter.disconnect()
