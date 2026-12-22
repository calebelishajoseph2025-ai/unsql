"""Unit tests for Managed PostgreSQL flavour capabilities (Packet 23.2, D-165)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.capabilities import MANAGED_POSTGRES_CAPABILITIES, POSTGRES_CAPABILITIES
from unsql.engines.postgres import PostgresFlavourInfo, detect_postgres_flavour


def test_managed_postgres_capabilities_truth() -> None:
    """Managed PostgreSQL declares honest capability truth contrasting with on-premise (D-165)."""
    # Preserved Postgres strengths
    assert MANAGED_POSTGRES_CAPABILITIES.engine_type == "postgres"
    assert MANAGED_POSTGRES_CAPABILITIES.transactions is True
    assert MANAGED_POSTGRES_CAPABILITIES.ddl_transactions is True
    assert MANAGED_POSTGRES_CAPABILITIES.savepoints is True
    assert MANAGED_POSTGRES_CAPABILITIES.preview_rollback_safe is True
    assert MANAGED_POSTGRES_CAPABILITIES.write_observation is True
    assert MANAGED_POSTGRES_CAPABILITIES.read_only_transactions is True

    # Managed service capability differences
    assert MANAGED_POSTGRES_CAPABILITIES.server_side_cursors is False  # pooled connection safety
    assert MANAGED_POSTGRES_CAPABILITIES.is_managed_service is True
    assert MANAGED_POSTGRES_CAPABILITIES.session_state_persistent is False
    assert MANAGED_POSTGRES_CAPABILITIES.superuser_permitted is False


def test_contrast_with_base_postgres_capabilities() -> None:
    """Base on-premise PostgreSQL allows superuser and server-side cursors; managed does not."""
    assert POSTGRES_CAPABILITIES.server_side_cursors is True
    assert POSTGRES_CAPABILITIES.is_managed_service is False
    assert POSTGRES_CAPABILITIES.session_state_persistent is True
    assert POSTGRES_CAPABILITIES.superuser_permitted is True

    assert MANAGED_POSTGRES_CAPABILITIES.server_side_cursors is False
    assert MANAGED_POSTGRES_CAPABILITIES.is_managed_service is True
    assert MANAGED_POSTGRES_CAPABILITIES.session_state_persistent is False
    assert MANAGED_POSTGRES_CAPABILITIES.superuser_permitted is False


def test_capabilities_supports_and_require() -> None:
    """Capability query and assertion methods function as expected (INV-09)."""
    assert MANAGED_POSTGRES_CAPABILITIES.supports("ddl_transactions") is True
    assert MANAGED_POSTGRES_CAPABILITIES.supports("server_side_cursors") is False

    MANAGED_POSTGRES_CAPABILITIES.require("ddl_transactions", "table_creation")

    with pytest.raises(PolicyError) as exc_info:
        MANAGED_POSTGRES_CAPABILITIES.require("server_side_cursors", "cursor_streaming")
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED


def test_detect_postgres_flavour_managed_non_super() -> None:
    """detect_postgres_flavour identifies managed non-superuser service."""
    mock_conn = MagicMock()
    mock_conn.info.host = "ep-test-compute.us-east-2.aws.neon.tech"
    mock_conn.pgconn.ssl_in_use = True

    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {"usename": "unsql_test_user", "usesuper": False},  # pg_user query
        {"version": "PostgreSQL 18.6 on aarch64"},  # version query
    ]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    flavour = detect_postgres_flavour(mock_conn)
    assert isinstance(flavour, PostgresFlavourInfo)
    assert flavour.is_managed is True
    assert flavour.is_superuser is False
    assert flavour.user == "unsql_test_user"
    assert flavour.session_state_persistent is False


def test_detect_postgres_flavour_refuses_superuser(monkeypatch: pytest.MonkeyPatch) -> None:
    """detect_postgres_flavour refuses superuser role on managed target per D-165."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_SUPERUSER", raising=False)

    mock_conn = MagicMock()
    mock_conn.info.host = "ep-test-compute.us-east-2.aws.neon.tech"
    mock_conn.pgconn.ssl_in_use = True

    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {"usename": "postgres", "usesuper": True},
        {"version": "PostgreSQL 18.6 on aarch64"},
    ]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    with pytest.raises(PolicyError) as exc_info:
        detect_postgres_flavour(mock_conn)
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "Refused superuser role" in exc_info.value.message
