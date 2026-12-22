"""Unit tests for Phase 17 Packet 17.11: Engine-native command equivalents (D-127, D-128).

Verifies:
1. /describe outputs complete metadata for tables, views, routines, triggers, sequences, and types.
2. /tables outputs all tables, views, and materialized views with column counts.
3. /triggers lists all triggers or filters by table.
4. /routines lists stored routines with language and security attributes.
5. /sequences lists sequences with bounds and increment.
6. /source displays exact stored source and SHA-256 digest.
7. /errors displays recent compilation/execution errors.
8. /explain produces execution plan without mutating.
9. /more and /prev page through results with 60s idle timeout and 100,000-row ceiling (D-74, D-127).
10. Prohibited script/host commands (\\!, \\i, HOST, @, .shell, /run, /exec) fail closed (D-128).
11. Unknown slash commands fail closed and are NEVER forwarded to models (D-89, D-128).
12. SessionOrchestrator executes slash and dot commands end-to-end.
"""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import MagicMock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    EngineType,
    MaterializedViewMetadata,
    RoutineMetadata,
    SchemaSnapshot,
    SequenceMetadata,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
    TypeMetadata,
    ViewMetadata,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.runtime.commands import (
    CommandHandler,
    ErrorTracker,
    PagingManager,
)
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator


def make_context(engine: EngineType = "sqlite", db_name: str = ":memory:") -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine=engine,
        server_version="3.45.0",
        database_name=db_name,
        schema_name="main",
        role_name="operator",
        read_only=False,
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


@pytest.fixture
def sqlite_adapter() -> Any:
    ctx = make_context("sqlite", ":memory:")
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    with raw:
        raw.execute(
            "CREATE TABLE IF NOT EXISTS accounts "
            "(id INTEGER PRIMARY KEY, balance REAL, owner TEXT NOT NULL);"
        )
        raw.execute("CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY, note TEXT);")
        raw.execute("CREATE VIEW IF NOT EXISTS v_accounts AS SELECT id, balance FROM accounts;")
        raw.execute(
            "CREATE TRIGGER IF NOT EXISTS tr_audit AFTER INSERT ON accounts "
            "BEGIN INSERT INTO audit_log (note) VALUES ('inserted'); END;"
        )
    yield adapter
    adapter.disconnect()


_MOCK_FP = "a" * 64


@pytest.fixture
def mock_snapshot() -> SchemaSnapshot:
    return SchemaSnapshot(
        schema_version="1.0",
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-07T12:00:00Z",
        schema_fingerprint=_MOCK_FP,
        tables=[
            TableMetadata(
                name="accounts",
                row_level_security=False,
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                    TableColumn(name="balance", data_type="REAL", nullable=True, sensitive=False),
                    TableColumn(name="secret_pin", data_type="TEXT", nullable=True, sensitive=True),
                ],
                constraints=[
                    TableConstraint(name="pk_accounts", type="primary_key", columns=["id"])
                ],
                indexes=[
                    TableIndex(name="idx_balance", columns=["balance"], unique=False, partial=False)
                ],
                object_fingerprint=_MOCK_FP,
            ),
        ],
        views=[
            ViewMetadata(
                name="v_accounts",
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                    TableColumn(name="balance", data_type="REAL", nullable=True, sensitive=False),
                ],
                object_fingerprint=_MOCK_FP,
            )
        ],
        materialized_views=[
            MaterializedViewMetadata(
                name="mv_summary",
                schema_name="public",
                columns=[
                    TableColumn(name="total", data_type="REAL", nullable=False, sensitive=False),
                ],
                populated=True,
                source_hash=_MOCK_FP,
                object_fingerprint=_MOCK_FP,
            )
        ],
        triggers=[
            TriggerMetadata(
                name="tr_audit",
                table_name="accounts",
                timing="after",
                events=["insert"],
                source_hash=_MOCK_FP,
                object_fingerprint=_MOCK_FP,
            )
        ],
        routines=[
            RoutineMetadata(
                name="calculate_interest",
                kind="function",
                language="plpgsql",
                compile_status="valid",
                volatility="volatile",
                security_definer=False,
                source_hash=_MOCK_FP,
                object_fingerprint=_MOCK_FP,
            ),
            RoutineMetadata(
                name="secure_vault_proc",
                kind="procedure",
                language="plpgsql",
                compile_status="valid",
                volatility=None,
                security_definer=True,
                source_hash=_MOCK_FP,
                object_fingerprint=_MOCK_FP,
            ),
        ],
        sequences=[
            SequenceMetadata(
                name="seq_order_id",
                schema_name="public",
                data_type="bigint",
                start_value=1,
                increment_by=1,
                min_value=1,
                max_value=999999,
                object_fingerprint=_MOCK_FP,
            )
        ],
        types=[
            TypeMetadata(
                name="status_enum",
                schema_name="public",
                kind="enum",
                values=["pending", "approved", "rejected"],
                object_fingerprint=_MOCK_FP,
            )
        ],
    )


