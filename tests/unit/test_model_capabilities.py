"""Unit tests for Phase 4 Packet 4.7: Model Capability Registry (D-88).

Tests:
- Known models return verified capabilities (context window, output tokens, structured output mode).
- Uncatalogued unknown models return safe conservative defaults (4096 context, prompt-only).
- Explicitly unsupported or dead models fail is_supported check with a diagnostic reason.
- Programmatic registration and custom configuration overrides.
- Mapping ModelMetadata to ProviderCapabilities.
"""

from __future__ import annotations

from unsql.providers.capabilities import (
    ModelCapabilityRegistry,
    ModelMetadata,
    StructuredOutputSuitability,
)
from unsql.providers.contracts import ProviderCapabilities


def test_known_model_capabilities() -> None:
    """Known Tier-1 model resolves with accurate context size and structured output mode."""
    registry = ModelCapabilityRegistry.load_default()

    meta = registry.get("nvidia/nemotron-3-ultra-550b-a55b")
    assert meta.context_window >= 32768
    assert meta.structured_suitability in (
        StructuredOutputSuitability.JSON_SCHEMA,
        StructuredOutputSuitability.TOOL_CALL,
    )
    assert meta.is_unsupported is False

    caps = registry.get_capabilities("nvidia/nemotron-3-ultra-550b-a55b")
    assert isinstance(caps, ProviderCapabilities)
    assert caps.max_context_tokens >= 32768
    assert caps.supports_streaming is True


def test_uncatalogued_model_conservative_defaults() -> None:
    """Uncatalogued model returns safe conservative defaults (D-88)."""
    registry = ModelCapabilityRegistry.load_default()

    meta = registry.get("some-brand-new-ai-org/unknown-model-v9")
    assert meta.context_window == 4096
    assert meta.max_output_tokens == 2048
    assert meta.structured_suitability == StructuredOutputSuitability.PROMPT_ONLY
    assert meta.is_unsupported is False

    caps = registry.get_capabilities("some-brand-new-ai-org/unknown-model-v9")
    assert caps.max_context_tokens == 4096
    assert caps.supports_structured_output is False
    assert caps.supports_tools is False


def test_unsupported_model_filtering() -> None:
    """Known dead, non-chat, or vendor-deprecated models are marked unsupported with reasons."""
    registry = ModelCapabilityRegistry.load_default()

    # Preflight memory records gpt-oss-20b as timed-out 90s model
    is_ok, reason = registry.is_supported("openai/gpt-oss-20b")
    assert is_ok is False
    assert reason is not None
    assert "timeout" in reason.lower() or "unsupported" in reason.lower()

    # Dead 404/410 model
    is_ok_dead, reason_dead = registry.is_supported("google/diffusiongemma-26b-a4b-it")
    assert is_ok_dead is False
    assert reason_dead is not None


def test_custom_registration_and_override() -> None:
    """Custom models can be registered and existing entries overridden."""
    registry = ModelCapabilityRegistry()

    custom = ModelMetadata(
        model_id="local-custom/sql-specialist-8b",
        context_window=65536,
        max_output_tokens=4096,
        structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
        supports_streaming=True,
    )
    registry.register(custom)

    meta = registry.get("local-custom/sql-specialist-8b")
    assert meta.context_window == 65536
    assert meta.structured_suitability == StructuredOutputSuitability.JSON_SCHEMA

    caps = registry.get_capabilities("local-custom/sql-specialist-8b")
    assert caps.supports_structured_output is True
    assert caps.max_context_tokens == 65536
