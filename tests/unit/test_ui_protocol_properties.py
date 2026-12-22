"""Property-based tests for UI Protocol serialization and parsing (Phase 10, Packet 10.5, D-168).

Uses Hypothesis to verify:
- Round-trip preservation for arbitrary Unicode text.
- Rejection of oversized payloads (> 1 MiB).
- Rejection of random non-JSON byte streams.
"""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.uiserver.protocol import (
    MAX_FRAME_SIZE,
    CancelFrame,
    ClientHelloFrame,
    CommandFrame,
    EventFrame,
    FrameTooLargeError,
    ProtocolError,
    SubmitRequestFrame,
    SwitchConnectionFrame,
    SwitchModelFrame,
    parse_client_frame,
    parse_core_frame,
    serialize_frame,
)

safe_text = st.text(min_size=1, max_size=200).filter(
    lambda s: "\n" not in s and "\r" not in s and "\x00" not in s
)


@given(
    frame_id=safe_text,
    client_name=safe_text,
    client_version=safe_text,
)
@settings(max_examples=50)
def test_property_client_hello_roundtrip(
    frame_id: str,
    client_name: str,
    client_version: str,
) -> None:
    frame = ClientHelloFrame(
        frame_id=frame_id,
        client_name=client_name,
        client_version=client_version,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    request_id=safe_text,
    prompt=safe_text,
)
@settings(max_examples=50)
def test_property_submit_request_roundtrip(
    frame_id: str,
    request_id: str,
    prompt: str,
) -> None:
    frame = SubmitRequestFrame(
        frame_id=frame_id,
        request_id=request_id,
        prompt=prompt,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    request_id=safe_text,
)
@settings(max_examples=50)
def test_property_cancel_roundtrip(
    frame_id: str,
    request_id: str,
) -> None:
    frame = CancelFrame(
        frame_id=frame_id,
        request_id=request_id,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    command_line=safe_text,
)
@settings(max_examples=50)
def test_property_command_roundtrip(
    frame_id: str,
    command_line: str,
) -> None:
    frame = CommandFrame(
        frame_id=frame_id,
        command_line=command_line,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    provider=safe_text,
    model=safe_text,
)
@settings(max_examples=50)
def test_property_switch_model_roundtrip(
    frame_id: str,
    provider: str,
    model: str,
) -> None:
    frame = SwitchModelFrame(
        frame_id=frame_id,
        provider=provider,
        model=model,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    connection_id=safe_text,
)
@settings(max_examples=50)
def test_property_switch_connection_roundtrip(
    frame_id: str,
    connection_id: str,
) -> None:
    frame = SwitchConnectionFrame(
        frame_id=frame_id,
        connection_id=connection_id,
    )
    serialized = serialize_frame(frame)
    parsed = parse_client_frame(serialized)
    assert parsed == frame


@given(
    frame_id=safe_text,
    event_type=safe_text,
    payload=st.dictionaries(
        keys=safe_text,
        values=st.one_of(safe_text, st.integers(), st.booleans()),
        max_size=10,
    ),
)
@settings(max_examples=50)
def test_property_event_roundtrip(
    frame_id: str,
    event_type: str,
    payload: dict,
) -> None:
    frame = EventFrame(
        frame_id=frame_id,
        event_type=event_type,
        payload=payload,
    )
    serialized = serialize_frame(frame)
    parsed = parse_core_frame(serialized)
    assert parsed == frame


@given(
    extra_len=st.integers(min_value=1, max_value=5000),
)
@settings(max_examples=10)
def test_property_oversized_frame_fails_closed(extra_len: int) -> None:
    huge = "x" * (MAX_FRAME_SIZE + extra_len)
    raw = f'{{"schema_version":"1.0","frame_id":"f1","type":"command","command_line":"{huge}"}}\n'
    try:
        parse_client_frame(raw)
        raise AssertionError("Expected FrameTooLargeError did not trigger")
    except FrameTooLargeError:
        pass


@given(
    random_bytes=st.binary(min_size=1, max_size=500),
)
@settings(max_examples=50)
def test_property_random_bytes_fail_closed(random_bytes: bytes) -> None:
    try:
        parse_client_frame(random_bytes)
        # If it miraculously parsed, check if it's valid JSON
        json.loads(random_bytes.decode("utf-8"))
    except ProtocolError:
        pass
