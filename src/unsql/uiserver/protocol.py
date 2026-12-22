"""UI Protocol Frame Contracts and Encoding (Phase 10, Packet 10.3, D-168).

Implements:
- Strict JSON Schema models for all client-to-core and core-to-client frames.
- Frame length bounds (MAX_FRAME_SIZE = 1 MiB).
- Newline-delimited UTF-8 framing.
- Challenge ID and request tracking.
- Fail-closed serialization and parsing.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

PROTOCOL_VERSION: Literal["1.0"] = "1.0"
MAX_FRAME_SIZE = 1_048_576  # 1 MiB maximum frame size


class ProtocolError(Exception):
    """Base exception for protocol violations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


class FrameTooLargeError(ProtocolError):
    """Raised when an incoming frame exceeds the maximum allowed length."""

    def __init__(self, size: int) -> None:
        super().__init__(
            "frame_too_large",
            f"Frame size {size} bytes exceeds maximum allowed {MAX_FRAME_SIZE} bytes",
        )


class MalformedFrameError(ProtocolError):
    """Raised when frame cannot be parsed as valid JSON or violates schema."""

    def __init__(self, reason: str) -> None:
        super().__init__("malformed_frame", reason)


class UnsupportedVersionError(ProtocolError):
    """Raised when frame specifies an unsupported protocol schema_version."""

    def __init__(self, version: str) -> None:
        super().__init__(
            "unsupported_version",
            f"Unsupported protocol version '{version}'. Server requires '{PROTOCOL_VERSION}'",
        )


# ==============================================================================
# Client to Core Frames
# ==============================================================================


class ClientHelloFrame(BaseModel):
    """Client handshake initialization frame."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["hello"] = "hello"
    client_name: str
    client_version: str


class SubmitRequestFrame(BaseModel):
    """Client submission of a natural-language prompt or direct query."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["submit_request"] = "submit_request"
    request_id: str
    prompt: str


class ApprovalResponseFrame(BaseModel):
    """Client response to an approval challenge."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["approval_response"] = "approval_response"
    request_id: str
    challenge_id: str
    approved: bool
    typed_confirmation: str | None = None


class ClarificationResponseFrame(BaseModel):
    """Client response to a clarification question."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["clarification_response"] = "clarification_response"
    request_id: str
    question_id: str
    answer: str
    answers: dict[str, str] | None = None


class CancelFrame(BaseModel):
    """Client request to cancel in-flight work."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["cancel"] = "cancel"
    request_id: str


class CommandFrame(BaseModel):
    """Client execution of a slash command or workflow directive."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["command"] = "command"
    command_line: str


class SwitchModelFrame(BaseModel):
    """Client request to switch the active AI provider model."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["switch_model"] = "switch_model"
    provider: str
    model: str


class SwitchConnectionFrame(BaseModel):
    """Client request to switch the active database connection."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["switch_connection"] = "switch_connection"
    connection_id: str


ClientFrame = Annotated[
    ClientHelloFrame
    | SubmitRequestFrame
    | ApprovalResponseFrame
    | ClarificationResponseFrame
    | CancelFrame
    | CommandFrame
    | SwitchModelFrame
    | SwitchConnectionFrame,
    Field(discriminator="type"),
]

CLIENT_FRAME_TYPES = (
    ClientHelloFrame,
    SubmitRequestFrame,
    ApprovalResponseFrame,
    ClarificationResponseFrame,
    CancelFrame,
    CommandFrame,
    SwitchModelFrame,
    SwitchConnectionFrame,
)

client_frame_adapter: TypeAdapter[ClientFrame] = TypeAdapter(ClientFrame)


# ==============================================================================
# Core to Client Frames
# ==============================================================================


class CoreHelloAckFrame(BaseModel):
    """Core acknowledgment of handshake."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["hello_ack"] = "hello_ack"
    server_version: str
    session_id: str
    connection_id: str
    database_name: str
    mode: str
    access_level: str
    engine: str = ""
    engine_version: str = ""
    database_user: str = ""


class EventFrame(BaseModel):
    """Core notification of a redacted runtime event."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["event"] = "event"
    event_type: str
    payload: dict[str, Any]


class ApprovalRequestFrame(BaseModel):
    """Core issuance of an approval challenge with single-use challenge_id."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["approval_request"] = "approval_request"
    challenge_id: str
    turn_id: str
    step_id: str
    statement_fingerprint: str
    statement_sql: str
    risk_class: str
    targets: list[str]
    masked_parameters: dict[str, Any]
    undo_available: bool
    undo_reason: str | None = None
    verification_plan: str
    requires_typed_confirmation: bool = False
    expected_confirmation_text: str | None = None


class ClarificationQuestion(BaseModel):
    """One required selection with an optional operator-supplied answer."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    question_id: str
    title: str
    options: dict[str, str]
    custom_allowed: bool = True


