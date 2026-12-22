"""Unit tests for Phase 4 Packet 4.2: Provider Configuration and Model Cache (D-40, D-85, D-88).

Tests:
- Multiple named providers (OpenAI-compatible, Anthropic)
- Explicit active model selection and parsing (D-85)
- OpenRouter namespaced models (e.g. openrouter/dots-studio/dots-3-note-preview:free)
- Invariant INV-14: No default provider and no default model; both must be set explicitly
- Invariant INV-14: No silent fallback when active provider/model is missing or invalid
- Secret references (env:VAR, keyring:service/user)
- Credential resolution hierarchy (session override > secret ref > standard env var)
- Model cache TTL, age display, and persistence (D-88)
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from unsql.domain.errors import ConfigurationError, ErrorCode
from unsql.providers.config import (
    ModelCache,
    ModelCacheEntry,
    ModelSelection,
    ProviderKind,
    ProvidersConfig,
    ProviderSettings,
)

# ==============================================================================
# 1. Multiple Providers & Model Selection Parsing (D-40, D-85)
# ==============================================================================


def test_model_selection_parsing() -> None:
    """Test parsing provider/model string formats into structured ModelSelection."""
    # Standard provider/model
    sel1 = ModelSelection.from_string("nvidia/nemotron-3-ultra-550b-a55b")
    assert sel1.provider == "nvidia"
    assert sel1.model == "nemotron-3-ultra-550b-a55b"

    # OpenRouter namespaced model
    sel2 = ModelSelection.from_string("openrouter/dots-studio/dots-3-note-preview:free")
    assert sel2.provider == "openrouter"
    assert sel2.model == "dots-studio/dots-3-note-preview:free"

    # Explicit constructor
    sel3 = ModelSelection(provider="anthropic", model="claude-3-5-sonnet")
    assert sel3.provider == "anthropic"
    assert sel3.model == "claude-3-5-sonnet"


def test_multiple_named_providers_configuration() -> None:
    """Config supports multiple distinct provider blocks with custom base_url and kind."""
    cfg = ProvidersConfig(
        providers={
            "nvidia": ProviderSettings(
                name="nvidia",
                kind=ProviderKind.OPENAI_COMPATIBLE,
                base_url="https://integrate.api.nvidia.com/v1",
                api_key_ref="env:UNSQL_TEST_NVIDIA_API_KEY",
            ),
            "openrouter": ProviderSettings(
                name="openrouter",
                kind=ProviderKind.OPENAI_COMPATIBLE,
                base_url="https://openrouter.ai/api/v1",
                api_key_ref="env:UNSQL_TEST_OPENROUTER_API_KEY",
            ),
            "anthropic": ProviderSettings(
                name="anthropic",
                kind=ProviderKind.ANTHROPIC,
                api_key_ref="env:ANTHROPIC_API_KEY",
            ),
        }
    )
    assert len(cfg.providers) == 3
    assert cfg.providers["nvidia"].kind == ProviderKind.OPENAI_COMPATIBLE
    assert cfg.providers["anthropic"].kind == ProviderKind.ANTHROPIC


# ==============================================================================
# 2. Invariant INV-14: No Default Provider, No Default Model, No Silent Fallback
# ==============================================================================


@pytest.mark.invariant("INV-14", "negative")
def test_inv14_missing_active_model_fails_strictly() -> None:
    """Invariant 14: Without an explicit active model, resolution strictly fails."""
    cfg = ProvidersConfig(
        providers={
            "nvidia": ProviderSettings(
                name="nvidia",
                base_url="https://integrate.api.nvidia.com/v1",
            ),
        }
    )
    assert cfg.active_model is None

    with pytest.raises(ConfigurationError) as exc_info:
        cfg.resolve_active_selection()
    assert exc_info.value.error_code == ErrorCode.CONFIG_INVALID
    assert "explicit provider and model" in str(exc_info.value).lower()


@pytest.mark.invariant("INV-14", "negative")
def test_inv14_no_silent_fallback_on_unknown_provider() -> None:
    """Invariant 14: Referencing an unconfigured provider fails honestly; NEVER falls back."""
    cfg = ProvidersConfig(
        active_model="mystery_vendor/mega-model",
        providers={
            "nvidia": ProviderSettings(name="nvidia"),
        },
    )
    with pytest.raises(ConfigurationError) as exc_info:
        cfg.resolve_active_selection()
    assert exc_info.value.error_code == ErrorCode.CONFIG_INVALID
    assert "mystery_vendor" in str(exc_info.value)
    assert "silent fallback" in str(exc_info.value).lower()


# ==============================================================================
# 3. Credential Resolution Hierarchy (D-40, D-85)
# ==============================================================================


def test_credential_resolution_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Credential order: session override > secret reference > standard env var."""
    monkeypatch.setenv("NVIDIA_API_KEY", "env_standard_nvapi_1234567890abcdef")
    monkeypatch.setenv("CUSTOM_KEY_VAR", "env_ref_nvapi_9876543210fedcba")

    cfg = ProvidersConfig(
        providers={
            "nvidia": ProviderSettings(
                name="nvidia",
                api_key_ref="env:CUSTOM_KEY_VAR",
            ),
        }
    )

    # 1. Secret reference beats standard env var
    key_from_ref = cfg.resolve_api_key("nvidia")
    assert key_from_ref == "env_ref_nvapi_9876543210fedcba"

    # 2. Session override beats secret reference
    session_key = "session_override_nvapi_0000000000"
    key_from_session = cfg.resolve_api_key("nvidia", session_key=session_key)
    assert key_from_session == session_key

    # 3. Without secret ref, falls back to standard env var
    cfg_no_ref = ProvidersConfig(providers={"nvidia": ProviderSettings(name="nvidia")})
    key_from_standard = cfg_no_ref.resolve_api_key("nvidia")
    assert key_from_standard == "env_standard_nvapi_1234567890abcdef"


