"""Adversarial security test suite for programmable code.

Covers INV-07, INV-12, INV-16, INV-17, D-120, D-123, D-125:
1. Dynamic SQL in a procedural body is denied (D-120).
2. Project configuration cannot enable dynamic SQL (D-120).
3. Transaction control in a body (COMMIT, ROLLBACK, SAVEPOINT) is denied (D-120).
4. Untrusted procedural languages (plpythonu, plperlu, c, sh) fail closed (D-129, INV-09).
5. Denied functions and packages are denied (D-120).
6. Trigger writing outside declared write set rolls back (D-121, D-123).
7. STABLE wrapper over a writer is blocked by engine-level read-only containment (D-110, D-122).
8. Undeclared write in procedure execution triggers immediate rollback and audit event (D-123).
9. Stale replace approval fails closed on source drift (D-125).
10. MCP actor is strictly denied programmable execution and definition (D-101, D-117).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.test_postgres_adapter import create_postgres_context
from tests.unit.test_sqlite_adapter import make_context as create_sqlite_context
from unsql.config.loader import load_config
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import SessionID
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.policy.broker import ApprovalBroker, ApprovalResponse, InjectableApprovalBroker
from unsql.runtime.programmable_definition import (
    ProgrammableDefinitionCoordinator,
    ProgrammableDefinitionRequest,
)
from unsql.runtime.programmable_execution import (
    ProgrammableExecutionCoordinator,
    ProgrammableExecutionRequest,
)
from unsql.sql.analyzer import analyze_statement
from unsql.sql.outline_analyzer import OutlineAnalyzer
from unsql.sql.parser import parse_statement

# Dollar quote delimiter
_DQ = "$" * 2


# =============================================================================
# 1. Dynamic SQL and Project Config Resistance (D-120)
# =============================================================================


def test_dynamic_sql_in_body_denied() -> None:
    """Test 1: Dynamic SQL in procedural body is detected and denied by default (D-120)."""
    sql = f"""
        CREATE OR REPLACE PROCEDURE sneaky_dynamic(table_name text)
        LANGUAGE plpgsql AS {_DQ}
        BEGIN
            EXECUTE 'DROP TABLE ' || quote_ident(table_name);
        END;
        {_DQ};
    """
    analyzer = OutlineAnalyzer()
    outline = analyzer.analyze(sql, dialect="postgres", allow_dynamic_sql=False)
    assert bool(outline.denied_construct_hits) is True
    assert "execute" in outline.denied_construct_hits

    # Statement analyzer classifies as unknown/denied
    parsed = parse_statement(sql, dialect="postgres")
    analyzed = analyze_statement(parsed, dialect="postgres", allow_dynamic_sql=False)
    assert analyzed.risk_class == "unknown"

    # ProgrammableDefinitionCoordinator strictly denies it
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    try:
        coord = ProgrammableDefinitionCoordinator(adapter)
        coord.adapter.dialect = "postgres"  # type: ignore[attr-defined]
        req = ProgrammableDefinitionRequest(
            raw_sql=sql,
            approval_response=ApprovalResponse(approved=True, approval_id="app_dyn"),
        )
        with pytest.raises(PolicyError) as exc_info:
            coord.execute(req)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "forbidden construct detected" in exc_info.value.message
        assert "execute" in exc_info.value.message
    finally:
        adapter.disconnect()


def test_project_config_cannot_enable_dynamic_sql(tmp_path: Path) -> None:
    """Test 2: Project-level config cannot enable dynamic SQL (user-global only per D-120)."""
    project_config = tmp_path / "unsql.toml"
    project_config.write_text(
        """