def test_command_tables(sqlite_adapter: SqliteEngineAdapter) -> None:
    handler = CommandHandler()
    res = handler.handle("/tables", sqlite_adapter)
    assert res.success is True
    assert "accounts" in res.output
    assert "audit_log" in res.output
    assert "v_accounts" in res.output
    assert "TABLE" in res.output
    assert "VIEW" in res.output


def test_command_describe_table(
    mock_snapshot: SchemaSnapshot, sqlite_adapter: SqliteEngineAdapter
) -> None:
    handler = CommandHandler()
    grounding = MagicMock()
    grounding.schema_snapshot = mock_snapshot

    res = handler.handle("/describe accounts", sqlite_adapter, grounding)
    assert res.success is True
    assert "Table: accounts" in res.output
    assert "COLUMNS:" in res.output
    assert "id" in res.output
    assert "secret_pin" in res.output
    assert "CONSTRAINTS:" in res.output
    assert "pk_accounts" in res.output
    assert "INDEXES:" in res.output
    assert "idx_balance" in res.output
    assert "TRIGGERS:" in res.output
    assert "tr_audit" in res.output


def test_command_describe_routine_trigger_sequence_type(
    mock_snapshot: SchemaSnapshot, sqlite_adapter: SqliteEngineAdapter
) -> None:
    handler = CommandHandler()
    grounding = MagicMock()
    grounding.schema_snapshot = mock_snapshot

    # Routine
    res = handler.handle("/describe calculate_interest", sqlite_adapter, grounding)
    assert res.success is True
    assert "Routine: calculate_interest" in res.output
    assert "Kind: FUNCTION" in res.output
    assert "Security: INVOKER" in res.output

    # Procedure with definer
    res = handler.handle("/describe secure_vault_proc", sqlite_adapter, grounding)
    assert res.success is True
    assert "Security: DEFINER" in res.output

    # Trigger
    res = handler.handle("/describe tr_audit", sqlite_adapter, grounding)
    assert res.success is True
    assert "Trigger: tr_audit" in res.output
    assert "Table: accounts" in res.output
    assert "Timing: AFTER" in res.output

    # Sequence
    res = handler.handle("/describe seq_order_id", sqlite_adapter, grounding)
    assert res.success is True
    assert "Sequence: seq_order_id" in res.output
    assert "Start Value: 1" in res.output

    # Type
    res = handler.handle("/describe status_enum", sqlite_adapter, grounding)
    assert res.success is True
    assert "Type: status_enum" in res.output
    assert "pending, approved, rejected" in res.output

    # Missing
    res = handler.handle("/describe non_existent", sqlite_adapter, grounding)
    assert res.success is False
    assert "not found" in res.output


