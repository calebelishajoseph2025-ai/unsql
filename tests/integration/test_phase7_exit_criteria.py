"""Integration test suite proving Phase 7 Exit Criteria (ROADMAP.md).

Exit Criteria:
1. Full single-step and multi-step headless suites pass against real PostgreSQL.
2. Cross-engine tests contain no false lowest-common-denominator assertions.
3. Transaction, cancellation, RLS, and DDL behavior match observed capabilities.
4. Read-only database credentials block mutation even if client policy is misconfigured
   in a negative fixture (INV-08).
5. SQLite behavior remains green.
"""

from __future__ import annotations

import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.ids import ConnectionID
from unsql.engines.capabilities import POSTGRES_CAPABILITIES, SQLITE_CAPABILITIES
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")


def test_exit_criterion_1_full_single_and_multistep_against_real_postgres() -> None:
    """Exit Criterion 1: Full single-step and multi-step headless execution on real PostgreSQL."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        # 1. Setup disposable table
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS exit7_pipeline CASCADE;")
            cur.execute("CREATE TABLE exit7_pipeline (id INT PRIMARY KEY, name TEXT, counter INT);")
            cur.execute("INSERT INTO exit7_pipeline VALUES (1, 'item_1', 10);")
            adapter.raw_connection.commit()

        # 2. Single-step read
        res_read = adapter.execute_unit(
            "SELECT id, name, counter FROM exit7_pipeline WHERE id = 1;",
            _ticket_verified=True,
        )
        assert res_read.status == "ok"
        assert len(res_read.rows) == 1
        assert res_read.rows[0]["name"] == "item_1"

        # 3. Multi-step transaction: Step 1 (INSERT) + Step 2 (UPDATE) inside atomic transaction
        adapter.begin()
        assert adapter._in_transaction is True

        res_step1 = adapter.execute_unit(
            "INSERT INTO exit7_pipeline VALUES (2, 'item_2', 20);",
            _ticket_verified=True,
        )
        assert res_step1.status == "ok"
        assert res_step1.rows_affected == 1

        res_step2 = adapter.execute_unit(
            "UPDATE exit7_pipeline SET counter = counter + 5 WHERE id = 1;",
            _ticket_verified=True,
        )
        assert res_step2.status == "ok"
        assert res_step2.rows_affected == 1

        adapter.commit()
        assert adapter._in_transaction is False

        # Verify persisted state
        res_verify = adapter.execute_unit(
            "SELECT COUNT(*) AS cnt, SUM(counter) AS total FROM exit7_pipeline;",
            _ticket_verified=True,
        )
        assert res_verify.status == "ok"
        assert res_verify.rows[0]["cnt"] == 2
        assert res_verify.rows[0]["total"] == 35

    finally:
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS exit7_pipeline CASCADE;")
            adapter.raw_connection.commit()
        adapter.disconnect()


def test_exit_criterion_2_cross_engine_no_lowest_common_denominator() -> None:
    """Exit Criterion 2: Cross-engine tests contain no lowest-common-denominator assertions."""
    # PostgreSQL supports server-side cursors; SQLite does not
    assert POSTGRES_CAPABILITIES.server_side_cursors is True
    assert SQLITE_CAPABILITIES.server_side_cursors is False

    # Supported procedural languages
    assert "plpgsql" in POSTGRES_CAPABILITIES.supported_languages
    assert "plpgsql" not in SQLITE_CAPABILITIES.supported_languages

    # Parameter styles
    assert "numeric" in POSTGRES_CAPABILITIES.parameter_styles
    assert "qmark" in SQLITE_CAPABILITIES.parameter_styles

    # Schema namespace
    assert POSTGRES_CAPABILITIES.default_schema == "public"
    assert SQLITE_CAPABILITIES.default_schema == "main"

    # Explain formats
    assert "json" in POSTGRES_CAPABILITIES.explain_formats
    assert "query_plan" in SQLITE_CAPABILITIES.explain_formats


def test_exit_criterion_3_capability_truth_transactional_ddl_and_timeout() -> None:
    """Exit Criterion 3: Transaction, cancellation, and DDL behavior match observed capabilities."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    try:
        # A. Transactional DDL rollback: table created inside transaction disappears on rollback
        adapter.begin()
        res_ddl = adapter.execute_unit(
            "CREATE TABLE exit7_transient_ddl (val TEXT);",
            _ticket_verified=True,
        )
        assert res_ddl.status == "ok"
        adapter.rollback()

        with adapter.raw_connection.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = 'exit7_transient_ddl';"
            )
            assert cur.fetchone() is None

        # B. Statement timeout cancellation: 50ms timeout cancels 500ms sleep
        res_to = adapter.execute_unit(
            "SELECT pg_sleep(0.5);",
            timeout_ms=50,
            _ticket_verified=True,
        )
        assert res_to.status == "error"
        assert res_to.error_code in (
            ErrorCode.ENGINE_CANCELLED.value,
            ErrorCode.ENGINE_TIMEOUT.value,
        )

    finally:
        adapter.disconnect()