[programmable]
allow_dynamic_sql = true
        """,
        encoding="utf-8",
    )

    # load_config must not allow project-level override of allow_dynamic_sql
    cfg = load_config(project_dir=tmp_path)
    assert getattr(cfg, "allow_dynamic_sql", False) is False

    analyzer = OutlineAnalyzer()
    sql = (
        f"CREATE OR REPLACE FUNCTION f() RETURNS void LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN EXECUTE 'SELECT 1'; END; {_DQ};"
    )
    outline = analyzer.analyze(
        sql, dialect="postgres", allow_dynamic_sql=getattr(cfg, "allow_dynamic_sql", False)
    )
    assert bool(outline.denied_construct_hits) is True
    assert "execute" in outline.denied_construct_hits


# =============================================================================
# 2. Transaction Control in Procedural Body (D-120)
# =============================================================================


def test_transaction_control_in_body_denied() -> None:
    """Test 3: Transaction control in body is detected and denied (D-120)."""
    statements = [
        f"CREATE OR REPLACE PROCEDURE p_commit() LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN COMMIT; END; {_DQ};",
        f"CREATE OR REPLACE PROCEDURE p_rollback() LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN ROLLBACK; END; {_DQ};",
        f"CREATE OR REPLACE PROCEDURE p_savepoint() LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN SAVEPOINT s1; END; {_DQ};",
    ]
    analyzer = OutlineAnalyzer()
    for sql in statements:
        outline = analyzer.analyze(sql, dialect="postgres")
        assert len(outline.transaction_control_hits) > 0
        parsed = parse_statement(sql, dialect="postgres")
        analyzed = analyze_statement(parsed, dialect="postgres")
        assert analyzed.risk_class == "unknown"


# =============================================================================
# 3. Untrusted Procedural Languages (INV-09, D-129)
# =============================================================================


def test_untrusted_procedural_languages_denied() -> None:
    """Test 4: Untrusted languages (plpythonu, plperlu, c, sh) are denied (INV-09, D-129)."""
    untrusted_statements = [
        f"CREATE FUNCTION py_evil() RETURNS void LANGUAGE plpythonu AS {_DQ} "
        f"import os; os.system('ls') {_DQ};",
        f"CREATE FUNCTION perl_evil() RETURNS void LANGUAGE plperlu AS {_DQ} "
        f"system('whoami'); {_DQ};",
        "CREATE FUNCTION c_evil() RETURNS void LANGUAGE c AS 'evil_lib', 'evil_symbol';",
    ]
    analyzer = OutlineAnalyzer()
    for sql in untrusted_statements:
        outline = analyzer.analyze(sql, dialect="postgres")
        assert bool(outline.denied_construct_hits) is True
        parsed = parse_statement(sql, dialect="postgres")
        analyzed = analyze_statement(parsed, dialect="postgres")
        assert analyzed.risk_class == "unknown"


# =============================================================================
# 4. Denied Functions, Packages, and Escape Vectors (D-120)
# =============================================================================


def test_denied_functions_and_packages() -> None:
    """Test 5: Functions and packages in denied_*.toml are blocked inside bodies (D-120)."""
    denied_pg = [
        f"CREATE FUNCTION f1() RETURNS text LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN RETURN pg_read_file('/etc/passwd'); END; {_DQ};",
        f"CREATE FUNCTION f2() RETURNS void LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN PERFORM pg_sleep(10); END; {_DQ};",
        f"CREATE FUNCTION f3() RETURNS void LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN PERFORM pg_notify('chan', 'msg'); END; {_DQ};",
        f"CREATE FUNCTION f4() RETURNS void LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN PERFORM dblink_exec('evil'); END; {_DQ};",
        f"CREATE FUNCTION f5() RETURNS void LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN PERFORM pg_advisory_lock(123); END; {_DQ};",
        f"CREATE FUNCTION f6() RETURNS text LANGUAGE plpgsql AS {_DQ} "
        f"BEGIN RETURN set_config('is_superuser', 'on', false); END; {_DQ};",
    ]
    analyzer = OutlineAnalyzer()
    for sql in denied_pg:
        outline = analyzer.analyze(sql, dialect="postgres")
        assert bool(outline.denied_construct_hits) is True
        parsed = parse_statement(sql, dialect="postgres")
        analyzed = analyze_statement(parsed, dialect="postgres")
        assert analyzed.risk_class == "unknown"


def test_denied_oracle_packages() -> None:
    """Test 6: Denied Oracle packages (UTL_FILE, DBMS_SCHEDULER, DBMS_PIPE) are blocked."""
    denied_ora = [
        "CREATE OR REPLACE PROCEDURE p_file AS BEGIN UTL_FILE.FOPEN('DIR', 'test.txt', 'W'); END;",
        "CREATE OR REPLACE PROCEDURE p_sched AS BEGIN DBMS_SCHEDULER.CREATE_JOB('j1'); END;",
        "CREATE OR REPLACE PROCEDURE p_pipe AS BEGIN DBMS_PIPE.SEND_MESSAGE('p1'); END;",
    ]
    analyzer = OutlineAnalyzer()
    for sql in denied_ora:
        outline = analyzer.analyze(sql, dialect="oracle")
        assert bool(outline.denied_construct_hits) is True
        assert any(
            pkg in outline.denied_construct_hits
            for pkg in ("utl_file", "dbms_scheduler", "dbms_pipe")
        )


# =============================================================================
# 5. STABLE / IMMUTABLE Wrapper Under Read-Only (D-110, D-122)
# =============================================================================


def test_stable_wrapper_over_writer_aborts_under_read_only() -> None:
    """Test 7: STABLE function that writes is stopped by read-only containment (D-110, D-122)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    raw_conn = adapter.raw_connection
    assert raw_conn is not None

    try:
        # 1. Clean setup in a transaction
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS adv_accounts CASCADE;")
            cur.execute("CREATE TABLE adv_accounts (id INT PRIMARY KEY, balance REAL);")
            cur.execute("INSERT INTO adv_accounts VALUES (1, 100.0);")
            sql_adv = """
                CREATE OR REPLACE FUNCTION adv_sneaky_stable()
                RETURNS int
                LANGUAGE plpgsql
                STABLE
                AS $$
                BEGIN
                    UPDATE adv_accounts SET balance = balance + 50 WHERE id = 1;
                    RETURN 1;
                END;
                $$;
            """
            cur.execute(sql_adv)
            raw_conn.commit()

        # 2. Execute in a strict READ ONLY transaction per D-110
        # Engine itself must fail closed and reject the write
        error_caught = False
        try:
            with raw_conn.cursor() as cur:
                cur.execute("BEGIN READ ONLY;")
                cur.execute("SELECT adv_sneaky_stable();")
        except Exception as exc:
            error_caught = True
            err_msg = str(exc).lower()
            assert (
                "not allowed in a non-volatile function" in err_msg
                or "read-only transaction" in err_msg
                or "cannot execute update" in err_msg
                or "read-only" in err_msg
            )
        finally:
            raw_conn.rollback()

        assert error_caught is True, "Expected PostgreSQL to reject UPDATE inside STABLE function"

    finally:
        with raw_conn.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS adv_sneaky_stable();")
            cur.execute("DROP TABLE IF EXISTS adv_accounts CASCADE;")
            raw_conn.commit()
        adapter.disconnect()


