"""Unit tests for shared redaction, allowlist hardening, and depth guards (D-161)."""

from __future__ import annotations

from typing import Any

import pytest

from unsql.domain.redaction import (
    ALLOWED_KEYS,
    NOT_SCRUBBED,
    REDACTED,
    Redactor,
    is_credential_shaped,
)


@pytest.mark.invariant("INV-15", "positive")
def test_allowlist_preserves_ordinary_values() -> None:
    """Allowlisted keys with non-credential text are NOT redacted (D-161)."""
    redactor = Redactor()
    data = {
        "author": "Ada Lovelace",
        "authority": "Certificate Authority Root",
        "authentication_method": "oauth_pkce",
    }
    redacted = redactor.redact(data)
    assert redacted["author"] == "Ada Lovelace"
    assert redacted["authority"] == "Certificate Authority Root"
    assert redacted["authentication_method"] == "oauth_pkce"


@pytest.mark.invariant("INV-15", "negative")
def test_allowlist_redacts_credential_shaped_values() -> None:
    """Credential under an allowlisted key is strictly redacted (D-161)."""
    redactor = Redactor()
    data = {
        "author": "AKIAIOSFODNN7EXAMPLE",
        "authority": "sk-1234567890abcdef1234567890",
        "authentication_method": "ghp_123456789012345678901234567890123456",
    }
    redacted = redactor.redact(data)
    assert redacted["author"] == REDACTED
    assert redacted["authority"] == REDACTED
    assert redacted["authentication_method"] == REDACTED


@pytest.mark.invariant("INV-15", "negative")
def test_negative_control_naive_allowlist_leaks_credentials() -> None:
    """Negative control: naive allowlist without D-161 value inspection leaks secrets."""

    def naive_is_sensitive(key: str) -> bool:
        # Naive implementation: unconditionally trusts allowlist
        if key in ALLOWED_KEYS:
            return False
        return any(pat in key.lower() for pat in ("auth", "password", "token"))

    # Under naive check, the secret key is NOT identified as sensitive
    leak_vulnerable = naive_is_sensitive("author")
    assert leak_vulnerable is False, "Naive allowlist unconditionally trusts author key"

    # In contrast, our Redactor checks the value and correctly redacts it
    redactor = Redactor()
    assert redactor.is_sensitive_key("author", "AKIAIOSFODNN7EXAMPLE") is True


def test_cycle_guard_fails_closed_to_not_scrubbed() -> None:
    """Cyclic payloads fail closed to '<not scrubbed>' without RecursionError (D-159)."""
    redactor = Redactor()

    # Self-referencing cycle
    d: dict[str, Any] = {"name": "test"}
    d["self"] = d

    redacted = redactor.redact(d)
    assert redacted["name"] == "test"
    assert redacted["self"] == NOT_SCRUBBED
    assert "$.self" in redactor.redactions


def test_mutual_cycle_guard_fails_closed() -> None:
    """Mutual cycle between two dictionaries fails closed (D-159)."""
    redactor = Redactor()
    a: dict[str, Any] = {"val": "a"}
    b: dict[str, Any] = {"val": "b", "ref_a": a}
    a["ref_b"] = b

    redacted = redactor.redact(a)
    assert redacted["val"] == "a"
    assert redacted["ref_b"]["val"] == "b"
    assert redacted["ref_b"]["ref_a"] == NOT_SCRUBBED


def test_max_depth_guard_fails_closed() -> None:
    """Deeply nested payload beyond MAX_DEPTH fails closed to '<not scrubbed>' (D-159)."""
    redactor = Redactor()
    deep: dict[str, Any] = {"leaf": "value"}
    for _ in range(40):
        deep = {"nested": deep}

    redacted = redactor.redact(deep)
    # Somewhere beyond depth 32, it becomes <not scrubbed>
    curr = redacted
    found_not_scrubbed = False
    for _ in range(40):
        if curr == NOT_SCRUBBED or (isinstance(curr, dict) and curr.get("nested") == NOT_SCRUBBED):
            found_not_scrubbed = True
            break
        curr = curr["nested"]

    assert found_not_scrubbed is True
    assert len(redactor.redactions) > 0


def test_exact_secrets_registration_and_short_secret_rejection() -> None:
    """Exact secrets >= 8 chars scrubbed; secrets < 8 chars rejected (D-68)."""
    redactor = Redactor()
    redactor.add_secret("super_database_password_99")

    # Rejection of secret < 8 characters
    with pytest.raises(ValueError, match="too short to scrub safely"):
        redactor.add_secret("short")

    text = "Connecting with pass: super_database_password_99 to host"
    scrubbed = redactor.scrub_string(text)
    assert "super_database_password_99" not in scrubbed
    assert REDACTED in scrubbed


def test_dsn_password_masking() -> None:
    """DSN userinfo password is automatically masked (D-68)."""
    redactor = Redactor()
    dsn = "postgres://admin_user:P@ssw0rd123!@db.internal:5432/prod"
    scrubbed = redactor.scrub_string(dsn)
    assert scrubbed == "postgres://admin_user:[REDACTED]@db.internal:5432/prod"
    assert "P@ssw0rd123!" not in scrubbed


def test_is_credential_shaped_detects_common_patterns() -> None:
    """Test detection of common credential formats (D-161)."""
    assert is_credential_shaped("AKIAIOSFODNN7EXAMPLE") is True
    assert is_credential_shaped("sk-1234567890abcdef1234567890abcdef12") is True
    assert is_credential_shaped("nvapi-1234567890abcdef1234567890abcdef") is True
    assert is_credential_shaped("ghp_123456789012345678901234567890123456") is True
    assert is_credential_shaped("Bearer secret_jwt_token_of_sufficient_length_123") is True
    assert is_credential_shaped("Ordinary human readable message") is False
