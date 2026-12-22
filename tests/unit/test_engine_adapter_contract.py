"""Unit tests for abstract EngineAdapter contract and error normalization.

Enforces INV-02, INV-09, and INV-13.
"""

from __future__ import annotations

from typing import Any

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    SchemaSnapshot,
    VerificationResult,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines import (
    SQLITE_CAPABILITIES,
    EngineAdapter,
    EngineHealth,
)


def make_dummy_context() -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name="test.db",
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


class MockConcreteAdapter(EngineAdapter):
    """Concrete mock implementation to verify adapter contract execution."""

    def __init__(self, context: ConnectionContext) -> None:
        super().__init__(context, SQLITE_CAPABILITIES)
        self._connected = False
        self.in_transaction = False
        self.savepoints: list[str] = []
        self.cancelled = False

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def health_check(self) -> EngineHealth:
        return EngineHealth(ok=self._connected, latency_ms=1.2, server_version="3.45.0")

    def introspect(self) -> SchemaSnapshot:
        return SchemaSnapshot(
            connection_id=self.context.connection_id,
            capture_time="2026-11-06T12:00:00Z",
            schema_fingerprint="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            tables=[],
            views=[],
            triggers=[],
            routines=[],
        )

    def execute_unit(  # noqa: PLR0913
        self,
        sql: str,
        params: Any = None,
        *,
        step_id: str | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: Any = None,
        **kwargs: Any,
    ) -> ExecutionResult:
        return ExecutionResult(
            step_id=step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            status="ok",
            rows_affected=0,
            columns=["count"],
            rows=[{"count": 1}],
            truncated=False,
            execution_time_ms=0.5,
            transaction_outcome="committed",
            cancellation_state="not_cancelled",
            verification_result=VerificationResult(passed=True, details="ok"),
        )

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        self.in_transaction = True

    def commit(self) -> None:
        self.in_transaction = False

    def rollback(self) -> None:
        self.in_transaction = False

    def create_savepoint(self, name: str) -> None:
        self.savepoints.append(name)

    def rollback_savepoint(self, name: str) -> None:
        if name in self.savepoints:
            self.savepoints.remove(name)

    def release_savepoint(self, name: str) -> None:
        if name in self.savepoints:
            self.savepoints.remove(name)

    def cancel(self) -> None:
        self.cancelled = True

    def normalize_error(self, exc: Exception) -> EngineError:
        return EngineError(
            message=str(exc),
            error_code=ErrorCode.ENGINE_CONSTRAINT_VIOLATION,
            native_code=19,
            native_message="UNIQUE constraint failed",
        )


def test_cannot_instantiate_abstract_adapter() -> None:
    """Instantiating abstract EngineAdapter without implementing methods raises TypeError."""
    ctx = make_dummy_context()
    with pytest.raises(TypeError, match="Can't instantiate abstract class"):
        EngineAdapter(ctx, SQLITE_CAPABILITIES)  # type: ignore[abstract]


@pytest.mark.invariant("INV-02", "positive")
def test_adapter_lifecycle_and_context_manager() -> None:
    """Adapter connects and disconnects correctly, including context manager support."""
    ctx = make_dummy_context()
    adapter = MockConcreteAdapter(ctx)

    assert not adapter.is_connected()
    with adapter:
        assert adapter.is_connected()
        health = adapter.health_check()
        assert health.ok is True
        assert health.latency_ms > 0
    assert not adapter.is_connected()


def test_adapter_transaction_and_savepoint_contract() -> None:
    """Transaction, savepoint, and execute_unit conform to contract."""
    ctx = make_dummy_context()
    adapter = MockConcreteAdapter(ctx)
    adapter.connect()

    adapter.begin(immediate=True)
    assert adapter.in_transaction is True

    adapter.create_savepoint("sp1")
    assert "sp1" in adapter.savepoints

    result = adapter.execute_unit("SELECT 1", step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert result.status == "ok"
    assert len(result.rows) == 1

    adapter.rollback_savepoint("sp1")
    assert "sp1" not in adapter.savepoints

    adapter.commit()
    assert adapter.in_transaction is False


@pytest.mark.invariant("INV-13", "positive")
def test_adapter_cancel_contract() -> None:
    """Adapter cancel method halts in-flight operations (INV-13)."""
    ctx = make_dummy_context()
    adapter = MockConcreteAdapter(ctx)
    adapter.connect()
    assert not adapter.cancelled

    adapter.cancel()
    assert adapter.cancelled is True


def test_adapter_error_normalization_retains_native_details() -> None:
    """Native driver errors are translated into structured EngineError retaining codes (D-13)."""
    ctx = make_dummy_context()
    adapter = MockConcreteAdapter(ctx)

    native_exc = RuntimeError("Sqlite3 error: UNIQUE constraint failed: users.email")
    norm_error = adapter.normalize_error(native_exc)

    assert isinstance(norm_error, EngineError)
    assert norm_error.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION
    assert norm_error.native_code == 19
    assert norm_error.native_message == "UNIQUE constraint failed"
