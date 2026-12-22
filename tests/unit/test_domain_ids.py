"""Unit and property tests for typed domain ULIDs (D-11)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from unsql.domain.ids import (
    ApprovalID,
    ConnectionID,
    EventID,
    IDType,
    PlanID,
    SessionID,
    StatementID,
    StepID,
    TurnID,
    crockford_decode,
    crockford_encode,
    generate_id,
    parse_id,
)


def test_id_prefixes() -> None:
    assert SessionID.generate().startswith("ses_")
    assert TurnID.generate().startswith("trn_")
    assert PlanID.generate().startswith("pln_")
    assert StepID.generate().startswith("stp_")
    assert StatementID.generate().startswith("stm_")
    assert ConnectionID.generate().startswith("con_")
    assert ApprovalID.generate().startswith("apr_")
    assert EventID.generate().startswith("evt_")


def test_id_length_and_format() -> None:
    sid = SessionID.generate()
    # "ses_" (4 chars) + 26 chars ULID = 30 chars
    assert len(sid) == 30
    assert sid.prefix == "ses_"


def test_deterministic_generator() -> None:
    fixed_ts = 1_700_000_000_000  # ms
    fixed_rand = bytes([0] * 10)
    id1 = generate_id("ses_", timestamp_ms=fixed_ts, random_bytes=fixed_rand)
    id2 = generate_id("ses_", timestamp_ms=fixed_ts, random_bytes=fixed_rand)
    assert id1 == id2
    assert id1.startswith("ses_")


def test_monotonic_sortability_across_time() -> None:
    id_early = generate_id("trn_", timestamp_ms=1000)
    id_late = generate_id("trn_", timestamp_ms=2000)
    assert id_early < id_late


def test_parse_valid_id() -> None:
    raw = SessionID.generate()
    parsed = parse_id(str(raw), expected_type=SessionID)
    assert parsed == raw
    assert isinstance(parsed, SessionID)


def test_parse_invalid_prefix_fails() -> None:
    raw = SessionID.generate()
    with pytest.raises(ValueError, match="Expected prefix 'trn_'"):
        parse_id(str(raw), expected_type=TurnID)


def test_parse_invalid_length_fails() -> None:
    with pytest.raises(ValueError, match="Invalid ID length"):
        parse_id("ses_SHORT", expected_type=SessionID)


def test_parse_invalid_characters_fails() -> None:
    # 'U' is not in Crockford alphabet and cannot be normalized
    bad_id = "ses_" + "U" * 26
    with pytest.raises(ValueError, match="Invalid Crockford base32 character"):
        parse_id(bad_id, expected_type=SessionID)


def test_crockford_normalization() -> None:
    # 'i' and 'l' -> '1', 'o' -> '0'
    raw = "ses_" + "i" * 26
    parsed = parse_id(raw, expected_type=SessionID)
    assert parsed.value == "ses_" + "1" * 26

    raw_o = "ses_" + "o" * 26
    parsed_o = parse_id(raw_o, expected_type=SessionID)
    assert parsed_o.value == "ses_" + "0" * 26


@given(st.integers(min_value=0, max_value=(1 << 128) - 1))
def test_crockford_roundtrip_property(val: int) -> None:
    encoded = crockford_encode(val, length=26)
    decoded = crockford_decode(encoded)
    assert decoded == val


@given(
    st.sampled_from(
        [
            SessionID,
            TurnID,
            PlanID,
            StepID,
            StatementID,
            ConnectionID,
            ApprovalID,
            EventID,
        ]
    )
)
def test_typed_id_roundtrip_property(cls: type[IDType]) -> None:
    generated = cls.generate()
    parsed = parse_id(str(generated), expected_type=cls)
    assert parsed == generated
    assert parsed.prefix == cls.PREFIX
