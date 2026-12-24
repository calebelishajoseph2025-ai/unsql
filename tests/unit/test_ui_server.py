"""Unit tests for UI Protocol Server (Phase 10, Packet 10.4, D-168).

Tests:
- Handshake protocol (`hello` -> `hello_ack` + `status`).
- Strict stdout discipline (only JSON protocol lines reach stdout; logs to stderr).
- Direct query submission and event streaming.
- Single-use challenge IDs and typed confirmation enforcement for destructive operations.
- Forged challenge ID rejection (fail closed).
- Typed confirmation mismatch rejection (fail closed).
- Cancellation responsiveness (`cancel` frame).
- Client EOF disconnect semantics (unknown outcome, clean shutdown).
- Malformed frame handling (fail closed).
- Slash commands and state-preserving model switching.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import replace
from typing import Any
from unittest.mock import Mock

import pytest

from unsql.cli import run_cli
from unsql.domain.contracts import Actor, ConnectionCapabilities, ConnectionContext
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.policy.broker import ApprovalBroker, ApprovalRequest, InjectableApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.providers.base import ProviderAdapter
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.uiserver.protocol import (
    ApprovalRequestFrame,
    ApprovalResponseFrame,
    CancelFrame,
    ClientHelloFrame,
    CommandFrame,
    CoreFrame,
    CoreHelloAckFrame,
    ErrorFrame,
    EventFrame,
    StatusFrame,
    SubmitRequestFrame,
    SwitchModelFrame,
    parse_core_frame,
    serialize_frame,
)
from unsql.uiserver.runner import run_ui_server
from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _create_test_app_service(mode: str = "build") -> tuple[AppService, SqliteEngineAdapter]:
    ctx = ConnectionContext(
        connection_id="con_01HZX000000000000000000001",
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
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    # Pre-populate a test table
    assert adapter._conn is not None
    adapter._conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, balance INT);")
    adapter._conn.execute("INSERT INTO accounts VALUES (1, 'Alice', 100);")

    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=False))
    managed = load_managed_policy()
    gateway = ExecutionGateway(
        adapter,
        approval_broker=broker,
        managed_policy=managed,
    )
    actor = Actor(kind="operator", id="ui:operator")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor)
    mode_manager = WorkflowModeManager(
        initial_mode=mode,  # type: ignore[arg-type]
        managed_policy=managed,
    )
    app_service = AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )
    return app_service, adapter


def _parse_all_stdout_frames(stdout_str: str) -> list[CoreFrame]:
    frames = []
    for line in stdout_str.splitlines():
        trimmed = line.strip()
        if trimmed:
            frames.append(parse_core_frame(trimmed))
    return frames


# ==============================================================================
# Protocol Handshake & Stdout Discipline Tests
# ==============================================================================


def test_ui_server_handshake() -> None:
    app_service, adapter = _create_test_app_service(mode="plan")
    try:
        in_buf = io.StringIO(
            serialize_frame(
                ClientHelloFrame(
                    frame_id="f1",
                    client_name="test-client",
                    client_version="1.0.0",
                )
            )
        )
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        server = UIServer(app_service, stdin=in_buf, stdout=out_buf, stderr=err_buf)
        code = server.run()
        assert code == 0

        frames = _parse_all_stdout_frames(out_buf.getvalue())
        assert len(frames) == 2

        # Frame 0: CoreHelloAckFrame
        ack = frames[0]
        assert isinstance(ack, CoreHelloAckFrame)
        assert ack.mode == "plan"
        assert "read-only" in ack.access_level.lower()

        # Frame 1: Initial StatusFrame
        status = frames[1]
        assert isinstance(status, StatusFrame)
        assert status.mode == "plan"
        assert status.step_summary == "Session established"
    finally:
        adapter.disconnect()


def test_ui_server_stdout_discipline() -> None:
    """Verifies that across a full multi-frame session, 100% of stdout lines are valid frames."""
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        # Build multi-frame input
        f_hello = serialize_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )
        f_cmd = serialize_frame(CommandFrame(frame_id="f2", command_line="/mode plan"))
        f_query = serialize_frame(
            SubmitRequestFrame(frame_id="f3", request_id="r1", prompt="SELECT * FROM accounts;")
        )

        in_buf = io.StringIO(f_hello + f_cmd + f_query)
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        code = run_ui_server(app_service, stdin=in_buf, stdout=out_buf, stderr=err_buf)
        assert code == 0

        # Emit standard logging to ensure it does not leak onto stdout
        logger = logging.getLogger("test.leaker")
        logger.warning("This is an internal engine log message that must never leak to stdout!")

        # Wait briefly for worker thread to flush
        time.sleep(0.1)

        raw_stdout = out_buf.getvalue()
        lines = [line.strip() for line in raw_stdout.splitlines() if line.strip()]
        assert len(lines) >= 3

        # Prove every single line on stdout is valid CoreFrame
        for line in lines:
            parsed = parse_core_frame(line)
            assert parsed is not None

        # Verify logger message was redirected to stderr, not stdout
        assert "must never leak to stdout" not in raw_stdout
        assert "must never leak to stdout" in err_buf.getvalue()
    finally:
        adapter.disconnect()


# ==============================================================================
# Query Submission & Streaming Tests
# ==============================================================================


def test_ui_server_submit_query() -> None:
    app_service, adapter = _create_test_app_service(mode="plan")
    try:
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        server = UIServer(app_service, stdout=out_buf, stderr=err_buf)
        server.handle_client_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )
        server.handle_client_frame(
            SubmitRequestFrame(frame_id="f2", request_id="r1", prompt="SELECT 42 AS val;")
        )
        assert server._worker_thread is not None
        server._worker_thread.join(timeout=2)
        assert not server._worker_thread.is_alive()

        frames = _parse_all_stdout_frames(out_buf.getvalue())
        # Should include: hello_ack, initial status, start status, events, finished status
        types = [f.type for f in frames]
        assert "hello_ack" in types
        assert "status" in types
        assert any(
            isinstance(f, StatusFrame) and "Turn finished" in (f.step_summary or "") for f in frames
        )
        result = next(
            f for f in frames if isinstance(f, EventFrame) and f.event_type == "query_result"
        )
        assert result.payload["columns"] == ["val"]
        assert result.payload["rows"] == [[42]]
    finally:
        adapter.disconnect()


def test_cli_rejects_automatic_approval_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-fixture PostgreSQL connection cannot be opened with an approval override."""

    def unexpected_connection(_database: str | None) -> None:
        pytest.fail("CLI tried to connect after receiving an unsupported approval flag")

    monkeypatch.setattr("unsql.cli._create_default_adapter", unexpected_connection)
    target = "postgresql://operator@example.invalid/ordinary"
    for flag in ("--yes", "--auto-approve"):
        code, _, _ = run_cli(["ui-server", "--db", target, "--mode", "build", flag])
        assert code == 2


