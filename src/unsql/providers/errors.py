"""Provider-specific error taxonomy and failure classifications (D-40, D-86, D-166, D-167).

Categorizes model provider failures into:
- Authentication / authorization failures (non-retryable)
- Rate limits with optional Retry-After parsing (retryable)
- Quota depletion and billing failures (non-retryable hard stop per D-166/D-167)
- Transient transport timeouts and server 5xx errors (retryable with jitter)
- Response formatting and schema validation failures (repaired or rejected)
- Cancellation signals
"""

from __future__ import annotations

from typing import Any

from unsql.domain.errors import ErrorCode, ProviderError


class ProviderAuthError(ProviderError):
    """Authentication or authorization failure (e.g., HTTP 401 Unauthorized or 403 Forbidden)."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_AUTH_FAILED,
            details=details,
            retryable=False,
        )


class ProviderRateLimitError(ProviderError):
    """Rate limit exceeded (HTTP 429), optionally providing Retry-After seconds (D-86)."""

    def __init__(
        self,
        message: str,
        retry_after: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged_details = dict(details or {})
        if retry_after is not None:
            merged_details["retry_after"] = retry_after
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_RATE_LIMIT,
            details=merged_details,
            retryable=True,
        )
        self.retry_after = retry_after


class ProviderBillingError(ProviderError):
    """Credit exhausted, billing inactive, or HTTP 402 Payment Required (D-166, D-167).

    This exception triggers an immediate hard stop. UNSQL never pays for models.
    """

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_BILLING_ERROR,
            details=details,
            retryable=False,
        )


class ProviderContextLengthError(ProviderError):
    """Prompt tokens exceed the provider or model context window."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_CONTEXT_LENGTH,
            details=details,
            retryable=False,
        )


class ProviderTimeoutError(ProviderError):
    """Connect, read, or idle stream timeout (D-86)."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_TIMEOUT,
            details=details,
            retryable=True,
        )


class ProviderUnavailableError(ProviderError):
    """Provider server error (HTTP 500, 502, 503, 504) or network dropped."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_UNAVAILABLE,
            details=details,
            retryable=True,
        )


class ProviderFormatError(ProviderError):
    """Model output violates requested schema, is truncated, or cannot be parsed."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_INVALID_RESPONSE,
            details=details,
            retryable=False,
        )


class ProviderCancelledError(ProviderError):
    """Request was cancelled by caller, timeout, or interrupt (D-86)."""

    def __init__(
        self,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.PROVIDER_CANCELLED,
            details=details,
            retryable=False,
        )
