"""Unit tests for domain error taxonomy, execution outcomes, and Result types (D-13)."""

from __future__ import annotations

import pytest

from unsql.domain.errors import (
    EngineError,
    ErrorCode,
    PolicyError,
    ProviderError,
    UnsqlError,
    ValidationError,
)
from unsql.domain.results import ExecutionOutcome, Failure, Result, Success


def test_result_success_and_failure() -> None:
    res_ok: Result[int, str] = Success(42)
    assert res_ok.is_ok
    assert not res_ok.is_err
    assert res_ok.unwrap() == 42

    res_err: Result[int, str] = Failure("boom")
    assert not res_err.is_ok
    assert res_err.is_err
    assert res_err.error == "boom"
    with pytest.raises(ValueError, match="Called unwrap on Failure: boom"):
        res_err.unwrap()


def test_execution_outcomes() -> None:
    assert ExecutionOutcome.SUCCESS.value == "Success"
    assert ExecutionOutcome.FAILED.value == "Failed"
    assert ExecutionOutcome.CANCELLED.value == "Cancelled"
    assert ExecutionOutcome.UNKNOWN.value == "Unknown"

    assert ExecutionOutcome.SUCCESS.is_terminal
    assert ExecutionOutcome.FAILED.is_terminal
    assert ExecutionOutcome.CANCELLED.is_terminal
    assert ExecutionOutcome.UNKNOWN.is_terminal


def test_error_hierarchy_and_attributes() -> None:
    err = PolicyError(
        message="Write operation denied by rule",
        error_code=ErrorCode.POLICY_DENIED,
        details={"rule": "require_select_only"},
        retryable=False,
    )
    assert isinstance(err, UnsqlError)
    assert err.error_code == ErrorCode.POLICY_DENIED
    assert err.message == "Write operation denied by rule"
    assert err.details == {"rule": "require_select_only"}
    assert not err.retryable


def test_engine_error_preserves_native_attributes() -> None:
    err = EngineError(
        message="Lock timeout on sqlite db",
        error_code=ErrorCode.ENGINE_LOCK_TIMEOUT,
        native_code=5,
        native_message="database is locked",
        retryable=True,
    )
    assert isinstance(err, UnsqlError)
    assert err.native_code == 5
    assert err.native_message == "database is locked"
    assert err.retryable


def test_validation_and_provider_errors() -> None:
    val_err = ValidationError(
        "Multi-statement query rejected", ErrorCode.VALIDATION_MULTI_STATEMENT
    )
    assert val_err.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT
    assert not val_err.retryable

    prov_err = ProviderError("Rate limit reached", ErrorCode.PROVIDER_RATE_LIMIT, retryable=True)
    assert prov_err.retryable
    assert prov_err.error_code == ErrorCode.PROVIDER_RATE_LIMIT
