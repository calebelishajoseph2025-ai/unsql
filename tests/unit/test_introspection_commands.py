"""Tests for engine-native command equivalents and introspection (D-89, D-127, D-128)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from unsql.cli import _safe_export_bridge
from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    RoutineMetadata,
    SchemaSnapshot,
    SequenceMetadata,
    TableColumn,
    TableConstraint,
    TableMetadata,
    TriggerMetadata,
    TypeMetadata,
    ViewMetadata,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.commands import (
    CommandHandler,
    PagingManager,
    format_table,
)
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService


def make_context(db_path: str) -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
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


@pytest.fixture
def sqlite_adapter(tmp_path: Any) -> Generator[SqliteEngineAdapter, None, None]:
    db_path = tmp_path / "test_cmds.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE accounts ("
        "  id INTEGER PRIMARY KEY,"
        "  username TEXT NOT NULL,"
        "  balance NUMERIC DEFAULT 0"
        ");"
    )
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, account_id INTEGER, amount NUMERIC);"
    )
    conn.execute("CREATE VIEW active_accounts AS SELECT * FROM accounts WHERE balance > 0;")
    conn.execute(
        "CREATE TRIGGER trg_audit AFTER INSERT ON accounts "
        "BEGIN "
        "  INSERT INTO orders(account_id, amount) VALUES (NEW.id, NEW.balance); "
        "END;"
    )
    conn.commit()
    conn.close()

    adapter = SqliteEngineAdapter(make_context(str(db_path)))
    adapter.connect()
    try:
        yield adapter
    finally:
        adapter.disconnect()


@pytest.fixture
def dummy_snapshot() -> SchemaSnapshot:
    return SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-06T12:00:00Z",
        schema_fingerprint="f" * 64,
        tables=[
            TableMetadata(
                name="users",
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                    TableColumn(name="email", data_type="TEXT", nullable=True, sensitive=True),
                ],
                constraints=[TableConstraint(name="pk_users", type="primary_key", columns=["id"])],
                indexes=[],
                object_fingerprint="0" * 64,
                row_level_security=False,
            ),
            TableMetadata(
                name="logs",
                columns=[
                    TableColumn(
                        name="log_id", data_type="INTEGER", nullable=False, sensitive=False
                    ),
                    TableColumn(name="msg", data_type="TEXT", nullable=False, sensitive=False),
                ],
                constraints=[
                    TableConstraint(name="pk_logs", type="primary_key", columns=["log_id"])
                ],
                indexes=[],
                object_fingerprint="1" * 64,
                row_level_security=True,
            ),
        ],
        views=[
            ViewMetadata(
                name="v_users",
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False)
                ],
                object_fingerprint="2" * 64,
            )
        ],
        triggers=[
            TriggerMetadata(
                name="trg_users_audit",
                table_name="users",
                timing="after",
                events=["insert", "update"],
                source_hash="a" * 64,
                object_fingerprint="3" * 64,
            )
        ],
        routines=[
            RoutineMetadata(
                name="calculate_tax",
                kind="function",
                language="plpgsql",
                security_definer=False,
                volatility="immutable",
                compile_status="valid",
                source_hash="b" * 64,
                object_fingerprint="4" * 64,
            )
        ],
        sequences=[
            SequenceMetadata(
                name="user_id_seq",
                schema_name="public",
                data_type="bigint",
                start_value=1,
                increment_by=1,
                min_value=1,
                max_value=9223372036854775807,
                object_fingerprint="5" * 64,
            )
        ],
        types=[
            TypeMetadata(
                name="status_enum",
                schema_name="public",
                kind="enum",
                values=["active", "inactive", "pending"],
                object_fingerprint="6" * 64,
            )
        ],
    )


class TestForbiddenScriptCommands:
    """Verifies strict rejection of shell / script-running commands (D-128)."""

    @pytest.mark.parametrize(
        "cmd",
        [
            r"\!",
            r"\! ls -la",
            r"\i script.sql",
            "host dir",
            "HOST echo test",
            "@script.sql",
            "@@nested.sql",
            ".shell whoami",
            "/run dangerous.sh",
            "/exec calc.exe",
            "/shell rm -rf /",
            "/sh script.sh",
            "/bash test",
            "/spawn notepad",
        ],
    )
    def test_prohibited_commands_fail_closed(
        self, cmd: str, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        handler = CommandHandler()
        with pytest.raises(PolicyError) as exc_info:
            handler.handle(cmd, sqlite_adapter)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "prohibited" in str(exc_info.value).lower()
        assert "never exist in unsql" in str(exc_info.value).lower()

    def test_unknown_slash_command_never_forwarded_to_model(
        self, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        handler = CommandHandler()
        with pytest.raises(PolicyError) as exc_info:
            handler.handle("/nonexistent_command foo bar", sqlite_adapter)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "Unknown command" in str(exc_info.value)
        assert "never forwarded to ai models" in str(exc_info.value).lower()


class TestTableFormatting:
    def test_format_table_empty(self) -> None:
        assert format_table([], []) == "(empty)"

    def test_format_table_aligned(self) -> None:
        res = format_table(["A", "BB"], [["1", "222"], ["333", "4"]])
        assert "A" in res
        assert "BB" in res
        assert "-+-" in res


class TestDeterministicIntrospectionCommands:
    """Tests /tables, /describe, /triggers, /routines, /sequences, /source, /explain, /errors."""

    def test_help_command(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/help", sqlite_adapter)
        assert res.success is True
        assert "/describe" in res.output
        assert "/tables" in res.output
        assert "/triggers" in res.output
        assert "/routines" in res.output
        assert "/sequences" in res.output
        assert "/source" in res.output
        assert "/errors" in res.output
        assert "/explain" in res.output
        assert "/more" in res.output
        assert "/prev" in res.output

    def test_tables_command(
        self, dummy_snapshot: SchemaSnapshot, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        handler = CommandHandler()
        res = handler.handle("/tables", sqlite_adapter, grounding=None)
        # Using sqlite_adapter directly introspects accounts, orders, active_accounts
        assert res.success is True
        assert "accounts" in res.output
        assert "orders" in res.output
        assert "active_accounts" in res.output

    def test_describe_table(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/describe accounts", sqlite_adapter)
        assert res.success is True
        assert "Table: accounts" in res.output
        assert "username" in res.output
        assert "balance" in res.output
        assert "TRIGGERS:" in res.output
        assert "trg_audit" in res.output

    def test_describe_nonexistent(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/describe non_existent_table", sqlite_adapter)
        assert res.success is False
        assert "not found" in res.output.lower()

    def test_describe_view_routine_sequence_type(self, dummy_snapshot: SchemaSnapshot) -> None:
        # Test describe on snapshot with view, routine, sequence, type
        handler = CommandHandler()

        class DummyAdapter:
            def introspect(self) -> SchemaSnapshot:
                return dummy_snapshot

        adapter: Any = DummyAdapter()

        # View
        r_view = handler.handle("/describe v_users", adapter)
        assert r_view.success is True
        assert "View: v_users" in r_view.output

        # Routine
        r_rtn = handler.handle("/describe calculate_tax", adapter)
        assert r_rtn.success is True
        assert "Routine: calculate_tax" in r_rtn.output
        assert "FUNCTION" in r_rtn.output
        assert "plpgsql" in r_rtn.output

        # Sequence
        r_seq = handler.handle("/describe user_id_seq", adapter)
        assert r_seq.success is True
        assert "Sequence: user_id_seq" in r_seq.output
        assert "bigint" in r_seq.output

        # Type
        r_type = handler.handle("/describe status_enum", adapter)
        assert r_type.success is True
        assert "Type: status_enum" in r_type.output
        assert "active, inactive, pending" in r_type.output

    def test_triggers_command_all_and_filtered(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        # All triggers
        res_all = handler.handle("/triggers", sqlite_adapter)
        assert res_all.success is True
        assert "trg_audit" in res_all.output

        # Filtered by table
        res_filt = handler.handle("/triggers accounts", sqlite_adapter)
        assert res_filt.success is True
        assert "trg_audit" in res_filt.output

        # Filtered by table with no triggers
        res_empty = handler.handle("/triggers orders", sqlite_adapter)
        assert res_empty.success is True
        assert "No triggers found on table 'orders'" in res_empty.output

    def test_routines_command(self, dummy_snapshot: SchemaSnapshot) -> None:
        handler = CommandHandler()

        class DummyAdapter:
            def introspect(self) -> SchemaSnapshot:
                return dummy_snapshot

        adapter: Any = DummyAdapter()
        res = handler.handle("/routines", adapter)
        assert res.success is True
        assert "calculate_tax" in res.output
        assert "FUNCTION" in res.output

    def test_sequences_command(self, dummy_snapshot: SchemaSnapshot) -> None:
        handler = CommandHandler()

        class DummyAdapter:
            def introspect(self) -> SchemaSnapshot:
                return dummy_snapshot

        adapter: Any = DummyAdapter()
        res = handler.handle("/sequences", adapter)
        assert res.success is True
        assert "user_id_seq" in res.output
        assert "bigint" in res.output

    def test_source_command_sqlite(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/source trg_audit", sqlite_adapter)
        assert res.success is True
        assert "OBJECT: trg_audit" in res.output
        assert "SOURCE SHA-256:" in res.output
        assert "CREATE TRIGGER trg_audit" in res.output

    def test_source_command_not_found(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/source unknown_obj", sqlite_adapter)
        assert res.success is False
        assert "Source code for 'unknown_obj' not found" in res.output

    def test_explain_command_sqlite(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/explain SELECT * FROM accounts WHERE id = 1", sqlite_adapter)
        assert res.success is True
        assert "EXPLAIN QUERY PLAN:" in res.output
        assert "SEARCH" in res.output or "SCAN" in res.output

    def test_explain_command_error(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        handler = CommandHandler()
        res = handler.handle("/explain SELECT * FROM nonexistent_table_xyz", sqlite_adapter)
        assert res.success is False
        assert "EXPLAIN failed" in res.output
        # Verify recorded in error tracker
        err_res = handler.handle("/errors", sqlite_adapter)
        assert err_res.success is True
        assert "LAST RECORDED ERROR:" in err_res.output
        assert "nonexistent_table_xyz" in err_res.output


class TestCursorPagingManager:
    """Verifies paging (/more, /prev) with 60s idle limit and 100,000-row ceiling (D-74, D-127)."""

    def test_paging_navigation(self) -> None:
        pm = PagingManager(page_size=5)
        # Create 12 rows
        rows = [[f"row_{i}"] for i in range(12)]
        init_page = pm.start_session("SELECT name FROM t", ["name"], rows)
        assert "Page: rows 1-5 of 12" in init_page
        assert "row_0" in init_page
        assert "row_4" in init_page

        # /more (page 2)
        p2 = pm.next_page()
        assert "Page: rows 6-10 of 12" in p2
        assert "row_5" in p2
        assert "row_9" in p2

        # /more (page 3)
        p3 = pm.next_page()
        assert "Page: rows 11-12 of 12" in p3
        assert "row_10" in p3
        assert "row_11" in p3

        # /more past end
        p_end = pm.next_page()
        assert "End of result set reached (12 total rows)" in p_end

        # /prev (back to page 2)
        prev_p2 = pm.prev_page()
        assert "Page: rows 6-10 of 12" in prev_p2

        # /prev (back to page 1)
        prev_p1 = pm.prev_page()
        assert "Page: rows 1-5 of 12" in prev_p1

        # /prev before beginning
        prev_start = pm.prev_page()
        assert "Already at the beginning" in prev_start

    def test_paging_60s_idle_timeout(self) -> None:
        # Use short timeout to test expiration
        pm = PagingManager(page_size=5, idle_timeout_seconds=0.02)
        pm.start_session("SELECT 1", ["num"], [[1], [2], [3], [4], [5], [6]])
        assert pm.is_active is True

        time.sleep(0.08)
        assert pm.is_active is False
        expired_msg = pm.next_page()
        assert "expired after 60 seconds of idle time" in expired_msg

    def test_paging_100k_ceiling(self) -> None:
        pm = PagingManager(page_size=10, max_rows_ceiling=25)
        rows = [[i] for i in range(100)]  # 100 rows provided, ceiling 25
        page = pm.start_session("SELECT n FROM gen", ["n"], rows)
        assert "Ceiling reached at 25 rows" in page
        assert len(pm._session.rows) == 25  # type: ignore[union-attr]


class TestOrchestratorCommands:
    """Verifies SessionOrchestrator integration with deterministic commands (D-89, D-127, D-128)."""

    def test_orchestrator_tables_and_describe(self, sqlite_adapter: SqliteEngineAdapter) -> None:
        gw = ExecutionGateway(sqlite_adapter)
        orchestrator = SessionOrchestrator(gw)

        res_tables = orchestrator.execute_turn("/tables")
        assert res_tables.outcome == "Success"
        assert "accounts" in res_tables.summary
        assert "orders" in res_tables.summary

        res_desc = orchestrator.execute_turn("/describe accounts")
        assert res_desc.outcome == "Success"
        assert "Table: accounts" in res_desc.summary
        assert "username" in res_desc.summary

    def test_orchestrator_forbidden_command_fails_closed(
        self, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        gw = ExecutionGateway(sqlite_adapter)
        orchestrator = SessionOrchestrator(gw)

        res_prohibited = orchestrator.execute_turn(r"\! cat /etc/passwd")
        assert res_prohibited.outcome == "Failed"
        assert "prohibited" in res_prohibited.summary.lower()
        assert "never exist in unsql" in res_prohibited.summary.lower()

    def test_orchestrator_unknown_slash_command_fails_closed(
        self, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        gw = ExecutionGateway(sqlite_adapter)
        orchestrator = SessionOrchestrator(gw)

        res_unknown = orchestrator.execute_turn("/magic_ai_action")
        assert res_unknown.outcome == "Failed"
        assert "Unknown command '/magic_ai_action'" in res_unknown.summary
        assert "never forwarded to ai models" in res_unknown.summary.lower()

    def test_orchestrator_export_commands_allowed(
        self, sqlite_adapter: SqliteEngineAdapter
    ) -> None:
        gw = ExecutionGateway(sqlite_adapter)
        orchestrator = SessionOrchestrator(gw)

        res_export_bare = orchestrator.execute_turn("/export")
        assert res_export_bare.outcome == "Success"
        assert "Usage: /export" in res_export_bare.summary
        assert "interactive export query popup" in res_export_bare.summary

        res_to_csv_bare = orchestrator.execute_turn("/to_csv")
        assert res_to_csv_bare.outcome == "Success"
        assert "Usage: /export" in res_to_csv_bare.summary

    def test_app_service_export_command_execution(
        self, sqlite_adapter: SqliteEngineAdapter, tmp_path: Path
    ) -> None:
        gw = ExecutionGateway(sqlite_adapter)
        app_service = AppService(
            gateway=gw,
            user_data_dir=tmp_path,
            exporter_fn=_safe_export_bridge,
        )

        res = app_service.execute_command(
            "/export test_accounts.csv SELECT * FROM accounts ORDER BY id;"
        )
        assert res.success is True
        assert "Exported" in res.output
        assert "test_accounts.csv" in res.output
        assert (tmp_path / "exports" / "test_accounts.csv").exists()
