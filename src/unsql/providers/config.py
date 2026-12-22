"""Provider and model configuration, credential resolution, and model cache (D-40, D-85, D-88).

Strict invariants:
- INV-14: No default provider and no default model; both must be set explicitly.
- INV-14: No silent fallback when active provider/model is missing or fails.
- D-40 / D-85: Credential resolution order: session override > secret ref > standard env var.
- D-88: User-level model cache showing its age and refreshed only explicitly.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from enum import StrEnum
from pathlib import Path

import platformdirs
from pydantic import BaseModel, Field

from unsql.config.loader import resolve_secret_reference
from unsql.domain.errors import ConfigurationError, ErrorCode

SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600


class ProviderKind(StrEnum):
    """Supported provider communication protocols (D-85)."""

    OPENAI_COMPATIBLE = "openai-compatible"
    ANTHROPIC = "anthropic"


STANDARD_ENV_KEYS: dict[str, list[str]] = {
    "nvidia": ["NVIDIA_API_KEY", "UNSQL_TEST_NVIDIA_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY", "UNSQL_TEST_OPENROUTER_API_KEY"],
    "openai": ["OPENAI_API_KEY", "UNSQL_TEST_OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY", "UNSQL_TEST_ANTHROPIC_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "UNSQL_TEST_GEMINI_API_KEY"],
}


class ProviderSettings(BaseModel):
    """Configuration for an individual named LLM provider endpoint."""

    name: str
    kind: ProviderKind = ProviderKind.OPENAI_COMPATIBLE
    base_url: str | None = None
    api_key_ref: str | None = None  # e.g., 'env:NVIDIA_API_KEY' or 'keyring:unsql/nvidia'
    api_key: str | None = None  # In-memory session override (never saved to disk)
    timeout_seconds: float = Field(
        default_factory=lambda: float(os.getenv("UNSQL_PROVIDER_TIMEOUT", "300.0"))
    )
    max_retries: int = 3
    headers: dict[str, str] = Field(default_factory=dict)


class ModelSelection(BaseModel):
    """Explicitly selected provider and model target (INV-14, D-85)."""

    provider: str
    model: str

    @classmethod
    def from_string(cls, value: str) -> ModelSelection:
        """Parse 'provider/model' string (e.g. 'nvidia/nemotron-3-ultra-550b-a55b')."""
        val = value.strip()
        if "/" not in val:
            msg = (
                f"Invalid active model format '{value}'. Expected 'provider/model' "
                "(e.g., 'nvidia/nemotron-3-ultra-550b-a55b'). Invariant 14 requires explicit model."
            )
            raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_INVALID)
        provider, model = val.split("/", 1)
        if not provider or not model:
            msg = (
                f"Invalid active model format '{value}'. Provider and model must both be non-empty."
            )
            raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_INVALID)
        return cls(provider=provider, model=model)


class ProvidersConfig(BaseModel):
    """Multi-provider container with active selection resolution and credential indirection."""

    active_model: str | None = None  # e.g. 'nvidia/nemotron-3-ultra-550b-a55b'
    providers: dict[str, ProviderSettings] = Field(default_factory=dict)

    def resolve_active_selection(self, session_override: str | None = None) -> ModelSelection:
        """Resolve current active model target, enforcing INV-14."""
        target_str = session_override or self.active_model
        if not target_str:
            msg = (
                "No active AI model configured. Invariant 14 requires "
                "explicit provider and model configuration."
            )
            raise ConfigurationError(msg, error_code=ErrorCode.CONFIG_INVALID)

        selection = ModelSelection.from_string(target_str)
        if selection.provider not in self.providers and selection.provider not in STANDARD_ENV_KEYS:
            raise ConfigurationError(
                f"Configured provider '{selection.provider}' is not defined. "
                "No silent fallback allowed (INV-14).",
                error_code=ErrorCode.CONFIG_INVALID,
            )

        return selection

    def resolve_api_key(self, provider_name: str, session_key: str | None = None) -> str:
        """Resolve API key using strict hierarchy: session override > secret ref > env var."""
        # 1. Session key override
        if session_key:
            return session_key

        settings = self.providers.get(provider_name)

        # 2. In-memory injected api_key
        if settings and settings.api_key:
            return settings.api_key

        # 3. Secret reference in config (keyring: or env:)
        if settings and settings.api_key_ref:
            return resolve_secret_reference(settings.api_key_ref)

        # 4. Standard environment variables
        env_candidates = STANDARD_ENV_KEYS.get(
            provider_name.lower(),
            [f"{provider_name.upper()}_API_KEY"],
        )
        for var_name in env_candidates:
            val = os.environ.get(var_name)
            if val and val.strip():
                return val.strip()

        raise ConfigurationError(
            f"No API key found for provider '{provider_name}'. "
            f"Set {env_candidates[0]} or configure api_key_ref (D-40, D-85).",
            error_code=ErrorCode.CONFIG_INVALID,
        )


class ModelCacheEntry(BaseModel):
    """Cached metadata for a provider model endpoint."""

    id: str
    name: str | None = None
    context_window: int = 4096
    max_output_tokens: int = 2048
    supports_structured_output: bool = False


class ModelCache(BaseModel):
    """User-level model list cache with explicit TTL and age inspection (D-88)."""

    cached_at: str  # ISO 8601 UTC string
    ttl_seconds: int = 86400  # Default 24 hours
    models: dict[str, list[ModelCacheEntry]] = Field(default_factory=dict)

    @classmethod
    def get_default_path(cls) -> Path:
        """Default user cache file path."""
        cache_dir = Path(platformdirs.user_cache_dir("unsql", appauthor=False))
        return cache_dir / "models.json"

    def age_seconds(self) -> float:
        """Elapsed seconds since cache timestamp."""
        try:
            cached_dt = dt.datetime.fromisoformat(self.cached_at)
            now = dt.datetime.now(dt.UTC)
            return max(0.0, (now - cached_dt).total_seconds())
        except Exception:
            return float(self.ttl_seconds + 1)

    def is_expired(self) -> bool:
        """Return True if cached entries have exceeded TTL."""
        return self.age_seconds() > self.ttl_seconds

    def age_human(self) -> str:
        """Format cache age for user inspection (D-88)."""
        age = self.age_seconds()
        if self.is_expired():
            return f"Expired ({int(age // SECONDS_PER_HOUR)}h ago)"
        if age < SECONDS_PER_MINUTE:
            return f"{int(age)}s ago"
        if age < SECONDS_PER_HOUR:
            return f"{int(age // SECONDS_PER_MINUTE)}m ago"
        hours = int(age // SECONDS_PER_HOUR)
        minutes = int((age % SECONDS_PER_HOUR) // SECONDS_PER_MINUTE)
        return f"{hours}h {minutes}m ago"

    def save(self, path: Path | None = None) -> None:
        """Atomically persist cache to disk."""
        target = path or self.get_default_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        data = self.model_dump()
        tmp_fd, tmp_path_str = tempfile.mkstemp(
            dir=target.parent,
            prefix="models_",
            suffix=".tmp",
        )
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_path_str, target)

    @classmethod
    def load(cls, path: Path | None = None) -> ModelCache | None:
        """Load cached model entries from disk."""
        target = path or cls.get_default_path()
        if not target.is_file():
            return None
        try:
            with open(target, encoding="utf-8") as f:
                data = json.load(f)
            return cls.model_validate(data)
        except Exception:
            return None
