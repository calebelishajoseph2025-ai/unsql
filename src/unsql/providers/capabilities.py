"""Model capability registry and unsupported-model filtering (D-88).

Enforces:
- Safe conservative defaults for uncatalogued models (4096 context, prompt-only, no tools).
- Explicit filtering and rejection reasons for dead, timed-out, non-chat, or deprecated models.
- Conversion of model metadata into normalized ProviderCapabilities.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from unsql.providers.contracts import ProviderCapabilities


class StructuredOutputSuitability(StrEnum):
    """How the model supports structured outputs (D-87, D-88)."""

    JSON_SCHEMA = "json_schema"  # Native json_schema constraint in response_format
    TOOL_CALL = "tool_call"  # Function calling / tool_use constraint
    JSON_MODE = "json_mode"  # response_format: {"type": "json_object"}
    PROMPT_ONLY = "prompt_only"  # Strict prompt conditioning with local validation & repair


class ModelMetadata(BaseModel):
    """Metadata and capability profile for a specific model endpoint (D-88)."""

    model_id: str
    provider_kind: str = "openai-compatible"
    context_window: int = 4096
    max_output_tokens: int = 2048
    structured_suitability: StructuredOutputSuitability = StructuredOutputSuitability.PROMPT_ONLY
    supports_streaming: bool = True
    is_unsupported: bool = False
    unsupported_reason: str | None = None
    extra: dict[str, str] = Field(default_factory=dict)


class ModelCapabilityRegistry:
    """Catalog of known model capabilities with safe fallback for unknown models (D-88)."""

    def __init__(self) -> None:
        self._models: dict[str, ModelMetadata] = {}

    def register(self, metadata: ModelMetadata) -> None:
        """Register or override a model profile in the catalog."""
        self._models[metadata.model_id] = metadata

    def get(self, model_id: str) -> ModelMetadata:
        """Resolve model metadata, falling back to safe conservative defaults if unknown."""
        if model_id in self._models:
            return self._models[model_id]

        # Safe conservative defaults for uncatalogued models (D-88)
        return ModelMetadata(
            model_id=model_id,
            provider_kind="openai-compatible",
            context_window=4096,
            max_output_tokens=2048,
            structured_suitability=StructuredOutputSuitability.PROMPT_ONLY,
            supports_streaming=False,
            is_unsupported=False,
            unsupported_reason=None,
        )

    def is_supported(self, model_id: str) -> tuple[bool, str | None]:
        """Check whether model is supported, returning (is_supported, optional_rejection_reason)."""
        meta = self.get(model_id)
        if meta.is_unsupported:
            return False, meta.unsupported_reason or "Model is not supported by UNSQL."
        return True, None

    def get_capabilities(self, model_id: str) -> ProviderCapabilities:
        """Construct a normalized ProviderCapabilities instance for the model."""
        meta = self.get(model_id)
        supports_structured = meta.structured_suitability in (
            StructuredOutputSuitability.JSON_SCHEMA,
            StructuredOutputSuitability.TOOL_CALL,
        )
        supports_json_mode = meta.structured_suitability in (
            StructuredOutputSuitability.JSON_SCHEMA,
            StructuredOutputSuitability.JSON_MODE,
        )
        supports_tools = meta.structured_suitability == StructuredOutputSuitability.TOOL_CALL

        return ProviderCapabilities(
            supports_structured_output=supports_structured,
            supports_json_mode=supports_json_mode,
            supports_tools=supports_tools,
            supports_streaming=meta.supports_streaming,
            max_context_tokens=meta.context_window,
            max_output_tokens=meta.max_output_tokens,
        )

    @classmethod
    def load_default(cls) -> ModelCapabilityRegistry:
        """Load default capability catalog pre-populated with known models and dead lists."""
        reg = cls()

        # ----------------------------------------------------------------------
        # NVIDIA Tier 1 & 2 models
        # ----------------------------------------------------------------------
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3-ultra-550b-a55b",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="stepfun-ai/step-5-preview",
                provider_kind="openai-compatible",
                context_window=65536,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="poolside/laguna-xs-2.1",
                provider_kind="openai-compatible",
                context_window=65536,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3.5-bolt-e4b",
                provider_kind="openai-compatible",
                context_window=32768,
                max_output_tokens=2048,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3.5-super-vl-120b-a12b",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )

        # ----------------------------------------------------------------------
        # OpenRouter Tier 1 & 2 models
        # ----------------------------------------------------------------------
        reg.register(
            ModelMetadata(
                model_id="dots-studio/dots-3-note-preview:free",
                provider_kind="openai-compatible",
                context_window=512000,
                max_output_tokens=8192,
                structured_suitability=StructuredOutputSuitability.JSON_SCHEMA,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="recursive/flint-v1.0:free",
                provider_kind="openai-compatible",
                context_window=262144,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3-ultra-550b-a55b:free",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="cohere/north-mini-code:free",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3.5-lightning:free",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="nvidia/nemotron-3.5-super-vl:free",
                provider_kind="openai-compatible",
                context_window=131072,
                max_output_tokens=4096,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )

        # ----------------------------------------------------------------------
        # Anthropic models
        # ----------------------------------------------------------------------
        reg.register(
            ModelMetadata(
                model_id="claude-3-5-sonnet-20241022",
                provider_kind="anthropic",
                context_window=200000,
                max_output_tokens=8192,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )
        reg.register(
            ModelMetadata(
                model_id="claude-3-5-haiku-20241022",
                provider_kind="anthropic",
                context_window=200000,
                max_output_tokens=8192,
                structured_suitability=StructuredOutputSuitability.TOOL_CALL,
                supports_streaming=True,
            )
        )

        # ----------------------------------------------------------------------
        # Unsupported / Dead / Timed-out models (from preflight memory)
        # ----------------------------------------------------------------------
        timeout_models = [
            "openai/gpt-oss-20b",
            "z-ai/glm-5.3-flash",
            "deepseek-ai/deepseek-v4.1-flash",
            "meta/llama-3.2-90b-vision-instruct",
            "minimaxai/minimax-m3.1-flash",
        ]
        for m in timeout_models:
            reg.register(
                ModelMetadata(
                    model_id=m,
                    is_unsupported=True,
                    unsupported_reason=f"Model {m} timeout (>90s) in preflight checks.",
                )
            )

        dead_models = [
            "google/diffusiongemma-26b-a4b-it",
            "01-ai/yi-large",
            "ai21labs/jamba-1.5-large-instruct",
            "aisingapore/sea-lion-7b-instruct",
            "bigcode/starcoder2-15b",
            "databricks/dbrx-instruct",
            "deepseek-ai/deepseek-coder-6.7b-instruct",
            "google/codegemma-1.1-7b",
            "google/codegemma-7b",
            "google/gemma-2b",
            "google/gemma-3-12b-it",
            "google/gemma-3-4b-it",
            "google/recurrentgemma-2b",
            "ibm/granite-3.0-3b-a800m-instruct",
            "ibm/granite-3.0-8b-instruct",
            "ibm/granite-34b-code-instruct",
            "ibm/granite-8b-code-instruct",
            "meta/codellama-70b",
            "meta/llama2-70b",
            "meta/llama-3.1-8b-instruct",
            "meta/llama-3.3-70b-instruct",
            "microsoft/phi-3.5-moe-instruct",
            "mistralai/codestral-22b-instruct-v0.1",
            "mistralai/mistral-7b-instruct-v0.3",
            "mistralai/mistral-large",
            "mistralai/mistral-large-2-instruct",
            "liquid/lfm-2.5-2.6b:free",
        ]
        for m in dead_models:
            reg.register(
                ModelMetadata(
                    model_id=m,
                    is_unsupported=True,
                    unsupported_reason=f"Model {m} is deprecated, dead, or unsuitable for SQL.",
                )
            )

        return reg