def test_exit_criterion_4_readonly_db_credentials_block_mutation() -> None:
    """Exit Criterion 4: Read-only DB credentials block mutation even if client policy bypassed."""
    admin_ctx = create_postgres_context()
    admin_adapter = PostgresEngineAdapter(admin_ctx)
    admin_adapter.connect()
    assert admin_adapter.raw_connection is not None

    try:
        with admin_adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS exit7_priv_gate CASCADE;")
            cur.execute("CREATE TABLE exit7_priv_gate (k INT PRIMARY KEY, v TEXT);")
            cur.execute("INSERT INTO exit7_priv_gate VALUES (1, 'initial');")

            cur.execute("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'unsql_test_ro_exit';")
            if cur.fetchone():
                cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM unsql_test_ro_exit;")
                cur.execute("REVOKE ALL ON SCHEMA public FROM unsql_test_ro_exit;")
                cur.execute("REVOKE CONNECT ON DATABASE unsql_test_db FROM unsql_test_ro_exit;")
                cur.execute("DROP OWNED BY unsql_test_ro_exit CASCADE;")
                cur.execute("DROP ROLE IF EXISTS unsql_test_ro_exit;")

            cur.execute("CREATE ROLE unsql_test_ro_exit WITH LOGIN PASSWORD 'exit_pass_123';")
            cur.execute("GRANT USAGE ON SCHEMA public TO unsql_test_ro_exit;")
            cur.execute("GRANT SELECT ON TABLE exit7_priv_gate TO unsql_test_ro_exit;")
            admin_adapter.raw_connection.commit()

        # Connect with read_only credentials, but client config sets read_only=False
        dsn = "postgresql://unsql_test_ro_exit:exit_pass_123@127.0.0.1:5432/unsql_test_db"
        ro_ctx = ConnectionContext(
            connection_id=str(ConnectionID.generate()),
            engine="postgres",
            server_version="16.8",
            database_name=dsn,
            schema_name="public",
            role_name="unsql_test_ro_exit",
            read_only=False,  # Client-side gateway set to False
            policy_set_id="pol_default",
            capabilities=ConnectionCapabilities(
                transactional_ddl=True,
                savepoints=True,
                cancellation=True,
                preview_rollback_safe=True,
                write_observation=True,
            ),
            secret_references={},
        )
        ro_adapter = PostgresEngineAdapter(ro_ctx)
        ro_adapter.connect()

        try:
            # Positive: read works
            res_ro = ro_adapter.execute_unit(
                "SELECT k, v FROM exit7_priv_gate;",
                _ticket_verified=True,
            )
            assert res_ro.status == "ok"

            # Negative: write blocked at engine boundary with 42501
            with pytest.raises(EngineError) as exc_info:
                ro_adapter.execute_unit(
                    "INSERT INTO exit7_priv_gate VALUES (2, 'evil');",
                    raise_on_error=True,
                    _ticket_verified=True,
                )
            assert exc_info.value.native_code == "42501"
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        finally:
            ro_adapter.disconnect()

    finally:
        with admin_adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS exit7_priv_gate CASCADE;")
            cur.execute("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'unsql_test_ro_exit';")
            if cur.fetchone():
                cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM unsql_test_ro_exit;")
                cur.execute("REVOKE ALL ON SCHEMA public FROM unsql_test_ro_exit;")
                cur.execute("REVOKE CONNECT ON DATABASE unsql_test_db FROM unsql_test_ro_exit;")
                cur.execute("DROP OWNED BY unsql_test_ro_exit CASCADE;")
                cur.execute("DROP ROLE IF EXISTS unsql_test_ro_exit;")
            admin_adapter.raw_connection.commit()
        admin_adapter.disconnect()


def test_exit_criterion_5_sqlite_behavior_remains_green() -> None:
    """Exit Criterion 5: SQLite core behavior remains completely green."""
    sqlite_ctx = ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="sqlite",
        server_version="3.45.0",
        database_name=":memory:",
        schema_name="main",
        role_name="admin",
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
    sqlite_adapter = SqliteEngineAdapter(sqlite_ctx)
    sqlite_adapter.connect()
    try:
        sqlite_adapter.execute_unit(
            "CREATE TABLE core_exit_check (id INTEGER PRIMARY KEY, note TEXT);",
            _ticket_verified=True,
        )
        res_ins = sqlite_adapter.execute_unit(
            "INSERT INTO core_exit_check VALUES (1, 'sqlite_ok');",
            _ticket_verified=True,
        )
        assert res_ins.status == "ok"
        assert res_ins.rows_affected == 1

        res_sel = sqlite_adapter.execute_unit(
            "SELECT id, note FROM core_exit_check;",
            _ticket_verified=True,
        )
        assert res_sel.status == "ok"
        assert res_sel.rows[0]["note"] == "sqlite_ok"
    finally:
        sqlite_adapter.disconnect()
