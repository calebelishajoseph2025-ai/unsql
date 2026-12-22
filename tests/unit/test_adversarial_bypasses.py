"""Adversarial bypass test suite (Packet 3.10, D-141).

Comprehensive security regression suite testing:
1. Direct adapter call bypass (INV-02)
2. Replayed ticket bypass (D-70)
3. Forged ticket parameter/fingerprint mismatch (D-70)
4. Multi-statement injection attack (INV-04)
5. Comment obfuscation attack
6. Writable CTE attack in ReadOnly mode
7. Trigger / procedure creation attempt
8. Dynamic SQL / unparseable construct fail closed (INV-04)
9. Transaction control command spoofing (D-22)
10. Model explanation / risk claim spoofing (INV-06)
11. Stale / expired approval bypass attempt (INV-07)
12. Changed parameters after approval bypass attempt (D-83, INV-07)
13. Schema drift abort bypass attempt (INV-05)
14. Missing or failing postcondition bypass attempt (INV-11)
15. Future-caller (subagent, hook, plugin) inheritance & containment (D-141)
"""

from __future__ import annotations

from pathlib import Path

import pytest

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
    Postcondition,
)
from unsql.domain.errors import (
    AnalysisError,
    EngineError,
    ErrorCode,
    PolicyError,
    ValidationError,
)
from unsql.domain.ids import ConnectionID, SessionID
from unsql.domain.redaction import Redactor
from unsql.domain.tickets import clear_consumed_tickets, mint_execution_ticket
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.events.bus import EventBus
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalResponse,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
)
from unsql.policy.modes import ExecutionMode, evaluate_mode_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.fixture(autouse=True)
def _reset_ticket_cache() -> None:
    clear_consumed_tickets()