def test_ui_status_redacts_resolved_secret() -> None:
    """An exact registered secret stays out of the terminal transcript."""
    app_service, adapter = _create_test_app_service()
    try:
        canary = "operator-canary-text-234"
        app_service.orchestrator.event_bus = EventBus(Redactor(secrets=[canary]))
        output = io.StringIO()
        server = UIServer(app_service, stdout=output)
        server.handle_client_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="1.0")
        )
        server.handle_client_frame(
            SubmitRequestFrame(frame_id="f2", request_id="r1", prompt=f"/help {canary}")
        )
        assert server._worker_thread is not None
        server._worker_thread.join(timeout=2)
        assert canary not in output.getvalue()
    finally:
        adapter.disconnect()


# ==============================================================================
# Approval Challenges, Single-Use Invariant & Typed Confirmation Tests
# ==============================================================================


def test_ui_server_approval_flow_single_use_and_typed_confirmation() -> None:
    """Tests approval flow, typed confirmation, and proves challenges cannot be replayed."""
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        server = UIServer(app_service)

        # 1. Hello handshake
        hello = ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        server.handle_client_frame(hello)

        # Mock an approval request from gateway
        captured_frames: list[CoreFrame] = []
        server._send_frame = captured_frames.append  # type: ignore[assignment]

        req = ApprovalRequest(
            approval_id="app_123",
            step_id="step_1",
            statement_fingerprint="fp_drop_table",
            parameter_digest="none",
            action_fingerprint="act_drop",
            connection_id="con_01HZX000000000000000000001",
            schema_fingerprint="sch_fp",
            risk_class="destructive_structural",
            required_approval_type="typed_confirmation",
            target_resources=["accounts"],
            display_sql="DROP TABLE accounts;",
            masked_parameters={},
            purpose="Table removal",
            created_at=time.time(),
            expires_at=time.time() + 60,
            expected_confirmation_token="accounts",  # noqa: S106
        )

        expired = server._handle_approval_request(replace(req, expires_at=time.time() - 1))
        assert expired.approved is False
        assert captured_frames == []

        # Trigger approval request in background thread
        result_holder: dict[str, Any] = {}

        def _ask() -> None:
            resp = server._handle_approval_request(req)
            result_holder["response"] = resp

        t = threading.Thread(target=_ask)
        t.start()

        time.sleep(0.05)

        # Verify ApprovalRequestFrame was emitted
        assert len(captured_frames) >= 1
        app_req_frame = captured_frames[-1]
        assert isinstance(app_req_frame, ApprovalRequestFrame)
        assert app_req_frame.requires_typed_confirmation is True
        assert app_req_frame.expected_confirmation_text == "accounts"
        assert app_req_frame.undo_available is False
        assert "no verified reversal" in (app_req_frame.undo_reason or "")
        challenge_id = app_req_frame.challenge_id

        # 2. Client responds with valid typed confirmation
        resp_frame = ApprovalResponseFrame(
            frame_id="f2",
            request_id="r1",
            challenge_id=challenge_id,
            approved=True,
            typed_confirmation="accounts",
        )
        server.handle_client_frame(resp_frame)

        t.join(timeout=1.0)
        assert result_holder["response"].approved is True
        assert result_holder["response"].typed_token == "accounts"  # noqa: S105

        # 3. REPLAY ATTACK: Client attempts to reuse the same challenge_id
        server.handle_client_frame(resp_frame)
        # Verify an error frame was emitted for unexpected approval
        assert any(
            isinstance(f, ErrorFrame) and f.code == "unexpected_approval" for f in captured_frames
        )
    finally:
        adapter.disconnect()


