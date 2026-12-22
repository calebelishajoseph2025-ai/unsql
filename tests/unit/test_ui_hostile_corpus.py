"""Hostile frame corpus replay tests on Python side (Phase 10, Packet 10.5, D-168).

Verifies that all hostile fixtures fail closed under both parse_core_frame and parse_client_frame.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from unsql.uiserver.protocol import ProtocolError, parse_client_frame, parse_core_frame

HOSTILE_DIR = Path("tests/fixtures/hostile_frames")


def test_hostile_corpus_fails_closed() -> None:
    files = list(HOSTILE_DIR.iterdir())
    assert len(files) >= 8

    for file_path in files:
        data = file_path.read_bytes()

        # Must raise ProtocolError (Malformed, FrameTooLarge, or UnsupportedVersion)
        with pytest.raises(ProtocolError):
            parse_client_frame(data)

        with pytest.raises(ProtocolError):
            parse_core_frame(data)
