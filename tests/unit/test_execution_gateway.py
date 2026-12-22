"""Unit tests for the policy-enforced execution gateway (D-70, INV-01, INV-02, INV-03, INV-10).

Verifies:
- Complete execution safety pipeline:
  parse -> validate -> risk -> policy -> approval -> audit -> execute.
- Raw adapter isolation and ticket enforcement.
- Cryptographic HMAC-SHA256 ExecutionTicket verification, replay prevention, and forgery rejection.
- Audit event ordering: audit precedes side effects and records outcomes.
- ExecutionMode enforcement (ReadOnly, AskOnMutation).
- Pre-execution schema drift rejection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import (
    AnalysisError,
    EngineError,
    ErrorCode,
    PolicyError,
    ValidationError,
)
from unsql.domain.ids import ConnectionID
from unsql.domain.tickets import (
    clear_consumed_tickets,
    mint_execution_ticket,
)
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalResponse,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
)
from unsql.policy.modes import ExecutionMode
from unsql.runtime.gateway import ExecutionGateway


@pytest.fixture(autouse=True)
def _reset_ticket_cache() -> None:
    clear_consumed_tickets()


def _create_gateway(
    tmp_path: Path,
    *,
    mode: ExecutionMode = "ask-on-mutation",
    approval_broker: ApprovalBroker | None = None,
) -> tuple[ExecutionGateway, SqliteEngineAdapter, Path]:
    cid = ConnectionID.generate().value
    db_file = tmp_path / "test.db"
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

    # Pre-populate sample table
    adapter.execute_unit("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, balance INT);")
    adapter.execute_unit("INSERT INTO accounts VALUES (1, 'Alice', 100);")

    audit_dir = tmp_path / "audit"
    session_id = "ses_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    writer = AuditWriter(session_id, audit_dir)

    gw = ExecutionGateway(
        adapter,
        mode=mode,
        approval_broker=approval_broker,
        audit_writer=writer,
        session_id=session_id,
    )
    return gw, adapter, audit_dir


class TestExecutionGatewayPipeline:
    """Verify standard execution safety pipeline and audit trails (INV-01, INV-03, INV-10)."""

    @pytest.mark.invariant("INV-01", "positive")
    @pytest.mark.invariant("INV-03", "positive")
    @pytest.mark.invariant("INV-10", "positive")
    def test_query_execution_end_to_end(self, tmp_path: Path) -> None:
        gw, adapter, audit_dir = _create_gateway(tmp_path)

        resp = gw.execute("SELECT id, name, balance FROM accounts WHERE id = :id;", {"id": 1})
        assert resp.status == "ok"
        assert resp.rows == [{"id": 1, "name": "Alice", "balance": 100}]
        assert resp.approved is True
        assert resp.ticket is not None

        # Verify audit events emitted in correct order (INV-10)
        assert gw.audit_writer is not None
        gw.audit_writer.close()
        reader = AuditReader(gw.session_id, audit_dir)
        events = reader.read_all()
        event_types = [e.event_type for e in events]

        # Order must be policy.decision -> exec.intent -> exec.outcome
        assert event_types == ["policy.decision", "exec.intent", "exec.outcome"]
        adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_syntax_error_fails_closed_before_execution(self, tmp_path: Path) -> None:
        gw, adapter, audit_dir = _create_gateway(tmp_path)

        with pytest.raises(AnalysisError):
            gw.execute("SELEC * FROM accounts;")

        # Audit must record the denial
        assert gw.audit_writer is not None
        gw.audit_writer.close()
        reader = AuditReader(gw.session_id, audit_dir)
        events = reader.read_all()
        assert len(events) == 1
        assert events[0].event_type == "policy.decision"
        assert events[0].payload["effect"] == "deny"
        adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_multi_statement_injection_fails_closed(self, tmp_path: Path) -> None:
        gw, adapter, _ = _create_gateway(tmp_path)

        with pytest.raises(ValidationError):
            gw.execute("SELECT 1; DROP TABLE accounts;")

        adapter.disconnect()

    @pytest.mark.invariant("INV-05", "negative")
    def test_unknown_table_fails_closed(self, tmp_path: Path) -> None:
        gw, adapter, _ = _create_gateway(tmp_path)

        with pytest.raises(AnalysisError) as exc_info:
            gw.execute("SELECT * FROM non_existent_table_xyz;")

        assert exc_info.value.error_code == ErrorCode.VALIDATION_SCHEMA_INVALID
        adapter.disconnect()


class TestExecutionGatewayModesAndApprovals:
    """Verify ExecutionModes and approval enforcement (INV-06, INV-07)."""

    @pytest.mark.invariant("INV-03", "negative")
    @pytest.mark.invariant("INV-06", "negative")
    def test_readonly_mode_blocks_mutations(self, tmp_path: Path) -> None:
        gw, adapter, _ = _create_gateway(tmp_path, mode="read-only")

        with pytest.raises(PolicyError) as exc_info:
            gw.execute("UPDATE accounts SET balance = :b WHERE id = :id;", {"b": 200, "id": 1})

        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "read-only" in exc_info.value.message.lower()
        adapter.disconnect()

    @pytest.mark.invariant("INV-07", "positive")
    def test_ask_on_mutation_with_explicit_approval_succeeds(self, tmp_path: Path) -> None:
        broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
        gw, adapter, audit_dir = _create_gateway(
            tmp_path, mode="ask-on-mutation", approval_broker=broker
        )

        resp = gw.execute("UPDATE accounts SET balance = :b WHERE id = :id;", {"b": 150, "id": 1})
        assert resp.status == "ok"
        assert resp.rows_affected == 1

        # Verify audit contains approval.resolved
        assert gw.audit_writer is not None
        gw.audit_writer.close()
        reader = AuditReader(gw.session_id, audit_dir)
        event_types = [e.event_type for e in reader.read_all()]
        assert event_types == [
            "policy.decision",
            "approval.resolved",
            "exec.intent",
            "exec.outcome",
        ]
        adapter.disconnect()

    @pytest.mark.invariant("INV-07", "negative")
    def test_headless_deny_blocks_unapproved_mutation(self, tmp_path: Path) -> None:
        broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
        gw, adapter, _ = _create_gateway(tmp_path, mode="ask-on-mutation", approval_broker=broker)

        with pytest.raises(PolicyError) as exc_info:
            gw.execute("UPDATE accounts SET balance = :b WHERE id = :id;", {"b": 250, "id": 1})

        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        adapter.disconnect()

    @pytest.mark.invariant("INV-07", "positive")
    def test_destructive_operation_typed_confirmation_enforced(self, tmp_path: Path) -> None:
        broker = ApprovalBroker(
            provider=InjectableApprovalBroker(
                callback=lambda req: ApprovalResponse(
                    approved=True,
                    approval_id=req.approval_id,
                    typed_token="accounts",  # noqa: S106
                )
            )
        )
        gw, adapter, _ = _create_gateway(tmp_path, approval_broker=broker)

        resp = gw.execute("DROP TABLE accounts;")
        assert resp.status == "ok"
        adapter.disconnect()


class TestExecutionTicketVerification:
    """Verify HMAC ExecutionTicket friction and replay prevention (D-70, INV-02)."""

    @pytest.mark.invariant("INV-01", "negative")
    @pytest.mark.invariant("INV-02", "negative")
    def test_direct_adapter_call_without_ticket_fails_closed(self, tmp_path: Path) -> None:
        _gw, adapter, _ = _create_gateway(tmp_path)
        # Gateway enforces tickets on adapter
        assert adapter.enforce_tickets is True

        with pytest.raises(EngineError) as exc_info:
            adapter.execute_unit("SELECT 1;")

        assert "missing ExecutionTicket" in exc_info.value.message
        adapter.disconnect()

    @pytest.mark.invariant("INV-02", "negative")
    def test_forged_ticket_fails_closed(self, tmp_path: Path) -> None:
        _gw, adapter, _ = _create_gateway(tmp_path)

        forged_ticket = mint_execution_ticket(
            statement_fingerprint="0" * 64,
            parameter_digest="0" * 64,
            connection_id=adapter.context.connection_id,
            secret_key=b"bad_secret_key_0000000000000000",
        )

        with pytest.raises(EngineError) as exc_info:
            adapter.execute(
                "SELECT 1;",
                ticket=forged_ticket,
                statement_fingerprint="0" * 64,
                parameter_digest="0" * 64,
            )

        assert "invalid, replayed, or forged" in exc_info.value.message
        adapter.disconnect()

    @pytest.mark.invariant("INV-02", "negative")
    def test_replayed_ticket_fails_closed(self, tmp_path: Path) -> None:
        _gw, adapter, _ = _create_gateway(tmp_path)

        valid_ticket = mint_execution_ticket(
            statement_fingerprint="a" * 64,
            parameter_digest="b" * 64,
            connection_id=adapter.context.connection_id,
        )

        # First use -> verified and executed
        res1 = adapter.execute(
            "SELECT 1 AS c;",
            ticket=valid_ticket,
            statement_fingerprint="a" * 64,
            parameter_digest="b" * 64,
        )
        assert res1.status == "ok"

        # Replay attempt with same ticket -> rejected!
        with pytest.raises(EngineError) as exc_info:
            adapter.execute(
                "SELECT 1 AS c;",
                ticket=valid_ticket,
                statement_fingerprint="a" * 64,
                parameter_digest="b" * 64,
            )

        assert "invalid, replayed, or forged" in exc_info.value.message
        adapter.disconnect()

    @pytest.mark.invariant("INV-02", "negative")
    def test_ticket_with_different_parameters_fails_closed(self, tmp_path: Path) -> None:
        _gw, adapter, _ = _create_gateway(tmp_path)

        ticket = mint_execution_ticket(
            statement_fingerprint="a" * 64,
            parameter_digest="param_digest_1" + "0" * 50,
            connection_id=adapter.context.connection_id,
        )

        # Attempting to use ticket with different parameter digest
        with pytest.raises(EngineError) as exc_info:
            adapter.execute(
                "SELECT 1;",
                ticket=ticket,
                statement_fingerprint="a" * 64,
                parameter_digest="param_digest_2" + "0" * 50,
            )

        assert "invalid, replayed, or forged" in exc_info.value.message
        adapter.disconnect()


class TestSchemaDriftRejection:
    """Verify pre-execution drift checking through ExecutionGateway (INV-05, D-75)."""

    @pytest.mark.invariant("INV-05", "negative")
    def test_drifted_target_table_blocks_execution(self, tmp_path: Path) -> None:
        gw, adapter, _ = _create_gateway(tmp_path)

        baseline = adapter.introspect()
        gw.set_baseline_snapshot(baseline)

        # Modify schema out of band
        adapter.enforce_tickets = False
        adapter.execute_unit("ALTER TABLE accounts ADD COLUMN email TEXT;")
        adapter.enforce_tickets = True

        # Now attempting to execute against accounts fails with schema drift!
        with pytest.raises(AnalysisError) as exc_info:
            gw.execute("SELECT id, name FROM accounts;")

        assert exc_info.value.error_code == ErrorCode.ANALYSIS_SCHEMA_DRIFT
        adapter.disconnect()
