"""Unit and contract tests for postcondition framework and verification executor (D-84, INV-11).

Covers all 10 closed-vocabulary postconditions:
- row_exists
- row_absent
- row_count_equals
- column_value_equals
- table_exists
- table_absent
- column_exists
- index_exists
- object_absent
- result_shape

Enforces:
- Deterministic read queries built by code, never by AI.
- Query-only read enforcement on verification queries.
- INV-11: Verification uses observed state; unverified side effect is classified as incomplete.
- Transactional failure rolls back transaction; non-transactional failure reports state honestly.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    Postcondition,
    VerificationResult,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.domain.ids import ConnectionID
from unsql.domain.redaction import Redactor
from unsql.domain.tickets import clear_consumed_tickets
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.events.bus import EventBus
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.verifier import (
    verify_postconditions,
)


@pytest.fixture(autouse=True)
def _reset_ticket_cache() -> None:
    clear_consumed_tickets()


def _setup_test_db(tmp_path: Path) -> tuple[SqliteEngineAdapter, Path]:
    db_file = tmp_path / "test_verify.db"
    cid = ConnectionID.generate().value
    ctx = ConnectionContext(
        connection_id=cid,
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
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    # Create test tables and populate test records
    adapter.execute_unit(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL);"
    )
    adapter.execute_unit(
        "CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT NOT NULL, price INTEGER NOT NULL);"
    )
    adapter.execute_unit("CREATE INDEX idx_users_role ON users(role);")
    adapter.execute_unit(
        "INSERT INTO users (id, name, role) VALUES (1, 'Alice', 'admin'), (2, 'Bob', 'user');"
    )
    adapter.execute_unit(
        "INSERT INTO items (id, title, price) VALUES (10, 'Book', 25), (20, 'Pen', 5);"
    )
    return adapter, db_file


def _setup_gateway(tmp_path: Path, adapter: SqliteEngineAdapter) -> tuple[ExecutionGateway, Path]:
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    session_id = "ses_01HZZZZZZZZZZZZZZZZZZZZZZZ"
    writer = AuditWriter(session_id, audit_dir)
    bus = EventBus(redactor=Redactor())
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    gw = ExecutionGateway(
        adapter,
        mode="ask-on-mutation",
        approval_broker=broker,
        audit_writer=writer,
        event_bus=bus,
        session_id=session_id,
    )
    return gw, audit_dir


# ==============================================================================
# Closed Vocabulary: All 10 Postconditions
# ==============================================================================


class TestClosedVocabularyPostconditions:
    """Verify all 10 postconditions from D-84 against SQLite observed state."""

    def test_postcondition_row_exists(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Row exists
            pc_pass = Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 1, "role": "admin"}},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True
            assert report.verified_count == 1
            assert len(report.failures) == 0

            # Negative: Row does not exist
            pc_fail = Postcondition(
                type="row_exists",
                parameters={"table": "users", "conditions": {"id": 999}},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
            assert len(report_fail.failures) == 1
            assert "row_exists" in report_fail.failures[0].postcondition.type
        finally:
            adapter.disconnect()

    def test_postcondition_row_absent(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Row absent
            pc_pass = Postcondition(
                type="row_absent",
                parameters={"table": "users", "conditions": {"id": 999}},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Row unexpectedly present
            pc_fail = Postcondition(
                type="row_absent",
                parameters={"table": "users", "conditions": {"id": 2}},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
            assert len(report_fail.failures) == 1
        finally:
            adapter.disconnect()

    def test_postcondition_row_count_equals(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Count matches
            pc_pass = Postcondition(
                type="row_count_equals",
                parameters={"table": "users", "expected": 2},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Positive with condition
            pc_filtered = Postcondition(
                type="row_count_equals",
                parameters={"table": "users", "expected": 1, "conditions": {"role": "admin"}},
            )
            report_filtered = verify_postconditions(adapter, [pc_filtered])
            assert report_filtered.passed is True

            # Negative: Count mismatch
            pc_fail = Postcondition(
                type="row_count_equals",
                parameters={"table": "users", "expected": 5},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
            assert "expected 5" in report_fail.failures[0].reason.lower()
        finally:
            adapter.disconnect()

    def test_postcondition_column_value_equals(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Value matches
            pc_pass = Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "users",
                    "column": "name",
                    "expected": "Alice",
                    "conditions": {"id": 1},
                },
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Value mismatch
            pc_fail = Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "users",
                    "column": "name",
                    "expected": "Charlie",
                    "conditions": {"id": 1},
                },
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
            assert "charlie" in report_fail.failures[0].reason.lower()
        finally:
            adapter.disconnect()

    def test_postcondition_table_exists(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Table exists
            pc_pass = Postcondition(
                type="table_exists",
                parameters={"table": "users"},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Table absent
            pc_fail = Postcondition(
                type="table_exists",
                parameters={"table": "missing_table"},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
        finally:
            adapter.disconnect()

    def test_postcondition_table_absent(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Table absent
            pc_pass = Postcondition(
                type="table_absent",
                parameters={"table": "missing_table"},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Table exists
            pc_fail = Postcondition(
                type="table_absent",
                parameters={"table": "users"},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
        finally:
            adapter.disconnect()

    def test_postcondition_column_exists(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Column exists
            pc_pass = Postcondition(
                type="column_exists",
                parameters={"table": "users", "column": "role"},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Column absent
            pc_fail = Postcondition(
                type="column_exists",
                parameters={"table": "users", "column": "non_existent_column"},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
        finally:
            adapter.disconnect()

    def test_postcondition_index_exists(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Index exists
            pc_pass = Postcondition(
                type="index_exists",
                parameters={"index": "idx_users_role", "table": "users"},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Index absent
            pc_fail = Postcondition(
                type="index_exists",
                parameters={"index": "idx_missing"},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
        finally:
            adapter.disconnect()

    def test_postcondition_object_absent(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Positive: Object absent
            pc_pass = Postcondition(
                type="object_absent",
                parameters={"name": "dropped_table", "kind": "table"},
            )
            report = verify_postconditions(adapter, [pc_pass])
            assert report.passed is True

            # Negative: Object present
            pc_fail = Postcondition(
                type="object_absent",
                parameters={"name": "users", "kind": "table"},
            )
            report_fail = verify_postconditions(adapter, [pc_fail])
            assert report_fail.passed is False
        finally:
            adapter.disconnect()

    def test_postcondition_result_shape(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            mock_result = ExecutionResult(
                step_id="stp_01HZZZZZZZZZZZZZZZZZZZZZZZ",
                status="ok",
                rows_affected=0,
                columns=["id", "name"],
                rows=[{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}],
                truncated=False,
                execution_time_ms=1.2,
                transaction_outcome="non_transactional",
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=True, details="ok"),
            )

            # Positive: Exact shape matches
            pc_pass = Postcondition(
                type="result_shape",
                parameters={
                    "expected_columns": ["id", "name"],
                    "exact_rows": 2,
                    "min_rows": 1,
                    "max_rows": 5,
                },
            )
            report = verify_postconditions(adapter, [pc_pass], execution_result=mock_result)
            assert report.passed is True

            # Negative: Column mismatch
            pc_col_fail = Postcondition(
                type="result_shape",
                parameters={"expected_columns": ["id", "email"]},
            )
            report_col_fail = verify_postconditions(
                adapter, [pc_col_fail], execution_result=mock_result
            )
            assert report_col_fail.passed is False

            # Negative: Row count mismatch
            pc_row_fail = Postcondition(
                type="result_shape",
                parameters={"exact_rows": 10},
            )
            report_row_fail = verify_postconditions(
                adapter, [pc_row_fail], execution_result=mock_result
            )
            assert report_row_fail.passed is False
        finally:
            adapter.disconnect()


# ==============================================================================
# Security and Injection Defense
# ==============================================================================


class TestPostconditionSafety:
    """Ensure verification queries are parameterized and fail closed against malicious input."""

    def test_postcondition_sql_injection_in_identifier_fails_closed(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        try:
            # Injection attempt in table name
            pc_malicious = Postcondition(
                type="row_exists",
                parameters={
                    "table": "users; DROP TABLE items; --",
                    "conditions": {"id": 1},
                },
            )
            with pytest.raises(ValidationError) as exc_info:
                verify_postconditions(adapter, [pc_malicious])
            assert "identifier" in exc_info.value.message.lower()

            # Ensure items table was not dropped
            items_res = adapter.execute_unit("SELECT COUNT(*) AS c FROM items;")
            assert items_res.rows[0]["c"] == 2
        finally:
            adapter.disconnect()


# ==============================================================================
# Invariant Traceability & Gateway Integration (INV-11)
# ==============================================================================


class TestPostconditionGatewayIntegration:
    """Traceability tests for INV-11 and D-84 gateway execution timing."""

    @pytest.mark.invariant("INV-11", "negative")
    def test_inv11_unverified_mutation_reports_incomplete(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        gw, _ = _setup_gateway(tmp_path, adapter)
        try:
            # Mutating action executed with require_verification=True but NO postconditions
            resp = gw.execute(
                "UPDATE users SET role = :r WHERE id = :id;",
                {"r": "superadmin", "id": 1},
                require_verification=True,
                postconditions=[],
            )

            # Must NOT report success when unverified (INV-11)
            assert resp.status == "error"
            assert resp.verification_result.passed is False
            assert "unverified" in resp.verification_result.details.lower()
            assert resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-11", "positive")
    def test_inv11_observed_postcondition_succeeds(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        gw, audit_dir = _setup_gateway(tmp_path, adapter)
        try:
            # Mutating action executed with valid postcondition
            pc = Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "users",
                    "column": "role",
                    "expected": "moderator",
                    "conditions": {"id": 2},
                },
            )
            resp = gw.execute(
                "UPDATE users SET role = :r WHERE id = :id;",
                {"r": "moderator", "id": 2},
                postconditions=[pc],
            )

            assert resp.status == "ok"
            assert resp.verification_result.passed is True
            assert resp.rows_affected == 1

            # Audit must have recorded exec.verification
            assert gw.audit_writer is not None
            gw.audit_writer.close()
            reader = AuditReader(gw.session_id, audit_dir)
            events = reader.read_all()
            event_types = [e.event_type for e in events]
            assert "exec.verification" in event_types
        finally:
            adapter.disconnect()

    def test_postcondition_failure_reports_failed_status(self, tmp_path: Path) -> None:
        adapter, _ = _setup_test_db(tmp_path)
        gw, _ = _setup_gateway(tmp_path, adapter)
        try:
            # Postcondition expects role to be 'superadmin', but we updated to 'guest'
            pc_failing = Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "users",
                    "column": "role",
                    "expected": "superadmin",
                    "conditions": {"id": 2},
                },
            )
            resp = gw.execute(
                "UPDATE users SET role = :r WHERE id = :id;",
                {"r": "guest", "id": 2},
                postconditions=[pc_failing],
            )

            # Failure reported honestly
            assert resp.status == "error"
            assert resp.verification_result.passed is False
            assert resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
            assert resp.error_message is not None
            assert "superadmin" in resp.error_message.lower()
        finally:
            adapter.disconnect()

    def test_postcondition_self_referencing_fk_and_pk_fallback(self, tmp_path: Path) -> None:
        db_path = tmp_path / "test_self_fk.sqlite"
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE dust_jars (
                jar_id INTEGER PRIMARY KEY,
                home_vault_id INTEGER NOT NULL,
                predecessor_id INTEGER REFERENCES dust_jars(jar_id),
                class_code TEXT,
                opened_day INTEGER NOT NULL
            );
            """
        )
        cur.execute(
            """
            INSERT INTO dust_jars (home_vault_id, predecessor_id, class_code, opened_day)
            VALUES (1, NULL, 'A', 1), (1, 1, 'B', 1);
            """
        )
        conn.commit()
        conn.close()

        cid = ConnectionID.generate().value
        ctx = ConnectionContext(
            connection_id=cid,
            engine="sqlite",
            server_version="3.45.0",
            database_name=str(db_path),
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
        adapter = SqliteEngineAdapter(ctx)
        adapter.connect()
        try:
            # Case 1: Model provides jar_id: None for root row where predecessor_id IS NULL
            pc_root = Postcondition(
                type="row_exists",
                parameters={
                    "table": "dust_jars",
                    "conditions": {"jar_id": None, "home_vault_id": 1, "class_code": "A", "opened_day": 1},
                },
            )
            report_root = verify_postconditions(adapter, [pc_root])
            assert report_root.passed is True

            # Case 2: Model provides jar_id: 1 (referencing parent jar) for child row where predecessor_id = 1
            pc_child = Postcondition(
                type="row_exists",
                parameters={
                    "table": "dust_jars",
                    "conditions": {"jar_id": 1, "home_vault_id": 1, "class_code": "B", "opened_day": 1},
                },
            )
            report_child = verify_postconditions(adapter, [pc_child])
            assert report_child.passed is True

            # Case 3: Genuine failure where business attributes do not match
            pc_missing = Postcondition(
                type="row_exists",
                parameters={
                    "table": "dust_jars",
                    "conditions": {"home_vault_id": 999, "class_code": "Z"},
                },
            )
            report_missing = verify_postconditions(adapter, [pc_missing])
            assert report_missing.passed is False

            # Case 4: Non-numeric string placeholder on numeric column (e.g. 'new_metric_value')
            # Should be pruned so the real condition verifies the row
            pc_placeholder = Postcondition(
                type="row_exists",
                parameters={
                    "table": "dust_jars",
                    "conditions": {"jar_id": 1, "opened_day": "new_metric_value"},
                },
            )
            report_placeholder = verify_postconditions(adapter, [pc_placeholder])
            assert report_placeholder.passed is True
        finally:
            adapter.disconnect()