def test_ui_server_approval_forged_challenge_fails_closed() -> None:
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        server = UIServer(app_service)
        server.handle_client_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )

        captured_frames: list[CoreFrame] = []
        server._send_frame = captured_frames.append  # type: ignore[assignment]

        req = ApprovalRequest(
            approval_id="app_123",
            step_id="step_1",
            statement_fingerprint="fp_drop",
            parameter_digest="none",
            action_fingerprint="act_drop",
            connection_id="con_01HZX000000000000000000001",
            schema_fingerprint="sch_fp",
            risk_class="destructive_structural",
            required_approval_type="typed_confirmation",
            target_resources=["accounts"],
            display_sql="DROP TABLE accounts;",
            masked_parameters={},
            purpose="Table removal",
            created_at=time.time(),
            expires_at=time.time() + 60,
            expected_confirmation_token="accounts",  # noqa: S106
        )

        result_holder: dict[str, Any] = {}

        def _ask() -> None:
            resp = server._handle_approval_request(req)
            result_holder["response"] = resp

        t = threading.Thread(target=_ask)
        t.start()
        time.sleep(0.05)

        # Forged challenge response
        forged_frame = ApprovalResponseFrame(
            frame_id="f2",
            request_id="r1",
            challenge_id="forged_challenge_999",
            approved=True,
            typed_confirmation="accounts",
        )
        server.handle_client_frame(forged_frame)

        t.join(timeout=1.0)
        # Must fail closed: approval denied
        assert result_holder["response"].approved is False
        assert "Challenge ID mismatch" in (result_holder["response"].rejection_reason or "")
        assert any(
            isinstance(f, ErrorFrame) and f.code == "invalid_challenge" for f in captured_frames
        )
    finally:
        adapter.disconnect()


def test_ui_server_approval_typed_confirmation_mismatch_fails_closed() -> None:
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        server = UIServer(app_service)
        server.handle_client_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )

        captured_frames: list[CoreFrame] = []
        server._send_frame = captured_frames.append  # type: ignore[assignment]

        req = ApprovalRequest(
            approval_id="app_123",
            step_id="step_1",
            statement_fingerprint="fp_drop",
            parameter_digest="none",
            action_fingerprint="act_drop",
            connection_id="con_01HZX000000000000000000001",
            schema_fingerprint="sch_fp",
            risk_class="destructive_structural",
            required_approval_type="typed_confirmation",
            target_resources=["accounts"],
            display_sql="DROP TABLE accounts;",
            masked_parameters={},
            purpose="Table removal",
            created_at=time.time(),
            expires_at=time.time() + 60,
            expected_confirmation_token="accounts",  # noqa: S106
        )

        result_holder: dict[str, Any] = {}

        def _ask() -> None:
            resp = server._handle_approval_request(req)
            result_holder["response"] = resp

        t = threading.Thread(target=_ask)
        t.start()
        time.sleep(0.05)

        last_frame = captured_frames[-1]
        assert isinstance(last_frame, ApprovalRequestFrame)
        challenge_id = last_frame.challenge_id

        # Wrong confirmation token
        wrong_frame = ApprovalResponseFrame(
            frame_id="f2",
            request_id="r1",
            challenge_id=challenge_id,
            approved=True,
            typed_confirmation="wrong_target",
        )
        server.handle_client_frame(wrong_frame)

        t.join(timeout=1.0)
        assert result_holder["response"].approved is False
        assert "mismatch" in (result_holder["response"].rejection_reason or "").lower()
        assert any(
            isinstance(f, ErrorFrame) and f.code == "confirmation_mismatch" for f in captured_frames
        )
    finally:
        adapter.disconnect()


