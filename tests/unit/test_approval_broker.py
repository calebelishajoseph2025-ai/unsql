"""Unit tests for the interactive approval broker, typed confirmations, and TrustedSession.

Tests PROMPT.md §8, D-82, INV-06, INV-07, and INV-15.
"""

from __future__ import annotations

import asyncio

import pytest

from unsql.domain.contracts import (
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalBrokerProtocol,
    ApprovalRequest,
    ApprovalResponse,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
    TrustedSessionManager,
)
from unsql.policy.evaluator import evaluate_policy
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def _mock_snapshot() -> SchemaSnapshot:
    cid = ConnectionID.generate().value
    cols = [
        TableColumn(
            name="id", data_type="INTEGER", nullable=False, default_value=None, sensitive=False
        ),
        TableColumn(
            name="secret_key", data_type="TEXT", nullable=True, default_value=None, sensitive=True
        ),
    ]
    tbl = TableMetadata(
        name="users",
        row_level_security=False,
        columns=cols,
        constraints=[TableConstraint(name="pk_users", type="primary_key", columns=["id"])],
        indexes=[TableIndex(name="pk_idx", columns=["id"], unique=True, partial=False)],
        object_fingerprint="1" * 64,
    )
    return SchemaSnapshot(
        connection_id=cid,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[tbl],
        views=[],
        triggers=[],
        routines=[],
    )


class TestApprovalBrokerLifecycle:
    """Verify approval creation, response, and time expiry (D-82)."""

    @pytest.mark.invariant("INV-07", "positive")
    def test_simple_approval_happy_path(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET secret_key = :secret_key WHERE id = :id;")
        analyzed = analyze_statement(
            stmt, parameters={"secret_key": "topsecret", "id": 1}, schema_snapshot=snap
        )
        decision = evaluate_policy(analyzed)
        broker = ApprovalBroker()

        t0 = 1000.0
        req = broker.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
            parameters={"secret_key": "topsecret", "id": 1},
            purpose="Update key",
            now=t0,
        )

        assert req.expires_at == t0 + 300.0
        assert req.required_approval_type == "simple"
        assert req.expected_confirmation_token is None

        # Mask sensitive parameter test (INV-15)
        assert req.masked_parameters["secret_key"] == "******"  # noqa: S105
        assert req.masked_parameters["id"] == 1

        # Submit approve response
        resp = ApprovalResponse(approved=True, approval_id=req.approval_id)
        rec = broker.submit_response(req, resp, now=t0 + 10.0)

        assert rec.approved is True
        assert rec.typed_token_verified is False

        # Verify approval is valid
        is_valid = broker.verify_approval(
            rec.approval_id,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            now=t0 + 20.0,
        )
        assert is_valid is True

    @pytest.mark.invariant("INV-07", "negative")
    def test_approval_expiry_fails_closed(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET secret_key = :key WHERE id = :id;")
        analyzed = analyze_statement(stmt, parameters={"key": "k", "id": 1}, schema_snapshot=snap)
        decision = evaluate_policy(analyzed)
        broker = ApprovalBroker()

        t0 = 1000.0
        req = broker.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
            now=t0,
        )

        # Submit response after 301 seconds (expired!)
        resp = ApprovalResponse(approved=True, approval_id=req.approval_id)
        with pytest.raises(PolicyError) as exc_info:
            broker.submit_response(req, resp, now=t0 + 301.0)

        assert exc_info.value.error_code == ErrorCode.POLICY_APPROVAL_EXPIRED


