"""Error taxonomy and structured exception hierarchy (D-13).

Root: UnsqlError
Subtypes:
- ValidationError
- AnalysisError
- PolicyError
- EngineError
- ProviderError
- InternalError
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """Canonical machine-readable error codes."""

    # Validation errors
    VALIDATION_SCHEMA_INVALID = "ERR_VALIDATION_SCHEMA_INVALID"
    VALIDATION_PARAMETER_MISMATCH = "ERR_VALIDATION_PARAMETER_MISMATCH"
    VALIDATION_DIALECT_UNSUPPORTED = "ERR_VALIDATION_DIALECT_UNSUPPORTED"
    VALIDATION_EMPTY_STATEMENT = "ERR_VALIDATION_EMPTY_STATEMENT"
    VALIDATION_MULTI_STATEMENT = "ERR_VALIDATION_MULTI_STATEMENT"

    # Configuration errors
    CONFIG_INVALID = "ERR_CONFIG_INVALID"
    CONFIG_PLAINTEXT_SECRET = "ERR_CONFIG_PLAINTEXT_SECRET"  # noqa: S105
    CONFIG_MIGRATION_FAILED = "ERR_CONFIG_MIGRATION_FAILED"

    # Analysis errors
    ANALYSIS_UNPARSEABLE = "ERR_ANALYSIS_UNPARSEABLE"
    ANALYSIS_UNSUPPORTED_CONSTRUCT = "ERR_ANALYSIS_UNSUPPORTED_CONSTRUCT"
    ANALYSIS_AMBIGUOUS_TARGET = "ERR_ANALYSIS_AMBIGUOUS_TARGET"
    ANALYSIS_SCHEMA_DRIFT = "ERR_ANALYSIS_SCHEMA_DRIFT"

    # Policy errors
    POLICY_DENIED = "ERR_POLICY_DENIED"
    POLICY_APPROVAL_REQUIRED = "ERR_POLICY_APPROVAL_REQUIRED"
    POLICY_APPROVAL_EXPIRED = "ERR_POLICY_APPROVAL_EXPIRED"
    POLICY_FINGERPRINT_MISMATCH = "ERR_POLICY_FINGERPRINT_MISMATCH"

    # Engine errors
    ENGINE_CONNECT_FAILED = "ERR_ENGINE_CONNECT_FAILED"
    ENGINE_LOCK_TIMEOUT = "ERR_ENGINE_LOCK_TIMEOUT"
    ENGINE_CONSTRAINT_VIOLATION = "ERR_ENGINE_CONSTRAINT_VIOLATION"
    ENGINE_TIMEOUT = "ERR_ENGINE_TIMEOUT"
    ENGINE_CANCELLED = "ERR_ENGINE_CANCELLED"
    ENGINE_UNKNOWN_OUTCOME = "ERR_ENGINE_UNKNOWN_OUTCOME"

    # Provider errors
    PROVIDER_RATE_LIMIT = "ERR_PROVIDER_RATE_LIMIT"
    PROVIDER_QUOTA_EXCEEDED = "ERR_PROVIDER_QUOTA_EXCEEDED"
    PROVIDER_INVALID_RESPONSE = "ERR_PROVIDER_INVALID_RESPONSE"
    PROVIDER_CONTEXT_LENGTH = "ERR_PROVIDER_CONTEXT_LENGTH"
    PROVIDER_CALL_CAP_REACHED = "ERR_PROVIDER_CALL_CAP_REACHED"
    PROVIDER_AUTH_FAILED = "ERR_PROVIDER_AUTH_FAILED"
    PROVIDER_TIMEOUT = "ERR_PROVIDER_TIMEOUT"
    PROVIDER_UNAVAILABLE = "ERR_PROVIDER_UNAVAILABLE"
    PROVIDER_BILLING_ERROR = "ERR_PROVIDER_BILLING_ERROR"
    PROVIDER_CANCELLED = "ERR_PROVIDER_CANCELLED"

    # Internal errors
    INTERNAL_INVARIANT_VIOLATION = "ERR_INTERNAL_INVARIANT_VIOLATION"
    INTERNAL_STATE_VIOLATION = "ERR_INTERNAL_STATE_VIOLATION"
    INTERNAL_REDACTOR_REQUIRED = "ERR_INTERNAL_REDACTOR_REQUIRED"
    INTERNAL_UNEXPECTED = "ERR_INTERNAL_UNEXPECTED"

    # Runtime / Verification errors (D-84, INV-11)
    RUNTIME_VERIFICATION_FAILED = "ERR_RUNTIME_VERIFICATION_FAILED"


class UnsqlError(Exception):
    """Base exception for all UNSQL domain and runtime errors."""

    def __init__(  # noqa: PLR0913
        self,
        message: str,
        error_code: ErrorCode,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        *,
        native_code: int | str | None = None,
        native_message: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.details = details or {}
        self.retryable = retryable
        self.native_code = native_code
        self.native_message = native_message

    def to_dict(self) -> dict[str, Any]:
        """Convert error to a serializable dictionary representation."""
        data: dict[str, Any] = {
            "error_code": self.error_code.value,
            "message": self.message,
            "details": self.details,
            "retryable": self.retryable,
        }
        if self.native_code is not None:
            data["native_code"] = self.native_code
        if self.native_message is not None:
            data["native_message"] = self.native_message
        return data


class ValidationError(UnsqlError):
    """Input, parameter, schema, or dialect validation failure."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.VALIDATION_SCHEMA_INVALID,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class ConfigurationError(UnsqlError):
    """Configuration loading, validation, secret reference, or migration failure (D-33, D-69)."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.CONFIG_INVALID,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class AnalysisError(UnsqlError):
    """SQL analysis, parsing, or resource extraction failure."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.ANALYSIS_UNPARSEABLE,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class PolicyError(UnsqlError):
    """Policy evaluation, risk gate, or approval authorization failure."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.POLICY_DENIED,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class EngineError(UnsqlError):
    """Database connection, execution, locking, or constraint failure."""

    def __init__(  # noqa: PLR0913
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.ENGINE_CONNECT_FAILED,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        *,
        native_code: int | str | None = None,
        native_message: str | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code,
            details,
            retryable,
            native_code=native_code,
            native_message=native_message,
        )


class ProviderError(UnsqlError):
    """AI model provider communication, rate-limit, or response schema failure."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.PROVIDER_INVALID_RESPONSE,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class InternalError(UnsqlError):
    """Unexpected internal error or invariant violation."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.INTERNAL_INVARIANT_VIOLATION,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, error_code, details, retryable)


class RedactorRequired(InternalError):
    """Raised when an EventBus is initialized without a Redactor (D-156)."""

    def __init__(
        self,
        message: str = "EventBus requires a redactor to be supplied (D-156)",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            error_code=ErrorCode.INTERNAL_REDACTOR_REQUIRED,
            details=details,
        )


class VerificationError(UnsqlError):
    """Raised when postcondition verification fails (D-84, INV-11)."""

    def __init__(  # noqa: PLR0913
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.RUNTIME_VERIFICATION_FAILED,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        *,
        native_code: int | str | None = None,
        native_message: str | None = None,
        failures: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code=error_code,
            details=details,
            retryable=retryable,
            native_code=native_code,
            native_message=native_message,
        )
        self.failures = failures or []