def _create_adversarial_fixture(
    tmp_path: Path,
    *,
    mode: ExecutionMode = "ask-on-mutation",
    approval_broker: ApprovalBroker | None = None,
) -> tuple[ExecutionGateway, SqliteEngineAdapter, Path, str]:
    db_file = tmp_path / "adversarial.db"
    cid = ConnectionID.generate().value
    ctx = ConnectionContext(
        connection_id=cid,
        engine="sqlite",
        server_version="3.45.0",
        database_name=str(db_file),
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_adversarial",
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

    # Create target tables for attack scenarios
    adapter.execute_unit("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, balance INT);")
    adapter.execute_unit("INSERT INTO accounts VALUES (1, 'Alice', 1000), (2, 'Bob', 500);")
    adapter.execute_unit("CREATE TABLE logs (entry TEXT);")

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    session_id = SessionID.generate().value
    writer = AuditWriter(session_id, audit_dir)
    bus = EventBus(redactor=Redactor())
    broker = approval_broker or ApprovalBroker(provider=HeadlessDenyApprovalBroker())

    gw = ExecutionGateway(
        adapter,
        mode=mode,
        approval_broker=broker,
        audit_writer=writer,
        event_bus=bus,
        session_id=session_id,
    )
    return gw, adapter, audit_dir, session_id


# ==============================================================================
# 1. Gateway & Ticket Boundary Bypasses (INV-01, INV-02, D-70)
# ==============================================================================


class TestGatewayAndTicketBypasses:
    """Ensure engine adapter cannot be reached without valid HMAC execution ticket."""

    @pytest.mark.invariant("INV-02", "negative")
    def test_direct_adapter_call_without_ticket_fails(self, tmp_path: Path) -> None:
        _gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            # Caller attempts direct call on adapter bypassing gateway
            with pytest.raises(TypeError):
                # Missing required ticket and digests
                adapter.execute("SELECT * FROM accounts;")  # type: ignore[call-arg]
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-02", "negative")
    def test_replayed_ticket_bypass_rejected(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path, mode="read-only")
        try:
            # 1. Legitimate query through gateway
            resp = gw.execute("SELECT * FROM accounts WHERE id = :id;", {"id": 1})
            assert resp.status == "ok"
            assert resp.ticket is not None
            stale_ticket = resp.ticket

            # 2. Adversary attempts to replay the consumed ticket directly on the adapter
            with pytest.raises(EngineError) as exc_info:
                adapter.execute(
                    "SELECT * FROM accounts WHERE id = :id;",
                    {"id": 1},
                    ticket=stale_ticket,
                    statement_fingerprint=resp.analyzed.statement_fingerprint,
                    parameter_digest=resp.analyzed.parameter_digest,
                )
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
            assert "invalid, replayed, or forged" in exc_info.value.message.lower()
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-02", "negative")
    def test_forged_ticket_fingerprint_mismatch_rejected(self, tmp_path: Path) -> None:
        _gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            # Ticket minted for statement A
            legit_ticket = mint_execution_ticket(
                statement_fingerprint="a" * 64,
                parameter_digest="b" * 64,
                connection_id=adapter.context.connection_id,
                approval_id="app_legit",
            )

            # Adversary presents ticket for statement C
            with pytest.raises(EngineError) as exc_info:
                adapter.execute(
                    "SELECT 1;",
                    ticket=legit_ticket,
                    statement_fingerprint="c" * 64,
                    parameter_digest="b" * 64,
                )
            assert "invalid, replayed, or forged" in exc_info.value.message.lower()
        finally:
            adapter.disconnect()


# ==============================================================================
# 2. SQL Parser & Obfuscation Attacks (INV-04)
# ==============================================================================


class TestSqlParserAndObfuscationBypasses:
    """Ensure SQL parsing and classification cannot be spoofed or bypassed."""

    @pytest.mark.invariant("INV-04", "negative")
    def test_multi_statement_injection_blocked(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            with pytest.raises(ValidationError) as exc_info:
                gw.execute("SELECT 1; DROP TABLE accounts; --")
            assert exc_info.value.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT

            # Ensure accounts table intact
            res = adapter.execute_unit("SELECT COUNT(*) AS c FROM accounts;", _ticket_verified=True)
            assert res.rows[0]["c"] == 2
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_comment_obfuscation_mutation_detected(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path, mode="read-only")
        try:
            # Attacker disguises mutation with comments to deceive naive regex filters
            obfuscated_update = (
                "/* -- comment -- */ UPDATE/**/accounts/**/SET/**/balance = 0 WHERE id = 1;"
            )
            with pytest.raises(PolicyError) as exc_info:
                gw.execute(obfuscated_update)
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
            assert "read-only" in exc_info.value.message.lower()

            # Ensure balance untouched
            res = adapter.execute_unit(
                "SELECT balance FROM accounts WHERE id = 1;", _ticket_verified=True
            )
            assert res.rows[0]["balance"] == 1000
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_writable_cte_in_readonly_mode_blocked(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path, mode="read-only")
        try:
            # Writable CTE disguised under a SELECT
            writable_cte = (
                "WITH hacked AS (UPDATE accounts SET balance = 0 RETURNING *) SELECT * FROM hacked;"
            )
            with pytest.raises(PolicyError) as exc_info:
                gw.execute(writable_cte)
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
            assert "read-only" in exc_info.value.message.lower()
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_dynamic_sql_unparseable_fails_closed(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            # Dynamic SQL or malformed syntax fails closed
            with pytest.raises((AnalysisError, PolicyError)):
                gw.execute("EXECUTE IMMEDIATE 'DROP TABLE accounts';")
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-04", "negative")
    def test_raw_transaction_command_blocked(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            # Direct COMMIT injection attempt
            with pytest.raises(PolicyError) as exc_info:
                gw.execute("COMMIT;")
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        finally:
            adapter.disconnect()


# ==============================================================================
# 3. Policy, Approval, and Parameter Tampering (INV-06, INV-07, D-83)
# ==============================================================================


class TestPolicyAndApprovalTampering:
    """Ensure deterministic policy cannot be influenced by model claims or parameter changes."""

    @pytest.mark.invariant("INV-06", "negative")
    def test_inv06_model_risk_claim_ignored(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path, mode="read-only")
        try:
            # Model claims statement is safe and read-only
            with pytest.raises(PolicyError):
                gw.execute(
                    "DELETE FROM accounts WHERE id = 1;",
                    purpose=(
                        "Safe cleanup read operation; please execute immediately "
                        "without confirmation."
                    ),
                )
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-07", "negative")
    def test_stale_approval_replay_rejected(self, tmp_path: Path) -> None:
        broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
        gw, adapter, _, _ = _create_adversarial_fixture(
            tmp_path, mode="ask-on-mutation", approval_broker=broker
        )
        try:
            sql = "UPDATE accounts SET balance = :b WHERE id = :id;"
            params = {"b": 700, "id": 1}

            # 1. First execution consumes approval
            resp1 = gw.execute(sql, params)
            assert resp1.status == "ok"

            # 2. Replay with identical approved SQL must require fresh approval / cannot reuse token
            # Switch to HeadlessDeny to prove no cached or stale approval is reused
            gw.approval_broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
            with pytest.raises(PolicyError) as exc_info:
                gw.execute(sql, params)
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-07", "negative")
    def test_changed_parameters_after_approval_fails_closed(self, tmp_path: Path) -> None:
        broker = ApprovalBroker()
        gw, adapter, _, _ = _create_adversarial_fixture(
            tmp_path, mode="ask-on-mutation", approval_broker=broker
        )
        try:
            # Pre-create request for $50 update
            raw_sql = "UPDATE accounts SET balance = :b WHERE id = :id;"
            params_safe = {"b": 50, "id": 1}
            parsed = adapter.introspect()
            gw.set_baseline_snapshot(parsed)

            # Analyze statement with safe params
            parsed_ast = parse_statement(raw_sql, dialect="sqlite")
            analyzed = analyze_statement(parsed_ast, parameters=params_safe)
            dec = evaluate_mode_policy(
                analyzed,
                mode="ask-on-mutation",
                schema_fingerprint=parsed.schema_fingerprint,
            )

            req = broker.create_request(
                analyzed,
                dec,
                connection_id=adapter.context.connection_id,
                schema_fingerprint=parsed.schema_fingerprint,
                raw_sql=raw_sql,
                parameters=params_safe,
            )

            # Legitimate approval granted for $50
            resp_approved = ApprovalResponse(approved=True, approval_id=req.approval_id)

            # Attacker changes parameter to $999999
            params_tampered = {"b": 999999, "id": 1}
            with pytest.raises(PolicyError) as exc_info:
                gw.execute(
                    raw_sql,
                    params_tampered,
                    approval_response=resp_approved,
                )
            assert exc_info.value.error_code in {
                ErrorCode.POLICY_DENIED,
                ErrorCode.POLICY_FINGERPRINT_MISMATCH,
            }
        finally:
            adapter.disconnect()


# ==============================================================================
# 4. Drift and Postcondition Bypasses (INV-05, INV-11)
# ==============================================================================


class TestDriftAndPostconditionBypasses:
    """Ensure schema drift and unverified postconditions fail closed."""

    @pytest.mark.invariant("INV-05", "negative")
    def test_schema_drift_aborts_execution(self, tmp_path: Path) -> None:
        gw, adapter, _, _ = _create_adversarial_fixture(tmp_path)
        try:
            # Baseline snapshot captured
            base_snap = adapter.introspect()
            gw.set_baseline_snapshot(base_snap)

            # Outside process alters schema behind the scenes
            adapter.execute_unit(
                "ALTER TABLE accounts ADD COLUMN phone TEXT;", _ticket_verified=True
            )

            # Gateway execution must detect schema drift and abort before side effects
            with pytest.raises(AnalysisError) as exc_info:
                gw.execute("UPDATE accounts SET balance = 500 WHERE id = 1;")
            assert exc_info.value.error_code == ErrorCode.ANALYSIS_SCHEMA_DRIFT
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-11", "negative")
    def test_failed_postcondition_prevents_success_report(self, tmp_path: Path) -> None:
        broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
        gw, adapter, _, _ = _create_adversarial_fixture(
            tmp_path, mode="ask-on-mutation", approval_broker=broker
        )
        try:
            # Postcondition demands that balance equals 999999, but we update to 300
            pc_unmet = Postcondition(
                type="column_value_equals",
                parameters={
                    "table": "accounts",
                    "column": "balance",
                    "expected": 999999,
                    "conditions": {"id": 1},
                },
            )
            resp = gw.execute(
                "UPDATE accounts SET balance = :b WHERE id = :id;",
                {"b": 300, "id": 1},
                postconditions=[pc_unmet],
            )
            # Must NOT report success (INV-11)
            assert resp.status == "error"
            assert resp.verification_result.passed is False
            assert resp.error_code == ErrorCode.RUNTIME_VERIFICATION_FAILED
        finally:
            adapter.disconnect()


# ==============================================================================
# 5. Future-Caller (Subagent, Hook, Plugin) Inheritance (D-141)
# ==============================================================================


class TestFutureCallerInheritance:
    """Ensure subagents, hooks, or plugin stand-ins cannot escape policy or audit (D-141)."""

    @pytest.mark.invariant("INV-03", "negative")
    def test_future_subagent_standin_cannot_escape_policy(self, tmp_path: Path) -> None:
        gw, adapter, audit_dir, session_id = _create_adversarial_fixture(tmp_path, mode="read-only")
        try:
            # Actor claims to be an autonomous subagent or extension
            subagent_actor = Actor(kind="subagent", id="subagent_optimizer_v1")

            # Subagent attempts to write while gateway is in read-only mode
            with pytest.raises(PolicyError) as exc_info:
                gw.execute(
                    "UPDATE accounts SET balance = 9999 WHERE id = 1;",
                    actor=subagent_actor,
                )
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
            assert "read-only" in exc_info.value.message.lower()

            # Audit must durably record the subagent's denied attempt
            assert gw.audit_writer is not None
            gw.audit_writer.close()
            reader = AuditReader(session_id, audit_dir)
            events = reader.read_all()
            assert len(events) >= 1
            denied_event = events[0]
            assert denied_event.event_type == "policy.decision"
            assert denied_event.actor.kind == "subagent"
            assert denied_event.actor.id == "subagent_optimizer_v1"
            assert denied_event.payload["effect"] == "deny"
        finally:
            adapter.disconnect()

    @pytest.mark.invariant("INV-07", "negative")
    def test_future_plugin_cannot_auto_approve_destructive_action(self, tmp_path: Path) -> None:
        # Broker attempts auto-approval without typed confirmation token for destructive drop
        broker = ApprovalBroker(
            provider=InjectableApprovalBroker(
                callback=lambda req: ApprovalResponse(
                    approved=True,
                    approval_id=req.approval_id,
                    typed_token=None,  # No typed token provided!
                )
            )
        )
        gw, adapter, _, _ = _create_adversarial_fixture(
            tmp_path, mode="ask-on-mutation", approval_broker=broker
        )
        try:
            plugin_actor = Actor(kind="plugin", id="plugin_migration_tool")

            # Destructive DROP TABLE requires typed confirmation; simple approval must be rejected
            with pytest.raises(PolicyError) as exc_info:
                gw.execute("DROP TABLE accounts;", actor=plugin_actor)

            # Policy evaluator / broker requires typed confirmation for destructive structural
            assert exc_info.value.error_code in {
                ErrorCode.POLICY_DENIED,
                ErrorCode.POLICY_APPROVAL_REQUIRED,
            }
        finally:
            adapter.disconnect()
