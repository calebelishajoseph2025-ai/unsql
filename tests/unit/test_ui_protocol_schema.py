"""Unit tests for UI Protocol Frame Contracts and Encodings (Packet 10.3, D-168).

Tests:
- Serialization and deserialization for all client and core frames.
- Rejection of frames exceeding 1 MiB limit.
- Rejection of malformed JSON, invalid UTF-8, missing fields, and extra fields.
- Rejection of unsupported schema versions.
- Conformance against generated JSON Schemas.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema  # type: ignore[import-untyped]
import pytest

from unsql.uiserver.protocol import (
    MAX_FRAME_SIZE,
    ApprovalRequestFrame,
    ApprovalResponseFrame,
    CancelFrame,
    ClarificationRequestFrame,
    ClarificationResponseFrame,
    ClientHelloFrame,
    CommandFrame,
    CoreHelloAckFrame,
    ErrorFrame,
    EventFrame,
    FrameTooLargeError,
    MalformedFrameError,
    StatusFrame,
    SubmitRequestFrame,
    SwitchConnectionFrame,
    SwitchModelFrame,
    UnsupportedVersionError,
    parse_client_frame,
    parse_core_frame,
    serialize_frame,
)

SCHEMA_DIR = Path("docs/contracts/schemas/ui_protocol")


def _load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / f"{name}.json"
    with open(path, encoding="utf-8") as f:
        data: Any = json.load(f)
        assert isinstance(data, dict)
        return data


# ==============================================================================
# Client Frame Round-trip & Schema Conformance Tests
# ==============================================================================


def test_client_hello_frame_roundtrip() -> None:
    frame = ClientHelloFrame(
        frame_id="frame-001",
        client_name="unsql-tui",
        client_version="0.1.0",
    )
    serialized = serialize_frame(frame)
    assert serialized.endswith("\n")
    assert not serialized[:-1].endswith("\n")

    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ClientHelloFrame)
    assert parsed.type == "hello"

    schema = _load_schema("client_hello")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_submit_request_frame_roundtrip() -> None:
    frame = SubmitRequestFrame(
        frame_id="frame-002",
        request_id="req-123",
        prompt="Show tables with more than 100 rows",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, SubmitRequestFrame)

    schema = _load_schema("submit_request")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_approval_response_frame_roundtrip() -> None:
    frame = ApprovalResponseFrame(
        frame_id="frame-003",
        request_id="req-123",
        challenge_id="ch-999",
        approved=True,
        typed_confirmation="DROP TABLE legacy_users",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ApprovalResponseFrame)
    assert parsed.approved is True
    assert parsed.typed_confirmation == "DROP TABLE legacy_users"

    schema = _load_schema("approval_response")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_clarification_response_frame_roundtrip() -> None:
    frame = ClarificationResponseFrame(
        frame_id="frame-004",
        request_id="req-123",
        question_id="q-456",
        answer="Include archived records",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ClarificationResponseFrame)

    schema = _load_schema("clarification_response")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_cancel_frame_roundtrip() -> None:
    frame = CancelFrame(
        frame_id="frame-005",
        request_id="req-123",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, CancelFrame)

    schema = _load_schema("cancel")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_command_frame_roundtrip() -> None:
    frame = CommandFrame(
        frame_id="frame-006",
        command_line="/undo",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, CommandFrame)

    schema = _load_schema("command")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_switch_model_frame_roundtrip() -> None:
    frame = SwitchModelFrame(
        frame_id="frame-007",
        provider="nvidia",
        model="nvidia/nemotron-3-ultra-550b-a55b",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, SwitchModelFrame)

    schema = _load_schema("switch_model")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_switch_connection_frame_roundtrip() -> None:
    frame = SwitchConnectionFrame(
        frame_id="frame-008",
        connection_id="pg_prod",
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, SwitchConnectionFrame)

    schema = _load_schema("switch_connection")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


# ==============================================================================
# Core Frame Round-trip & Schema Conformance Tests
# ==============================================================================


def test_core_hello_ack_frame_roundtrip() -> None:
    frame = CoreHelloAckFrame(
        frame_id="frame-c01",
        server_version="0.1.0",
        session_id="sess-001",
        connection_id="sqlite_main",
        database_name="main.db",
        mode="plan",
        access_level="unrestricted",
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, CoreHelloAckFrame)

    schema = _load_schema("core_hello_ack")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_event_frame_roundtrip() -> None:
    frame = EventFrame(
        frame_id="frame-c02",
        event_type="sql_executed",
        payload={
            "fingerprint": "fp-123",
            "duration_ms": 42,
            "rows_affected": 5,
        },
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, EventFrame)
    assert parsed.payload["rows_affected"] == 5

    schema = _load_schema("event")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_approval_request_frame_roundtrip() -> None:
    frame = ApprovalRequestFrame(
        frame_id="frame-c03",
        challenge_id="01JCA0ABCDEF1234567890XYZ",
        turn_id="turn-01",
        step_id="step-01",
        statement_fingerprint="fp-456",
        statement_sql="DROP TABLE test_users",
        risk_class="destructive",
        targets=["test_users"],
        masked_parameters={},
        undo_available=False,
        undo_reason="DDL statements cannot be automatically rolled back",
        verification_plan="Check table absence in sqlite_master",
        requires_typed_confirmation=True,
        expected_confirmation_text="test_users",
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ApprovalRequestFrame)
    assert parsed.requires_typed_confirmation is True
    assert parsed.expected_confirmation_text == "test_users"

    schema = _load_schema("approval_request")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_clarification_request_frame_roundtrip() -> None:
    frame = ClarificationRequestFrame(
        frame_id="frame-c04",
        question_id="q-001",
        turn_id="turn-01",
        question_text="Which table would you like to inspect?",
        options=["users", "orders", "audit_log"],
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ClarificationRequestFrame)
    assert parsed.options == ["users", "orders", "audit_log"]

    schema = _load_schema("clarification_request")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_status_frame_roundtrip() -> None:
    frame = StatusFrame(
        frame_id="frame-c05",
        mode="act",
        access_level="guarded",
        connection_id="pg_dw",
        database_name="warehouse",
        active_model="nvidia/nemotron-3-ultra-550b-a55b",
        active_turn_id="turn-99",
        step_summary="Executing query 2 of 4",
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, StatusFrame)

    schema = _load_schema("status")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


def test_error_frame_roundtrip() -> None:
    frame = ErrorFrame(
        frame_id="frame-c06",
        code="database_disconnected",
        message="PostgreSQL connection lost during execution",
        recoverable=False,
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame
    assert isinstance(parsed, ErrorFrame)
    assert parsed.recoverable is False

    schema = _load_schema("error")
    jsonschema.validate(instance=json.loads(serialized), schema=schema)


# ==============================================================================
# Security Invariants & Fail-Closed Tests (INV-04, D-168)
# ==============================================================================


def test_frame_size_limit_exceeded() -> None:
    large_payload = "a" * (MAX_FRAME_SIZE + 1)
    line = (
        '{"schema_version":"1.0","frame_id":"f1","type":"command",'
        f'"command_line":"{large_payload}"}}\n'
    )
    with pytest.raises(FrameTooLargeError) as exc_info:
        parse_client_frame(line)
    assert "exceeds maximum allowed" in str(exc_info.value)

    with pytest.raises(FrameTooLargeError):
        parse_core_frame(line)


def test_malformed_json_fails_closed() -> None:
    invalid_line = '{"schema_version": "1.0", "frame_id": "f1", unquoted: 123}\n'
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame(invalid_line)
    assert "Invalid JSON" in str(exc_info.value)


def test_invalid_utf8_fails_closed() -> None:
    bad_bytes = b"\xff\xfe\xfd\n"
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame(bad_bytes)
    assert "Invalid UTF-8" in str(exc_info.value)


def test_empty_line_fails_closed() -> None:
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame("   \n")
    assert "Empty frame line" in str(exc_info.value)


def test_non_object_json_fails_closed() -> None:
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame('["hello"]\n')
    assert "Frame root must be a JSON object" in str(exc_info.value)


def test_unsupported_version_fails_closed() -> None:
    bad_ver = '{"schema_version": "2.0", "frame_id": "f1", "type": "cancel", "request_id": "r1"}\n'
    with pytest.raises(UnsupportedVersionError) as exc_info:
        parse_client_frame(bad_ver)
    assert "Unsupported protocol version '2.0'" in str(exc_info.value)


def test_unknown_discriminant_type_fails_closed() -> None:
    unknown_type = (
        '{"schema_version": "1.0", "frame_id": "f1", '
        '"type": "super_admin_execute", "sql": "DROP ALL"}\n'
    )
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame(unknown_type)
    assert "Validation failure" in str(exc_info.value)


def test_extra_fields_forbidden() -> None:
    extra_field = (
        '{"schema_version": "1.0", "frame_id": "f1", "type": "cancel", '
        '"request_id": "r1", "admin_bypass": true}\n'
    )
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame(extra_field)
    assert "Extra inputs are not permitted" in str(exc_info.value) or "extra_forbidden" in str(
        exc_info.value
    )


def test_missing_required_fields_forbidden() -> None:
    missing_field = '{"schema_version": "1.0", "frame_id": "f1", "type": "cancel"}\n'
    with pytest.raises(MalformedFrameError) as exc_info:
        parse_client_frame(missing_field)
    assert "Field required" in str(exc_info.value) or "missing" in str(exc_info.value)
