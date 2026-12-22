"""Unit tests for engine capabilities model and INV-09 enforcement."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from unsql.domain.errors import PolicyError
from unsql.engines import (
    MYSQL_CAPABILITIES,
    ORACLE_CAPABILITIES,
    POSTGRES_CAPABILITIES,
    SQLITE_CAPABILITIES,
)


@pytest.mark.invariant("INV-09", "positive")
def test_sqlite_capabilities_declared_explicitly() -> None:
    """SQLite capability flags match explicit engine model (INV-09)."""
    caps = SQLITE_CAPABILITIES
    assert caps.engine_type == "sqlite"
    assert caps.transactions is True
    assert caps.savepoints is True
    assert caps.ddl_transactions is True
    assert caps.preview_rollback_safe is True
    assert caps.read_only_transactions is True
    assert caps.cancellation is True
    assert "qmark" in caps.parameter_styles
    assert "named" in caps.parameter_styles
    assert caps.supports("transactions") is True
    assert caps.supports("ddl_transactions") is True


@pytest.mark.invariant("INV-09", "positive")
def test_postgres_and_mysql_capabilities_distinctions() -> None:
    """PostgreSQL supports DDL rollback; MySQL does not (INV-09)."""
    assert POSTGRES_CAPABILITIES.ddl_transactions is True
    assert MYSQL_CAPABILITIES.ddl_transactions is False
    assert MYSQL_CAPABILITIES.preview_rollback_safe is False


@pytest.mark.invariant("INV-09", "negative")
def test_require_unsupported_capability_fails_closed() -> None:
    """Requiring an unsupported capability raises PolicyError fail-closed (INV-09)."""
    # MySQL does not support transactional DDL
    with pytest.raises(
        PolicyError, match="does not support required capability 'ddl_transactions'"
    ):
        MYSQL_CAPABILITIES.require(
            "ddl_transactions", operation_name="Transactional schema migration"
        )

    # Oracle does not support safe preview rollback (D-131)
    with pytest.raises(
        PolicyError, match="does not support required capability 'preview_rollback_safe'"
    ):
        ORACLE_CAPABILITIES.require("preview_rollback_safe", operation_name="Write dry run")


@pytest.mark.invariant("INV-09", "negative")
def test_unknown_capability_fails_closed() -> None:
    """Unknown capability names default to unsupported and fail closed (INV-09)."""
    caps = SQLITE_CAPABILITIES
    assert caps.supports("telepathic_query_optimization") is False
    with pytest.raises(PolicyError, match="does not support required capability"):
        caps.require("telepathic_query_optimization")


def test_capabilities_model_immutability() -> None:
    """Capabilities model is frozen and rejects mutation."""
    caps = SQLITE_CAPABILITIES
    with pytest.raises(ValidationError):
        caps.transactions = False
