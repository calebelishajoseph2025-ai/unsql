"""Deterministic typed ULID identifier generation and validation (D-11).

48-bit millisecond timestamp + 80 bits of cryptographic randomness.
Encoded as 26 Crockford Base32 characters with typed prefixes:
- ses_ (SessionID)
- trn_ (TurnID)
- pln_ (PlanID)
- stp_ (StepID)
- stm_ (StatementID)
- con_ (ConnectionID)
- apr_ (ApprovalID)
- evt_ (EventID)
"""

from __future__ import annotations

import secrets
import time
from typing import ClassVar, TypeVar

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CROCKFORD_DECODE_MAP = {c: i for i, c in enumerate(CROCKFORD_ALPHABET)}
# Permitted normalizations:
CROCKFORD_NORMALIZE = {
    "i": "1",
    "I": "1",
    "l": "1",
    "L": "1",
    "o": "0",
    "O": "0",
}

RANDOM_BYTES_LEN = 10
ULID_BODY_LEN = 26


def crockford_encode(value: int, length: int = ULID_BODY_LEN) -> str:
    """Encode an unsigned integer into Crockford Base32 with fixed character length."""
    chars: list[str] = []
    val = value
    for _ in range(length):
        chars.append(CROCKFORD_ALPHABET[val & 0x1F])
        val >>= 5
    return "".join(reversed(chars))


def crockford_decode(encoded: str) -> int:
    """Decode a Crockford Base32 string into an unsigned integer."""
    val = 0
    for char in encoded:
        norm = CROCKFORD_NORMALIZE.get(char, char.upper())
        if norm not in CROCKFORD_DECODE_MAP:
            raise ValueError(f"Invalid Crockford base32 character: {char!r}")
        val = (val << 5) | CROCKFORD_DECODE_MAP[norm]
    return val


def generate_id(
    prefix: str,
    timestamp_ms: int | None = None,
    random_bytes: bytes | None = None,
) -> str:
    """Generate a 26-character Crockford Base32 ULID with the given typed prefix."""
    ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
    rnd = secrets.token_bytes(RANDOM_BYTES_LEN) if random_bytes is None else random_bytes

    if len(rnd) != RANDOM_BYTES_LEN:
        raise ValueError(f"random_bytes must be exactly {RANDOM_BYTES_LEN} bytes (80 bits)")

    # 48-bit timestamp + 80-bit random = 128-bit value
    ts_masked = ts & 0xFFFFFFFFFFFF
    rand_int = int.from_bytes(rnd, byteorder="big")
    val_128 = (ts_masked << 80) | rand_int

    return f"{prefix}{crockford_encode(val_128, length=ULID_BODY_LEN)}"


T_ID = TypeVar("T_ID", bound="IDType")


class IDType(str):
    """Base class for strongly typed prefixed domain identifiers."""

    PREFIX: ClassVar[str] = ""

    def __init_subclass__(cls, prefix: str, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        cls.PREFIX = prefix

    @classmethod
    def generate(
        cls: type[T_ID],
        timestamp_ms: int | None = None,
        random_bytes: bytes | None = None,
    ) -> T_ID:
        """Generate a new instance of this ID type."""
        raw = generate_id(cls.PREFIX, timestamp_ms=timestamp_ms, random_bytes=random_bytes)
        return cls(raw)

    @property
    def prefix(self) -> str:
        """Return the typed prefix of this ID."""
        return self.PREFIX

    @property
    def value(self) -> str:
        """Return raw string value."""
        return str(self)


class SessionID(IDType, prefix="ses_"):
    """Session identifier."""


class TurnID(IDType, prefix="trn_"):
    """Turn identifier."""


class PlanID(IDType, prefix="pln_"):
    """Plan identifier."""


class StepID(IDType, prefix="stp_"):
    """Step identifier."""


class StatementID(IDType, prefix="stm_"):
    """Statement proposal identifier."""


class ConnectionID(IDType, prefix="con_"):
    """Connection profile identifier."""


class ApprovalID(IDType, prefix="apr_"):
    """Policy approval identifier."""


class EventID(IDType, prefix="evt_"):
    """Audit / event identifier."""


ALL_ID_TYPES: dict[str, type[IDType]] = {
    SessionID.PREFIX: SessionID,
    TurnID.PREFIX: TurnID,
    PlanID.PREFIX: PlanID,
    StepID.PREFIX: StepID,
    StatementID.PREFIX: StatementID,
    ConnectionID.PREFIX: ConnectionID,
    ApprovalID.PREFIX: ApprovalID,
    EventID.PREFIX: EventID,
}


def parse_id(raw: str, expected_type: type[T_ID] | None = None) -> T_ID:
    """Parse, normalize, and validate a prefixed Crockford Base32 ID."""
    if not isinstance(raw, str):
        raise TypeError(f"ID must be a string, got {type(raw)}")

    if "_" not in raw:
        raise ValueError(f"Malformed ID (missing prefix separator '_'): {raw!r}")

    prefix, body = raw.split("_", 1)
    prefix_with_sep = f"{prefix}_"

    if expected_type is not None and prefix_with_sep != expected_type.PREFIX:
        raise ValueError(f"Expected prefix '{expected_type.PREFIX}', got '{prefix_with_sep}'")

    target_cls = expected_type or ALL_ID_TYPES.get(prefix_with_sep)
    if target_cls is None:
        raise ValueError(f"Unknown ID prefix: {prefix_with_sep!r}")

    if len(body) != ULID_BODY_LEN:
        raise ValueError(
            f"Invalid ID length: expected {ULID_BODY_LEN} characters after prefix, got {len(body)}"
        )

    # Normalize body and decode to verify characters
    normalized_chars: list[str] = []
    for c in body:
        norm = CROCKFORD_NORMALIZE.get(c, c.upper())
        if norm not in CROCKFORD_DECODE_MAP:
            raise ValueError(f"Invalid Crockford base32 character in ID: {c!r}")
        normalized_chars.append(norm)

    normalized_raw = f"{prefix_with_sep}{''.join(normalized_chars)}"
    return target_cls(normalized_raw)  # type: ignore[return-value]
