"""Connection setup shared by SQL Server tests that use a dedicated database."""

from __future__ import annotations

import os

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.mssql import MSSQLEngineAdapter, parse_mssql_dsn


def create_mssql_test_adapter() -> MSSQLEngineAdapter:
    dsn = os.environ.get("UNSQL_TEST_MSSQL_DSN")
    if not dsn:
        pytest.skip("Set UNSQL_TEST_MSSQL_DSN for a dedicated SQL Server test database")
    config = parse_mssql_dsn(dsn)
    if config.user.casefold() == "sa" or not config.database.casefold().startswith("unsql_test"):
        pytest.fail("SQL Server benchmark requires a test user and an unsql_test database")
    caps = ConnectionCapabilities(
        transactional_ddl=True,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=True,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="mssql",
        server_version="2022",
        database_name=config.database,
        schema_name=config.schema_name,
        role_name=config.user,
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"dsn": "env:UNSQL_TEST_MSSQL_DSN"},
    )
    return MSSQLEngineAdapter(context=context, config=config)