class ClarificationRequestFrame(BaseModel):
    """Core issuance of a clarifying question."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["clarification_request"] = "clarification_request"
    question_id: str
    turn_id: str
    question_text: str
    options: list[str] | None = None
    input_type: Literal["text", "positive_number"] | None = None
    questions: list[ClarificationQuestion] | None = None


class StatusFrame(BaseModel):
    """Core state synchronization notification."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["status"] = "status"
    mode: str
    access_level: str
    connection_id: str
    database_name: str
    active_model: str
    active_turn_id: str | None = None
    step_summary: str | None = None
    engine: str = ""
    engine_version: str = ""
    database_user: str = ""


class ErrorFrame(BaseModel):
    """Core notification of an error."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schema_version: Literal["1.0"] = PROTOCOL_VERSION
    frame_id: str
    type: Literal["error"] = "error"
    code: str
    message: str
    recoverable: bool = False


CoreFrame = Annotated[
    CoreHelloAckFrame
    | EventFrame
    | ApprovalRequestFrame
    | ClarificationRequestFrame
    | StatusFrame
    | ErrorFrame,
    Field(discriminator="type"),
]

CORE_FRAME_TYPES = (
    CoreHelloAckFrame,
    EventFrame,
    ApprovalRequestFrame,
    ClarificationRequestFrame,
    StatusFrame,
    ErrorFrame,
)

core_frame_adapter: TypeAdapter[CoreFrame] = TypeAdapter(CoreFrame)


# ==============================================================================
# Serialization & Deserialization Functions
# ==============================================================================


def parse_client_frame(line: str | bytes) -> ClientFrame:
    """Parse a single newline-delimited line into a validated ClientFrame.

    Fails closed on:
    - Exceeding MAX_FRAME_SIZE
    - Invalid UTF-8
    - Invalid JSON syntax
    - Schema validation errors
    - Unsupported schema_version
    """
    raw_bytes = line if isinstance(line, bytes) else line.encode("utf-8")
    if len(raw_bytes) > MAX_FRAME_SIZE:
        raise FrameTooLargeError(len(raw_bytes))

    try:
        text = raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError as e:
        raise MalformedFrameError(f"Invalid UTF-8 encoding: {e}") from e

    if not text:
        raise MalformedFrameError("Empty frame line")

    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise MalformedFrameError(f"Invalid JSON: {e}") from e

    if not isinstance(data, dict):
        raise MalformedFrameError("Frame root must be a JSON object")

    ver = data.get("schema_version")
    if ver != PROTOCOL_VERSION:
        raise UnsupportedVersionError(str(ver))

    try:
        return client_frame_adapter.validate_python(data)
    except ValidationError as e:
        raise MalformedFrameError(f"Validation failure: {e}") from e


def parse_core_frame(line: str | bytes) -> CoreFrame:
    """Parse a single newline-delimited line into a validated CoreFrame.

    Used by test harnesses and client bridges.
    """
    raw_bytes = line if isinstance(line, bytes) else line.encode("utf-8")
    if len(raw_bytes) > MAX_FRAME_SIZE:
        raise FrameTooLargeError(len(raw_bytes))

    try:
        text = raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError as e:
        raise MalformedFrameError(f"Invalid UTF-8 encoding: {e}") from e

    if not text:
        raise MalformedFrameError("Empty frame line")

    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise MalformedFrameError(f"Invalid JSON: {e}") from e

    if not isinstance(data, dict):
        raise MalformedFrameError("Frame root must be a JSON object")

    ver = data.get("schema_version")
    if ver != PROTOCOL_VERSION:
        raise UnsupportedVersionError(str(ver))

    try:
        return core_frame_adapter.validate_python(data)
    except ValidationError as e:
        raise MalformedFrameError(f"Validation failure: {e}") from e


def serialize_frame(frame: BaseModel) -> str:
    """Serialize any ClientFrame or CoreFrame to a single newline-delimited JSON line."""
    data = frame.model_dump(mode="json")
    optional: set[str] = set()
    if isinstance(frame, (CoreHelloAckFrame, StatusFrame)):
        optional = {"engine", "engine_version", "database_user"}
    elif isinstance(frame, ClarificationRequestFrame):
        optional = {"input_type", "questions"}
    elif isinstance(frame, ClarificationResponseFrame):
        optional = {"answers"}
    for name in optional - frame.model_fields_set:
        data.pop(name, None)
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n"
