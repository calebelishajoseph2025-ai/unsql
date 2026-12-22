"""Integration tests for Managed PostgreSQL privilege controls (Packet 23.7, D-165)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unsql.domain.errors import ErrorCode
from unsql.engines.postgres import (
    ManagedPostgresEngineAdapter,
    parse_managed_pg_dsn,
)


def get_live_managed_pg_dsn() -> str | None:
    if os.environ.get("UNSQL_TEST_MANAGED_PG_DSN"):
        return os.environ["UNSQL_TEST_MANAGED_PG_DSN"]

    for path in (Path(".env"), Path("tests/docker/.env")):
        if path.exists():
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                cleaned = raw_line.strip()
                if cleaned.startswith("UNSQL_TEST_MANAGED_PG_DSN=") and not cleaned.startswith("#"):
                    val = cleaned.split("=", 1)[1].strip()
                    if val:
                        return val
    return None


LIVE_DSN = get_live_managed_pg_dsn()
pytestmark = pytest.mark.skipif(
    not LIVE_DSN,
    reason="UNSQL_TEST_MANAGED_PG_DSN not configured",
)


def test_native_read_only_mode_denies_insert() -> None:
    """When read_only is enabled, PostgreSQL server natively rejects INSERT with SQLSTATE 25006."""
    assert LIVE_DSN is not None
    config = parse_managed_pg_dsn(LIVE_DSN)

    # Pre-create test table using read-write session
    rw_ctx = config.to_connection_context(read_only=False)
    rw_adapter = ManagedPostgresEngineAdapter(rw_ctx)
    rw_adapter.connect()
    rw_adapter.execute_unit(
        "CREATE TABLE IF NOT EXISTS _live_ro_test (id INT PRIMARY KEY, val TEXT);",
        _ticket_verified=True,
    )
    rw_adapter.disconnect()

    # Now connect with read_only=True
    ro_ctx = config.to_connection_context(read_only=True)
    ro_adapter = ManagedPostgresEngineAdapter(ro_ctx)
    ro_adapter.connect()

    try:
        # SELECT is permitted
        res_sel = ro_adapter.execute_unit(
            "SELECT count(*) FROM _live_ro_test;",
            read_only=True,
            _ticket_verified=True,
        )
        assert res_sel.status == "ok"

        # INSERT is denied natively by PostgreSQL engine (SQLSTATE 25006)
        res_ins = ro_adapter.execute_unit(
            "INSERT INTO _live_ro_test VALUES (1, 'blocked');",
            read_only=False,
            _ticket_verified=True,
        )
        assert res_ins.status == "error"
        assert res_ins.error_code == ErrorCode.POLICY_DENIED.value
        assert (
            "read-only" in res_ins.verification_result.details.lower()
            or "25006" in res_ins.verification_result.details
        )
    finally:
        ro_adapter.disconnect()

        # Clean up table using rw session
        rw_adapter.connect()
        rw_adapter.execute_unit("DROP TABLE IF EXISTS _live_ro_test;", _ticket_verified=True)
        rw_adapter.disconnect()


def test_native_read_only_mode_denies_ddl() -> None:
    """When read_only is enabled, PostgreSQL server natively rejects CREATE TABLE."""
    assert LIVE_DSN is not None
    config = parse_managed_pg_dsn(LIVE_DSN)
    ro_ctx = config.to_connection_context(read_only=True)
    ro_adapter = ManagedPostgresEngineAdapter(ro_ctx)
    ro_adapter.connect()

    try:
        res_create = ro_adapter.execute_unit(
            "CREATE TABLE _live_ro_ddl_test (id INT);",
            read_only=False,
            _ticket_verified=True,
        )
        assert res_create.status == "error"
        assert res_create.error_code == ErrorCode.POLICY_DENIED.value
        assert (
            "read-only" in res_create.verification_result.details.lower()
            or "25006" in res_create.verification_result.details
        )
    finally:
        ro_adapter.disconnect()