def test_command_triggers_and_routines_and_sequences(
    mock_snapshot: SchemaSnapshot, sqlite_adapter: SqliteEngineAdapter
) -> None:
    handler = CommandHandler()
    grounding = MagicMock()
    grounding.schema_snapshot = mock_snapshot

    # /triggers
    res_tr = handler.handle("/triggers", sqlite_adapter, grounding)
    assert res_tr.success is True
    assert "tr_audit" in res_tr.output

    # /triggers <table_filter>
    res_tr_filtered = handler.handle("/triggers accounts", sqlite_adapter, grounding)
    assert res_tr_filtered.success is True
    assert "tr_audit" in res_tr_filtered.output

    res_tr_none = handler.handle("/triggers audit_log", sqlite_adapter, grounding)
    assert res_tr_none.success is True
    assert "No triggers found on table 'audit_log'" in res_tr_none.output

    # /routines
    res_rt = handler.handle("/routines", sqlite_adapter, grounding)
    assert res_rt.success is True
    assert "calculate_interest" in res_rt.output
    assert "secure_vault_proc" in res_rt.output

    # /sequences
    res_seq = handler.handle("/sequences", sqlite_adapter, grounding)
    assert res_seq.success is True
    assert "seq_order_id" in res_seq.output


def test_command_source(sqlite_adapter: SqliteEngineAdapter) -> None:
    handler = CommandHandler()
    res = handler.handle("/source tr_audit", sqlite_adapter)
    assert res.success is True
    assert "OBJECT: tr_audit" in res.output
    assert "SOURCE SHA-256:" in res.output
    assert "CREATE TRIGGER tr_audit" in res.output

    res_missing = handler.handle("/source non_existent_routine", sqlite_adapter)
    assert res_missing.success is False
    assert "not found" in res_missing.output


def test_command_errors() -> None:
    error_tracker = ErrorTracker()
    handler = CommandHandler(error_tracker=error_tracker)

    # Empty
    res_clean = handler.handle("/errors", MagicMock())
    assert res_clean.success is True
    assert "No compilation or execution errors recorded" in res_clean.output

    # Recorded error
    error_tracker.record_error(
        "syntax error at or near 'INVALID'",
        error_code="42601",
        line=12,
        position=45,
        hint="Check syntax near identifier",
        sql="CREATE FUNCTION foo() ... INVALID",
    )
    res_err = handler.handle("/errors", MagicMock())
    assert res_err.success is True
    assert "LAST RECORDED ERROR:" in res_err.output
    assert "Code: 42601" in res_err.output
    assert "syntax error at or near 'INVALID'" in res_err.output
    assert "Line: 12" in res_err.output
    assert "Position: 45" in res_err.output
    assert "Hint: Check syntax near identifier" in res_err.output


def test_command_explain(sqlite_adapter: SqliteEngineAdapter) -> None:
    handler = CommandHandler()
    res = handler.handle("/explain SELECT id, balance FROM accounts", sqlite_adapter)
    assert res.success is True
    assert "EXPLAIN QUERY PLAN:" in res.output
    assert "SCAN" in res.output or "SEARCH" in res.output or "accounts" in res.output

    res_empty = handler.handle("/explain", sqlite_adapter)
    assert res_empty.success is False
    assert "Usage: /explain <query>" in res_empty.output


def test_command_paging_more_and_prev() -> None:
    paging = PagingManager(page_size=2, idle_timeout_seconds=0.5, max_rows_ceiling=10)
    handler = CommandHandler(paging_manager=paging)

    rows = [[i, f"user_{i}"] for i in range(1, 10)]
    cols = ["id", "username"]

    # Start paging session
    first_page = paging.start_session("SELECT * FROM users", cols, rows)
    assert "Page: rows 1-2 of 9" in first_page
    assert "user_1" in first_page
    assert "user_2" in first_page

    # /more (page 2)
    res_more1 = handler.handle("/more", MagicMock())
    assert res_more1.success is True
    assert "Page: rows 3-4 of 9" in res_more1.output
    assert "user_3" in res_more1.output

    # /more (page 3)
    res_more2 = handler.handle("/more", MagicMock())
    assert res_more2.success is True
    assert "Page: rows 5-6 of 9" in res_more2.output

    # /prev (back to page 2)
    res_prev = handler.handle("/prev", MagicMock())
    assert res_prev.success is True
    assert "Page: rows 3-4 of 9" in res_prev.output

    # Idle timeout (D-127: closes after idle limit)
    time.sleep(0.6)
    res_expired = handler.handle("/more", MagicMock())
    assert res_expired.success is True
    assert (
        "expired after 60 seconds of idle time" in res_expired.output
        or "No active paging session" in res_expired.output
    )


