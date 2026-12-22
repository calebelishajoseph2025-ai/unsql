"""HMAC-SHA256 ExecutionTicket generation and verification (D-70, INV-02).

Deliberate in-process friction enforcing that database engine adapters can only
be dispatched by the ExecutionGateway.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

# Per-process secret key generated once at process startup (D-70)
_PROCESS_SECRET: bytes = secrets.token_bytes(32)

# Set of already consumed ticket nonces to prevent replay attacks (D-70)
_CONSUMED_NONCES: set[str] = set()


@dataclass(frozen=True)
class ExecutionTicket:
    """Cryptographically signed in-memory ticket minted exclusively by ExecutionGateway (D-70)."""

    statement_fingerprint: str
    parameter_digest: str
    connection_id: str
    approval_id: str
    nonce: str
    issued_at: float
    signature: str


def compute_ticket_signature(  # noqa: PLR0913, PLR0917
    statement_fingerprint: str,
    parameter_digest: str,
    connection_id: str,
    approval_id: str,
    nonce: str,
    secret_key: bytes | None = None,
) -> str:
    """Compute HMAC-SHA256 signature for ticket fields."""
    key = secret_key or _PROCESS_SECRET
    payload = (
        f"{statement_fingerprint}:{parameter_digest}:{connection_id}:{approval_id}:{nonce}".encode()
    )
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def mint_execution_ticket(  # noqa: PLR0913
    statement_fingerprint: str,
    parameter_digest: str,
    connection_id: str,
    approval_id: str | None = None,
    *,
    now: float | None = None,
    secret_key: bytes | None = None,
) -> ExecutionTicket:
    """Mint a new single-use ExecutionTicket."""
    app_id = approval_id or "no-approval-required"
    nonce = secrets.token_hex(16)
    issued_time = now if now is not None else time.time()
    sig = compute_ticket_signature(
        statement_fingerprint,
        parameter_digest,
        connection_id,
        app_id,
        nonce,
        secret_key=secret_key,
    )
    return ExecutionTicket(
        statement_fingerprint=statement_fingerprint,
        parameter_digest=parameter_digest,
        connection_id=connection_id,
        approval_id=app_id,
        nonce=nonce,
        issued_at=issued_time,
        signature=sig,
    )


def verify_execution_ticket(  # noqa: PLR0911, PLR0913
    ticket: ExecutionTicket,
    statement_fingerprint: str,
    parameter_digest: str,
    connection_id: str,
    *,
    now: float | None = None,
    max_age_seconds: float = 300.0,
    consume: bool = True,
    secret_key: bytes | None = None,
) -> bool:
    """Verify execution ticket cryptographic signature, freshness, bindings, and single-use."""
    current_time = now if now is not None else time.time()

    # 1. Check expiration
    if current_time - ticket.issued_at > max_age_seconds or ticket.issued_at > current_time + 5.0:
        return False

    # 2. Check replay attack
    if ticket.nonce in _CONSUMED_NONCES:
        return False

    # 3. Check parameter, statement, and connection bindings
    if ticket.statement_fingerprint != statement_fingerprint:
        return False
    if ticket.parameter_digest != parameter_digest:
        return False
    if ticket.connection_id != connection_id:
        return False

    # 4. Check HMAC signature
    expected_sig = compute_ticket_signature(
        statement_fingerprint,
        parameter_digest,
        connection_id,
        ticket.approval_id,
        ticket.nonce,
        secret_key=secret_key,
    )
    if not hmac.compare_digest(ticket.signature, expected_sig):
        return False

    # Mark consumed to prevent replay
    if consume:
        _CONSUMED_NONCES.add(ticket.nonce)

    return True


def clear_consumed_tickets() -> None:
    """Clear replay prevention cache (for testing only)."""
    _CONSUMED_NONCES.clear()