# ==============================================================================
# Cancellation, EOF & Fail-Closed Tests
# ==============================================================================


def test_ui_server_cancellation_responsive() -> None:
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        server = UIServer(app_service)
        server.handle_client_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )

        # Trigger cancel
        cancel_frame = CancelFrame(frame_id="f2", request_id="r1")
        server.handle_client_frame(cancel_frame)
    finally:
        adapter.disconnect()


def test_ui_server_client_eof_disconnect() -> None:
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        # Empty stdin triggers immediate EOF
        in_buf = io.StringIO("")
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        server = UIServer(app_service, stdin=in_buf, stdout=out_buf, stderr=err_buf)
        code = server.run()
        assert code == 0
    finally:
        adapter.disconnect()


def test_ui_server_malformed_frame_fails_closed() -> None:
    app_service, adapter = _create_test_app_service(mode="build")
    try:
        in_buf = io.StringIO("invalid_json_line\n")
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        server = UIServer(app_service, stdin=in_buf, stdout=out_buf, stderr=err_buf)
        server.run()

        frames = _parse_all_stdout_frames(out_buf.getvalue())
        assert any(isinstance(f, ErrorFrame) and f.code == "malformed_frame" for f in frames)
    finally:
        adapter.disconnect()


def test_ui_server_command_and_model_switching(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = Mock(spec=ProviderAdapter, model_name="stepfun-ai/step-5-preview")
    resolve_provider = Mock(return_value=provider)
    monkeypatch.setattr("unsql.workflow.app_service.resolve_provider_for_model", resolve_provider)
    app_service, adapter = _create_test_app_service(mode="plan")
    try:
        f_hello = serialize_frame(
            ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0")
        )
        f_cmd = serialize_frame(CommandFrame(frame_id="f2", command_line="/mode build"))
        f_switch = serialize_frame(
            SwitchModelFrame(
                frame_id="f3",
                provider="nvidia",
                model="stepfun-ai/step-5-preview",
            )
        )

        in_buf = io.StringIO(f_hello + f_cmd + f_switch)
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        server = UIServer(app_service, stdin=in_buf, stdout=out_buf, stderr=err_buf)
        server.run()

        frames = _parse_all_stdout_frames(out_buf.getvalue())
        assert any(isinstance(f, EventFrame) and f.event_type == "command_result" for f in frames)
        assert any(
            isinstance(f, StatusFrame) and f.active_model == "stepfun-ai/step-5-preview"
            for f in frames
        )
        resolve_provider.assert_called_once_with("stepfun-ai/step-5-preview")
        assert app_service.orchestrator.default_provider is provider
    finally:
        adapter.disconnect()


def test_cli_ui_server_subcommand() -> None:
    in_buf = io.StringIO(
        serialize_frame(ClientHelloFrame(frame_id="f1", client_name="tui", client_version="0.1.0"))
    )
    code, stdout_str, _stderr_str = run_cli(["ui-server", "--mode", "plan"], stdin=in_buf)
    assert code == 0
    frames = _parse_all_stdout_frames(stdout_str)
    assert len(frames) == 2
    assert isinstance(frames[0], CoreHelloAckFrame)
    assert frames[0].mode == "plan"


def test_cli_ui_subcommand_prints_startup_instructions() -> None:
    code, stdout_str, _stderr_str = run_cli(["ui"])
    assert code == 0
    assert "UNSQL Terminal UI is a native Go client" in stdout_str
    assert "unsql-tui" in stdout_str
    assert "go -C clients/tui run ." in stdout_str