def test_command_paging_100k_ceiling() -> None:
    ceiling = 100
    paging = PagingManager(page_size=20, max_rows_ceiling=ceiling)
    rows = [[i] for i in range(250)]
    cols = ["id"]

    out = paging.start_session("SELECT id FROM big_table", cols, rows)
    assert f"Ceiling reached at {ceiling} rows" in out
    assert "of 100" in out


def test_prohibited_script_commands_fail_closed(sqlite_adapter: SqliteEngineAdapter) -> None:
    handler = CommandHandler()
    prohibited_examples = [
        "\\! ls",
        "\\i script.sql",
        "HOST dir",
        "@script.sql",
        ".shell rm -rf",
        "/run script.sql",
        "/exec evil.bin",
        "/shell whoami",
        "/sh test.sh",
        "/bash script.sh",
    ]

    for bad_cmd in prohibited_examples:
        with pytest.raises(PolicyError) as exc_info:
            handler.handle(bad_cmd, sqlite_adapter)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "D-128" in exc_info.value.message or "prohibited" in exc_info.value.message.lower()


def test_unknown_slash_command_never_forwarded_to_model(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    handler = CommandHandler()
    unknown_cmds = ["/foobar", "/badcommand", "/execute", "/magic"]

    for unk in unknown_cmds:
        with pytest.raises(PolicyError) as exc_info:
            handler.handle(unk, sqlite_adapter)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "never forwarded to AI models" in exc_info.value.message
        assert "D-89" in exc_info.value.message


def test_shlex_syntax_error_returns_clean_result(sqlite_adapter: SqliteEngineAdapter) -> None:
    handler = CommandHandler()
    res = handler.handle('/describe "unclosed quote', sqlite_adapter)
    assert res.success is False
    assert "Command syntax error" in res.output


def test_orchestrator_handles_commands_end_to_end(sqlite_adapter: SqliteEngineAdapter) -> None:
    gateway = ExecutionGateway(adapter=sqlite_adapter)
    orchestrator = SessionOrchestrator(gateway=gateway)

    # 1. /tables
    res_tables = orchestrator.execute_turn("/tables")
    assert res_tables.outcome == "Success"
    assert "accounts" in res_tables.summary

    # 2. /describe accounts
    res_desc = orchestrator.execute_turn("/describe accounts")
    assert res_desc.outcome == "Success"
    assert "Table: accounts" in res_desc.summary

    # 3. Prohibited command
    res_prohibited = orchestrator.execute_turn("\\! dir")
    assert res_prohibited.outcome == "Failed"
    assert "prohibited" in res_prohibited.summary.lower()

    # 4. Unknown command
    res_unknown = orchestrator.execute_turn("/notacommand")
    assert res_unknown.outcome == "Failed"
    assert "never forwarded to AI models" in res_unknown.summary


@settings(max_examples=25, suppress_health_check=[HealthCheck.too_slow])
@given(cmd=st.sampled_from(["\\!", "\\i", "HOST", "@script", ".shell", "/run", "/exec", "/shell"]))
def test_hypothesis_prohibited_commands_always_denied(cmd: str) -> None:
    ctx = make_context("sqlite")
    adapter = SqliteEngineAdapter(ctx)
    handler = CommandHandler()
    with pytest.raises(PolicyError) as exc_info:
        handler.handle(f"{cmd} arg1 arg2", adapter)
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
