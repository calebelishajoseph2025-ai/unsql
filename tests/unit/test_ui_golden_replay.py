"""Golden transcript replay test on Python side (Phase 10, Packet 10.5, D-168).

Verifies that golden transcripts recorded from real sessions parse and serialize
deterministically across the protocol boundary.
"""

from __future__ import annotations

import json
from pathlib import Path

from unsql.uiserver.protocol import (
    CLIENT_FRAME_TYPES,
    CORE_FRAME_TYPES,
    parse_client_frame,
    parse_core_frame,
    serialize_frame,
)

TRANSCRIPT_DIR = Path("tests/fixtures/golden_transcripts")


def test_replay_session_lifecycle() -> None:
    path = TRANSCRIPT_DIR / "session_lifecycle.ndjson"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 10

    for line in lines:
        raw = json.loads(line)
        frame_type = raw["type"]

        if frame_type in (
            "hello",
            "submit_request",
            "approval_response",
            "clarification_response",
            "cancel",
            "command",
            "switch_model",
            "switch_connection",
        ):
            client_frame = parse_client_frame(line)
            assert isinstance(client_frame, CLIENT_FRAME_TYPES)
            assert client_frame.type == frame_type
            re_serialized = serialize_frame(client_frame).strip()
            assert json.loads(re_serialized) == raw
        else:
            core_frame = parse_core_frame(line)
            assert isinstance(core_frame, CORE_FRAME_TYPES)
            assert core_frame.type == frame_type
            re_serialized = serialize_frame(core_frame).strip()
            assert json.loads(re_serialized) == raw


def test_replay_approval_destructive() -> None:
    path = TRANSCRIPT_DIR / "approval_destructive.ndjson"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 5

    for line in lines:
        raw = json.loads(line)
        frame_type = raw["type"]

        if frame_type in (
            "hello",
            "submit_request",
            "approval_response",
            "clarification_response",
            "cancel",
            "command",
            "switch_model",
            "switch_connection",
        ):
            client_frame = parse_client_frame(line)
            assert isinstance(client_frame, CLIENT_FRAME_TYPES)
            assert client_frame.type == frame_type
            re_serialized = serialize_frame(client_frame).strip()
            assert json.loads(re_serialized) == raw
        else:
            core_frame = parse_core_frame(line)
            assert isinstance(core_frame, CORE_FRAME_TYPES)
            assert core_frame.type == frame_type
            re_serialized = serialize_frame(core_frame).strip()
            assert json.loads(re_serialized) == raw