class TestTypedConfirmationEnforcement:
    """Verify deterministic typed confirmation checking (D-82, INV-07)."""

    @pytest.mark.invariant("INV-07", "positive")
    def test_destructive_operation_typed_confirmation_exact_match(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed)
        broker = ApprovalBroker()

        t0 = 2000.0
        req = broker.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
            now=t0,
        )

        # Destructive approval expires in 120s per D-82
        assert req.expires_at == t0 + 120.0
        assert req.required_approval_type == "typed_confirmation"
        assert req.expected_confirmation_token == "users"  # noqa: S105

        # User correctly types exact table name
        resp = ApprovalResponse(
            approved=True,
            approval_id=req.approval_id,
            typed_token="users",  # noqa: S106
        )
        rec = broker.submit_response(req, resp, now=t0 + 5.0)

        assert rec.approved is True
        assert rec.typed_token_verified is True

    @pytest.mark.invariant("INV-07", "negative")
    def test_destructive_operation_typed_confirmation_mismatch_fails_closed(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("DROP TABLE users;")
        analyzed = analyze_statement(stmt)
        decision = evaluate_policy(analyzed)
        broker = ApprovalBroker()

        t0 = 2000.0
        req = broker.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
            now=t0,
        )

        # Wrong token (typo or casing)
        resp = ApprovalResponse(
            approved=True,
            approval_id=req.approval_id,
            typed_token="Users",  # noqa: S106
        )
        with pytest.raises(PolicyError) as exc_info:
            broker.submit_response(req, resp, now=t0 + 5.0)

        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "Typed confirmation mismatch" in exc_info.value.message


class TestApprovalBindingValidation:
    """Verify approval binding to statement, parameters, connection, schema (PROMPT.md §8.3)."""

    @pytest.mark.invariant("INV-07", "negative")
    def test_material_change_invalidates_approval(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET secret_key = :k WHERE id = :id;")
        analyzed = analyze_statement(stmt, parameters={"k": "v", "id": 1}, schema_snapshot=snap)
        decision = evaluate_policy(analyzed)
        broker = ApprovalBroker()

        t0 = 3000.0
        req = broker.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
            now=t0,
        )
        resp = ApprovalResponse(approved=True, approval_id=req.approval_id)
        rec = broker.submit_response(req, resp, now=t0 + 1.0)

        # 1. Action fingerprint mismatch (different parameter digest or statement)
        assert not broker.verify_approval(
            rec.approval_id,
            action_fingerprint="f" * 64,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            now=t0 + 2.0,
        )

        # 2. Connection mismatch
        assert not broker.verify_approval(
            rec.approval_id,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id="con_00000000000000000000000000",
            schema_fingerprint=snap.schema_fingerprint,
            now=t0 + 2.0,
        )

        # 3. Schema fingerprint mismatch (schema drifted)
        assert not broker.verify_approval(
            rec.approval_id,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id=snap.connection_id,
            schema_fingerprint="s" * 64,
            now=t0 + 2.0,
        )


class TestTrustedSessionLifecyle:
    """Verify in-memory TrustedSession lifecycle and invariant 7 enforcement (D-82, INV-07)."""

    @pytest.mark.invariant("INV-07", "positive")
    def test_bounded_write_trusted_session_grant_and_consume(self) -> None:
        mgr = TrustedSessionManager(default_duration_seconds=60.0, default_uses=3)
        fp = "e" * 64
        t0 = 4000.0

        assert mgr.grant(fp, risk_class="bounded_write", now=t0) is True

        # First consume -> succeeds
        assert mgr.check_and_consume(fp, risk_class="bounded_write", now=t0 + 5.0) is True
        # Second consume -> succeeds
        assert mgr.check_and_consume(fp, risk_class="bounded_write", now=t0 + 10.0) is True
        # Third consume -> succeeds
        assert mgr.check_and_consume(fp, risk_class="bounded_write", now=t0 + 15.0) is True
        # Fourth consume -> exhausted uses!
        assert mgr.check_and_consume(fp, risk_class="bounded_write", now=t0 + 20.0) is False

    @pytest.mark.invariant("INV-07", "negative")
    def test_destructive_operation_cannot_be_granted_trusted_session(self) -> None:
        """Destructive actions cannot be covered by TrustedSession (D-82, INV-07)."""
        mgr = TrustedSessionManager()
        fp = "d" * 64

        with pytest.raises(PolicyError) as exc_info:
            mgr.grant(fp, risk_class="destructive_structural")

        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "cannot be covered by TrustedSession" in exc_info.value.message

    @pytest.mark.invariant("INV-07", "negative")
    def test_privileged_operation_cannot_be_granted_trusted_session(self) -> None:
        """Privileged actions cannot be covered by TrustedSession (D-82, INV-07)."""
        mgr = TrustedSessionManager()
        fp = "p" * 64

        with pytest.raises(PolicyError) as exc_info:
            mgr.grant(fp, risk_class="privileged")

        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED


class TestApprovalBrokerProvidersAndAsync:
    """Verify headless default deny, injectable providers, and async conformance (ROADMAP 3.7)."""

    @pytest.mark.invariant("INV-07", "positive")
    def test_headless_deny_broker_protocol_and_behavior(self) -> None:
        broker = HeadlessDenyApprovalBroker()
        assert isinstance(broker, ApprovalBrokerProtocol)

        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET secret_key = :k WHERE id = :id;")
        analyzed = analyze_statement(stmt, parameters={"k": "v", "id": 1}, schema_snapshot=snap)
        decision = evaluate_policy(analyzed)
        manager = ApprovalBroker(provider=broker)

        req = manager.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
        )

        # Synchronous request through manager delegates to HeadlessDenyApprovalBroker
        rec = manager.request_approval(req)
        assert rec.approved is False
        assert rec.typed_token_verified is False

        # Attempting to verify unapproved record fails closed
        assert not manager.verify_approval(
            rec.approval_id,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
        )

    @pytest.mark.invariant("INV-07", "positive")
    def test_headless_deny_broker_async(self) -> None:
        async def _run() -> None:
            broker = HeadlessDenyApprovalBroker()
            snap = _mock_snapshot()
            stmt = parse_statement("DROP TABLE users;")
            analyzed = analyze_statement(stmt)
            decision = evaluate_policy(analyzed)
            manager = ApprovalBroker(provider=broker)

            req = manager.create_request(
                analyzed,
                decision,
                connection_id=snap.connection_id,
                schema_fingerprint=snap.schema_fingerprint,
                raw_sql=stmt.raw_sql,
            )

            rec = await manager.request_approval_async(req)
            assert rec.approved is False

        asyncio.run(_run())

    @pytest.mark.invariant("INV-07", "positive")
    def test_injectable_broker_scripted_and_callbacks(self) -> None:
        snap = _mock_snapshot()
        stmt = parse_statement("UPDATE users SET secret_key = :k WHERE id = :id;")
        analyzed = analyze_statement(stmt, parameters={"k": "v", "id": 1}, schema_snapshot=snap)
        decision = evaluate_policy(analyzed)

        # 1. Default decision True
        injectable = InjectableApprovalBroker(default_decision=True)
        assert isinstance(injectable, ApprovalBrokerProtocol)
        manager = ApprovalBroker(provider=injectable)
        req = manager.create_request(
            analyzed,
            decision,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
            raw_sql=stmt.raw_sql,
        )
        rec = manager.request_approval(req)
        assert rec.approved is True
        assert manager.verify_approval(
            rec.approval_id,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id=snap.connection_id,
            schema_fingerprint=snap.schema_fingerprint,
        )

        # 2. Custom sync callback
        def custom_cb(r: ApprovalRequest) -> ApprovalResponse:
            assert r.approval_id == req.approval_id
            return ApprovalResponse(approved=True, approval_id=r.approval_id)

        injectable_cb = InjectableApprovalBroker(callback=custom_cb)
        manager_cb = ApprovalBroker(provider=injectable_cb)
        rec_cb = manager_cb.request_approval(req)
        assert rec_cb.approved is True

    @pytest.mark.invariant("INV-07", "positive")
    def test_injectable_broker_async_callback(self) -> None:
        async def _run() -> None:
            snap = _mock_snapshot()
            stmt = parse_statement("DROP TABLE users;")
            analyzed = analyze_statement(stmt)
            decision = evaluate_policy(analyzed)

            async def async_cb(r: ApprovalRequest) -> ApprovalResponse:
                return ApprovalResponse(
                    approved=True,
                    approval_id=r.approval_id,
                    typed_token="users",  # noqa: S106
                )

            injectable = InjectableApprovalBroker(async_callback=async_cb)
            manager = ApprovalBroker(provider=injectable)
            req = manager.create_request(
                analyzed,
                decision,
                connection_id=snap.connection_id,
                schema_fingerprint=snap.schema_fingerprint,
                raw_sql=stmt.raw_sql,
            )

            rec = await manager.request_approval_async(req)
            assert rec.approved is True
            assert rec.typed_token_verified is True

        asyncio.run(_run())
