"""Provider-neutral LLM client abstractions, prompt builders, and parsers (Rank 2).

Governed by D-85: The provider layer never executes SQL and never imports the engines package.
"""

from __future__ import annotations

from unsql.providers.adapters import (
    AnthropicAdapter,
    OpenAICompatibleAdapter,
    resolve_provider_for_model,
)
from unsql.providers.base import ProviderAdapter
from unsql.providers.capabilities import (
    ModelCapabilityRegistry,
    ModelMetadata,
    StructuredOutputSuitability,
)
from unsql.providers.config import (
    ModelCache,
    ModelCacheEntry,
    ModelSelection,
    ProviderKind,
    ProvidersConfig,
    ProviderSettings,
)
from unsql.providers.context import (
    ContextBudgeter,
    ModelInvisibleObjectsFilter,
    PromptInjectionDelimiter,
    ResultMinimizer,
    SchemaMinimizer,
)
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
    ToolCall,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderCancelledError,
    ProviderContextLengthError,
    ProviderError,
    ProviderFormatError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from unsql.providers.reliability import (
    BackoffPolicy,
    CancellationToken,
    CircuitBreaker,
    CircuitBreakerState,
    ReliableCaller,
)
from unsql.providers.testing import (
    LiveCallLedger,
    LocalHTTPFailureServer,
    ScriptedProvider,
)
from unsql.providers.validator import (
    StructuredOutputValidator,
    extract_json_from_text,
    validate_structured_output,
)

__all__ = [
    "AnthropicAdapter",
    "BackoffPolicy",
    "CancellationToken",
    "ChatMessage",
    "CircuitBreaker",
    "CircuitBreakerState",
    "ContextBudgeter",
    "FinishReason",
    "GenerationRequest",
    "LiveCallLedger",
    "LocalHTTPFailureServer",
    "MessageRole",
    "ModelCache",
    "ModelCacheEntry",
    "ModelCapabilityRegistry",
    "ModelInvisibleObjectsFilter",
    "ModelMetadata",
    "ModelSelection",
    "OpenAICompatibleAdapter",
    "PromptInjectionDelimiter",
    "ProviderAdapter",
    "ProviderAuthError",
    "ProviderBillingError",
    "ProviderCancelledError",
    "ProviderCapabilities",
    "ProviderContextLengthError",
    "ProviderError",
    "ProviderFormatError",
    "ProviderKind",
    "ProviderRateLimitError",
    "ProviderResponse",
    "ProviderSettings",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "ProvidersConfig",
    "ReliableCaller",
    "ResultMinimizer",
    "SchemaMinimizer",
    "ScriptedProvider",
    "StreamEvent",
    "StreamEventType",
    "StructuredOutputSuitability",
    "StructuredOutputValidator",
    "TokenUsage",
    "ToolCall",
    "extract_json_from_text",
    "resolve_provider_for_model",
    "validate_structured_output",
]