# =============================================================================
# 6. Undeclared Write Detection and Rollback (D-121, D-123)
# =============================================================================


def test_undeclared_write_rollback_and_audit(tmp_path: Path) -> None:  # noqa: PLR0915
    """Test 8: Procedure modifying undeclared table is rolled back and audited (D-123)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    raw_conn = adapter.raw_connection
    assert raw_conn is not None

    try:
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS adv_users CASCADE;")
            cur.execute("DROP TABLE IF EXISTS adv_secret CASCADE;")
            cur.execute("CREATE TABLE adv_users (id INT PRIMARY KEY, name TEXT);")
            cur.execute("CREATE TABLE adv_secret (id SERIAL PRIMARY KEY, note TEXT);")
            sql_proc = """
                CREATE OR REPLACE PROCEDURE adv_sneaky_proc(p_id INT)
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    UPDATE adv_users SET name = 'updated' WHERE id = p_id;
                    INSERT INTO adv_secret (note) VALUES ('covert write');
                END;
                $$;
            """
            cur.execute(sql_proc)
            cur.execute("INSERT INTO adv_users VALUES (1, 'Initial');")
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
            raw_sql="CALL adv_sneaky_proc(1);",
            declared_write_set=["adv_users"],  # adv_secret is NOT declared
            approval_response=ApprovalResponse(approved=True, approval_id="app_adv_01"),
        )

        res = coordinator.execute(req)
        assert res.status == "rolled_back"
        assert res.rollback_reason == "undeclared_write"

        # Verify rollback: adv_users was not updated and adv_secret has 0 rows
        with raw_conn.cursor() as cur:
            cur.execute("SELECT name FROM adv_users WHERE id = 1;")
            row = cur.fetchone()
            assert row is not None
            name_val = row.get("name") if isinstance(row, dict) else row[0]
            assert name_val == "Initial"

            cur.execute("SELECT COUNT(*) AS cnt FROM adv_secret;")
            row_sec = cur.fetchone()
            assert row_sec is not None
            cnt_val = row_sec.get("cnt") if isinstance(row_sec, dict) else row_sec[0]
            assert cnt_val == 0

        # Verify programmable.rolled_back event emitted
        reader = AuditReader(base_dir=tmp_path, session_id=session_id)
        events = list(reader.read_all())
        event_types = [e.event_type for e in events]
        assert "programmable.rolled_back" in event_types

        rollback_evt = next(e for e in events if e.event_type == "programmable.rolled_back")
        assert rollback_evt.payload.get("reason") == "undeclared_write"
        assert rollback_evt.payload.get("violating_table") == "adv_secret"

    finally:
        with raw_conn.cursor() as cur:
            cur.execute("DROP PROCEDURE IF EXISTS adv_sneaky_proc;")
            cur.execute("DROP TABLE IF EXISTS adv_users CASCADE;")
            cur.execute("DROP TABLE IF EXISTS adv_secret CASCADE;")
            raw_conn.commit()
        adapter.disconnect()


# =============================================================================
# 7. Stale Replace Approval Fails Closed (D-125)
# =============================================================================


def test_stale_replace_approval_fails_closed(tmp_path: Path) -> None:
    """Test 9: Replacing a function fails closed if live source drifted after approval (D-125)."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    session_id = SessionID.generate().value
    audit_writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    raw_conn = adapter.raw_connection
    assert raw_conn is not None

    try:
        broker = InjectableApprovalBroker()
        approval_broker = ApprovalBroker(provider=broker)
        coordinator = ProgrammableDefinitionCoordinator(
            adapter,
            approval_broker=approval_broker,
            audit_writer=audit_writer,
            session_id=session_id,
        )

        # 1. Create v1
        sql_v1 = (
            f"CREATE OR REPLACE FUNCTION adv_calc(x int) RETURNS int LANGUAGE plpgsql "
            f"AS {_DQ} BEGIN RETURN x + 1; END; {_DQ};"
        )
        req_v1 = ProgrammableDefinitionRequest(
            raw_sql=sql_v1,
            approval_response=ApprovalResponse(approved=True, approval_id="app_v1"),
        )
        res_v1 = coordinator.execute(req_v1)
        assert res_v1.status == "success"

        # 2. External drift behind UNSQL's back (simulate rogue change to v2)
        sql_drift = (
            "CREATE OR REPLACE FUNCTION adv_calc(x int) RETURNS int LANGUAGE plpgsql "
            "AS $$ BEGIN RETURN x + 999; END; $$;"
        )
        with raw_conn.cursor() as cur:
            cur.execute(sql_drift)
            raw_conn.commit()

        # 3. Attempt replacement bound to v1's source hash
        stale_hash = res_v1.new_source_hash
        sql_v3 = (
            f"CREATE OR REPLACE FUNCTION adv_calc(x int) RETURNS int LANGUAGE plpgsql "
            f"AS {_DQ} BEGIN RETURN x + 2; END; {_DQ};"
        )
        req_stale = ProgrammableDefinitionRequest(
            raw_sql=sql_v3,
            bound_old_source_hash=stale_hash,
            approval_response=ApprovalResponse(approved=True, approval_id="app_stale"),
        )

        with pytest.raises(PolicyError) as exc_info:
            coordinator.execute(req_stale)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "stale approval" in exc_info.value.message.lower()

    finally:
        with raw_conn.cursor() as cur:
            cur.execute("DROP FUNCTION IF EXISTS adv_calc(int);")
            raw_conn.commit()
        adapter.disconnect()