def test_credential_resolution_missing_fails() -> None:
    """Missing credential raises ConfigurationError with actionable message."""
    cfg = ProvidersConfig(providers={"nvidia": ProviderSettings(name="nvidia")})
    # Ensure env var is absent
    with pytest.MonkeyPatch().context() as mp:
        mp.delenv("NVIDIA_API_KEY", raising=False)
        mp.delenv("UNSQL_TEST_NVIDIA_API_KEY", raising=False)
        with pytest.raises(ConfigurationError) as exc_info:
            cfg.resolve_api_key("nvidia")
        assert "no api key found" in str(exc_info.value).lower()


# ==============================================================================
# 4. Model Cache (D-88)
# ==============================================================================


def test_model_cache_lifecycle_and_age_display(tmp_path: Path) -> None:
    """Model cache displays age, checks TTL, and persists atomically (D-88)."""
    now = dt.datetime.now(dt.UTC)
    cache = ModelCache(
        cached_at=now.isoformat(),
        ttl_seconds=3600,
        models={
            "nvidia": [
                ModelCacheEntry(
                    id="nvidia/nemotron-3-ultra-550b-a55b",
                    name="Nemotron 3 Ultra 550B",
                    context_window=32768,
                    supports_structured_output=True,
                ),
            ]
        },
    )

    assert cache.is_expired() is False
    assert cache.age_seconds() >= 0.0
    assert "s ago" in cache.age_human() or "m ago" in cache.age_human()

    # Expired cache
    old_time = now - dt.timedelta(seconds=7200)
    old_cache = ModelCache(
        cached_at=old_time.isoformat(),
        ttl_seconds=3600,
        models={},
    )
    assert old_cache.is_expired() is True
    assert "expired" in old_cache.age_human().lower()

    # Persistence roundtrip
    cache_path = tmp_path / "models.json"
    cache.save(cache_path)
    loaded = ModelCache.load(cache_path)
    assert loaded is not None
    assert "nvidia" in loaded.models
    assert loaded.models["nvidia"][0].id == "nvidia/nemotron-3-ultra-550b-a55b"
    assert loaded.models["nvidia"][0].supports_structured_output is True
