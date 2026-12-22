"""Central redaction engine (D-32, D-68, D-156, D-159, D-161).

Enforces:
- Exact-value scrubbing for resolved secrets of >= 8 characters.
- Rejection of secrets < 8 characters.
- Key-name pattern matching with ALLOWED_KEYS conditional bypass (D-161).
- Cycle and recursion depth guards failing closed to '<not scrubbed>' (D-159).
- DSN password masking.
- Protocol definition for dependency injection.
"""

from __future__ import annotations

import re
from typing import Any, Protocol, runtime_checkable

REDACTED = "[REDACTED]"
NOT_SCRUBBED = "<not scrubbed>"
MAX_DEPTH = 32
MIN_SECRET_LENGTH = 8

# Case-insensitive substring patterns for sensitive keys (D-68)
SENSITIVE_KEY_PATTERNS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private_key",
    "cookie",
)

# Allowlisted keys whose values must NOT be redacted by substring match alone,
# UNLESS the value itself is credential-shaped (D-161).
ALLOWED_KEYS = frozenset(
    {
        "author",
        "authority",
        "authentication_method",
    }
)

# Common credential patterns (D-161)
_CREDENTIAL_PATTERNS = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),  # OpenAI/Anthropic/OpenRouter API key
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b"),  # NVIDIA API key
    re.compile(r"\bAIza[0-9A-Za-z-_]{35}\b"),  # Google / Gemini API key
    re.compile(r"\bghp_[A-Za-z0-9]{36}\b"),  # GitHub PAT
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),  # GitHub Fine-grained PAT
    re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{20,}=*\b", re.IGNORECASE),  # Bearer token
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),  # Private keys
    re.compile(r"\b[0-9a-fA-F]{32,}\b"),  # 32+ char hex hashes/tokens
    re.compile(r"\b(?=[A-Za-z0-9+/]*(?:[0-9]|[+=]))(?=[A-Za-z0-9+/]*(?:[a-z]|[+]|={1,2}\b))[A-Za-z0-9+/]{32,}={0,2}\b"),  # 32+ char base64 secrets (must include digit/+/= and not pure UPPERCASE/slash identifier lists)
]

# URI userinfo pattern: protocol://user:pass@host (allows special characters like @ in passwords)
_DSN_PASSWORD_PATTERN = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:\s/@]+):([^/\s]+)@([a-zA-Z0-9_.-]+(?::\d+)?)"
)


def is_credential_shaped(value: str) -> bool:
    """Return True if string looks like an API key, credential, token, or private key."""
    clean = value.strip()
    if len(clean) < MIN_SECRET_LENGTH:
        return False
    return any(pat.search(clean) for pat in _CREDENTIAL_PATTERNS)


@runtime_checkable
class RedactorProtocol(Protocol):
    """Protocol satisfied by any redaction provider (D-156)."""

    def redact(self, data: Any) -> Any:
        """Return a deep redacted copy of data."""
        ...


class Redactor:
    """Central deterministic redaction engine (D-32, D-68, D-159, D-161)."""

    def __init__(self, secrets: list[str] | set[str] | None = None) -> None:
        self._exact_secrets: set[str] = set()
        self.redactions: list[str] = []
        if secrets:
            for s in secrets:
                self.add_secret(s)

    def add_secret(self, secret: str) -> None:
        """Register an exact secret value of at least 8 characters for scrubbing."""
        if len(secret) < MIN_SECRET_LENGTH:
            msg = (
                f"Secret '{secret[:3]}...' too short to scrub safely; "
                f"minimum {MIN_SECRET_LENGTH} characters required (D-68)"
            )
            raise ValueError(msg)
        self._exact_secrets.add(secret)

    def is_sensitive_key(self, key: str, value: Any = None) -> bool:
        """Determine whether a dictionary key triggers redaction."""
        key_lower = key.lower()

        # Check if key is explicitly in the allowlist (D-161)
        if key_lower in ALLOWED_KEYS:
            # If credential-shaped or containing a DSN password, it MUST still be redacted!
            return bool(
                isinstance(value, str)
                and (is_credential_shaped(value) or bool(_DSN_PASSWORD_PATTERN.search(value)))
            )

        # Substring pattern check
        return any(pat in key_lower for pat in SENSITIVE_KEY_PATTERNS)

    def scrub_string(self, text: str) -> str:
        """Scrub exact secrets, credential patterns, and DSN passwords from text."""
        result = text
        # Mask DSN userinfo passwords
        result = _DSN_PASSWORD_PATTERN.sub(r"\1:[REDACTED]@\3", result)

        # Scrub exact registered secrets
        for secret in sorted(self._exact_secrets, key=len, reverse=True):
            if secret in result:
                result = result.replace(secret, REDACTED)

        # Scrub known credential patterns (D-161)
        for pattern in _CREDENTIAL_PATTERNS:
            result = pattern.sub(REDACTED, result)

        return result

    def redact(self, data: Any) -> Any:
        """Deep redact data, returning a clean copy with secrets removed."""
        self.redactions.clear()
        visited: set[int] = set()
        return self._redact_recursive(data, path="$", depth=0, visited=visited)

    def _redact_dict(
        self,
        data: dict[Any, Any],
        path: str,
        depth: int,
        visited: set[int],
    ) -> dict[Any, Any]:
        redacted_dict: dict[Any, Any] = {}
        for k, v in data.items():
            key_str = str(k)
            subpath = f"{path}.{key_str}"
            if self.is_sensitive_key(key_str, v):
                self.redactions.append(subpath)
                redacted_dict[k] = REDACTED
            else:
                redacted_dict[k] = self._redact_recursive(
                    v, path=subpath, depth=depth + 1, visited=visited
                )
        return redacted_dict

    def _redact_str(self, data: str, path: str) -> str:
        scrubbed = self.scrub_string(data)
        if scrubbed != data:
            self.redactions.append(path)
            return scrubbed
        if is_credential_shaped(data):
            self.redactions.append(path)
            return REDACTED
        return data

    def _redact_recursive(
        self,
        data: Any,
        path: str,
        depth: int,
        visited: set[int],
    ) -> Any:
        if depth > MAX_DEPTH:
            self.redactions.append(path)
            return NOT_SCRUBBED

        if isinstance(data, (dict, list)):
            data_id = id(data)
            if data_id in visited:
                # Cycle detected: fail closed per D-159
                self.redactions.append(path)
                return NOT_SCRUBBED
            visited.add(data_id)

        try:
            if isinstance(data, dict):
                res: Any = self._redact_dict(data, path, depth, visited)
            elif isinstance(data, (list, tuple)):
                items = [
                    self._redact_recursive(item, f"{path}[{i}]", depth + 1, visited)
                    for i, item in enumerate(data)
                ]
                res = tuple(items) if isinstance(data, tuple) else items
            elif isinstance(data, str):
                res = self._redact_str(data, path)
            else:
                res = data
            return res
        finally:
            if isinstance(data, (dict, list)):
                visited.discard(id(data))


def redact_secrets(data: Any, secrets: list[str] | set[str] | None = None) -> Any:
    """Convenience helper to redact data using a Redactor instance."""
    return Redactor(secrets).redact(data)
