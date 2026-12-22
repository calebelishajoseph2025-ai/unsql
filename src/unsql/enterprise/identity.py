"""Organizational identity, token verification, and role mapping (Packet 16.2, D-109).

Rules:
- Standard `IdentityProvider` protocol mapping tokens to `IdentityContext`.
- Local static-token provider for simple setups and test doubles.
- HMAC (HS256) provider using stdlib `hmac` and `hashlib` with zero third-party dependencies.
- Real external OIDC is optional and Evidence pending per D-109.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Protocol

from pydantic import BaseModel, Field

from unsql.domain.contracts import Actor


class IdentityContext(BaseModel):
    """Authenticated organizational user and tenant context."""

    user_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    roles: list[str] = Field(default_factory=list)
    email: str | None = Field(default=None)

    def to_actor(self) -> Actor:
        """Convert identity context to canonical domain Actor."""
        return Actor(
            kind="operator",
            id=f"{self.tenant_id}:{self.user_id}",
        )


class IdentityProvider(Protocol):
    """Protocol for organizational token authentication."""

    def authenticate(self, token: str) -> IdentityContext | None:
        """Authenticate token and return IdentityContext or None if invalid."""
        ...


class StaticTokenIdentityProvider:
    """In-memory static token map for local development and integration tests."""

    def __init__(self, token_map: dict[str, IdentityContext] | None = None) -> None:
        self._token_map = dict(token_map or {})

    def register_token(self, token: str, context: IdentityContext) -> None:
        self._token_map[token] = context

    def authenticate(self, token: str) -> IdentityContext | None:
        return self._token_map.get(token)


class HMACIdentityProvider:
    """HS256 JWT-compatible token verifier using stdlib hmac and hashlib (D-109)."""

    def __init__(self, secret_key: bytes) -> None:
        self._secret = secret_key

    def mint_token(self, context: IdentityContext, *, expires_in_sec: int = 3600) -> str:
        """Create a signed HS256 token."""
        header = {"alg": "HS256", "typ": "JWT"}
        payload = {
            "sub": context.user_id,
            "tenant_id": context.tenant_id,
            "roles": context.roles,
            "email": context.email,
            "exp": int(time.time()) + expires_in_sec,
        }

        h_b64 = (
            base64.urlsafe_b64encode(json.dumps(header).encode("utf-8"))
            .rstrip(b"=")
            .decode("ascii")
        )
        p_b64 = (
            base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8"))
            .rstrip(b"=")
            .decode("ascii")
        )

        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        signature = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")

        return f"{h_b64}.{p_b64}.{sig_b64}"

    def authenticate(self, token: str) -> IdentityContext | None:
        """Verify token signature and expiration, extracting IdentityContext."""
        parts = token.strip().split(".")
        jwt_part_count = 3
        if len(parts) != jwt_part_count:
            return None

        h_b64, p_b64, sig_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        expected_sig_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")

        if not hmac.compare_digest(sig_b64, expected_sig_b64):
            return None

        try:
            # Add padding back if necessary
            rem = len(p_b64) % 4
            p_padded = p_b64 + "=" * (4 - rem) if rem else p_b64
            payload = json.loads(base64.urlsafe_b64decode(p_padded.encode("ascii")).decode("utf-8"))

            if "exp" in payload and int(payload["exp"]) < int(time.time()):
                return None  # Expired

            return IdentityContext(
                user_id=str(payload["sub"]),
                tenant_id=str(payload.get("tenant_id", "default")),
                roles=list(payload.get("roles", [])),
                email=payload.get("email"),
            )
        except Exception:
            return None