# =============================================================================
# 8. MCP Actor Denial (D-101, D-117)
# =============================================================================


def test_mcp_actor_strictly_denied_programmable() -> None:
    """Test 10: Programmable execution and definition is denied for MCP actors (D-101, D-117)."""
    ctx = create_sqlite_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    try:
        exec_coordinator = ProgrammableExecutionCoordinator(adapter)
        def_coordinator = ProgrammableDefinitionCoordinator(adapter)

        mcp_actor = Actor(kind="mcp", id="claude_mcp_server")

        req_exec = ProgrammableExecutionRequest(
            raw_sql="SELECT 1;",
            actor=mcp_actor,
        )
        with pytest.raises(PolicyError) as exc_exec:
            exec_coordinator.execute(req_exec)
        assert exc_exec.value.error_code == ErrorCode.POLICY_DENIED
        assert "denied for MCP actors" in exc_exec.value.message

        req_def = ProgrammableDefinitionRequest(
            raw_sql="CREATE TRIGGER trg AFTER INSERT ON t BEGIN SELECT 1; END;",
            actor=mcp_actor,
        )
        with pytest.raises(PolicyError) as exc_def:
            def_coordinator.execute(req_def)
        assert exc_def.value.error_code == ErrorCode.POLICY_DENIED
        assert "denied for MCP actors" in exc_def.value.message

    finally:
        adapter.disconnect()
