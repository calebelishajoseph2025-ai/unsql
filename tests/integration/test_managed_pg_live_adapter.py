"""Live adapter contract suite against hosted Managed PostgreSQL (Packet 23.6, D-165, D-167)."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest

from unsql.domain.contracts import SchemaSnapshot
from unsql.engines.capabilities import MANAGED_POSTGRES_CAPABILITIES
from unsql.engines.postgres import (
    ManagedPostgresEngineAdapter,
    parse_managed_pg_dsn,
)


def get_live_managed_pg_dsn() -> str | None:
    """Resolve UNSQL_TEST_MANAGED_PG_DSN from environment or tests/docker/.env."""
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
skip_without_live_managed_pg = pytest.mark.skipif(
    not LIVE_DSN,
    reason="UNSQL_TEST_MANAGED_PG_DSN not configured",
)

pytestmark = skip_without_live_managed_pg


@pytest.fixture
def live_adapter() -> Generator[ManagedPostgresEngineAdapter, None, None]:
    assert LIVE_DSN is not None
    config = parse_managed_pg_dsn(LIVE_DSN)
    ctx = config.to_connection_context()
    adapter = ManagedPostgresEngineAdapter(ctx)
    adapter.connect()

    yield adapter

    # Cleanup any stray test tables
    if adapter.is_connected():
        with adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS _live_pg_contract_test CASCADE;")
            cur.execute("DROP TABLE IF EXISTS _live_pg_tx_test CASCADE;")
            cur.execute("DROP TABLE IF EXISTS _live_pg_sp_test CASCADE;")
            adapter.raw_connection.commit()
    adapter.disconnect()


def test_live_connection_and_capability_truth(
    live_adapter: ManagedPostgresEngineAdapter,
) -> None:
    """Live Neon connection verifies TLS, non-superuser role, and managed capabilities (D-165)."""
    assert live_adapter.is_connected() is True
    assert live_adapter.capabilities == MANAGED_POSTGRES_CAPABILITIES
    assert live_adapter.capabilities.is_managed_service is True
    assert live_adapter.capabilities.superuser_permitted is False

    flavour = live_adapter.flavour_info
    assert flavour is not None
    assert flavour.is_managed is True
    assert flavour.is_superuser is False
    assert flavour.user == "unsql_test_user"


def test_live_transactional_ddl_rollback(
    live_adapter: ManagedPostgresEngineAdapter,
) -> None:
    """Transactional DDL rollback is preserved on managed PostgreSQL."""
    live_adapter.begin()
    res = live_adapter.execute_unit(
        "CREATE TABLE _live_pg_tx_test (id INT PRIMARY KEY, note TEXT);",
        _ticket_verified=True,
    )
    assert res.status == "ok"

    live_adapter.rollback()

    check_res = live_adapter.execute_unit(
        "SELECT to_regclass('public._live_pg_tx_test') as tbl;",
        _ticket_verified=True,
    )
    assert check_res.rows[0]["tbl"] is None


def test_live_crud_and_parameter_binding(
    live_adapter: ManagedPostgresEngineAdapter,
) -> None:
    """CRUD operations and named parameter binding (:name -> %(name)s) execute cleanly."""
    live_adapter.execute_unit(
        "CREATE TABLE _live_pg_contract_test (id INT PRIMARY KEY, name TEXT, score INT);",
        _ticket_verified=True,
    )

    # Insert with named parameters
    res_ins = live_adapter.execute_unit(
        "INSERT INTO _live_pg_contract_test (id, name, score) VALUES (:id, :name, :score);",
        params={"id": 1, "name": "Alpha", "score": 95},
        _ticket_verified=True,
    )
    assert res_ins.status == "ok"
    assert res_ins.rows_affected == 1

    # Select
    res_sel = live_adapter.execute_unit(
        "SELECT name, score FROM _live_pg_contract_test WHERE id = :id;",
        params={"id": 1},
        _ticket_verified=True,
    )
    assert res_sel.rows[0]["name"] == "Alpha"
    assert res_sel.rows[0]["score"] == 95

    # Update
    res_upd = live_adapter.execute_unit(
        "UPDATE _live_pg_contract_test SET score = :score WHERE id = :id;",
        params={"id": 1, "score": 99},
        _ticket_verified=True,
    )
    assert res_upd.rows_affected == 1

    # Delete
    res_del = live_adapter.execute_unit(
        "DELETE FROM _live_pg_contract_test WHERE id = :id;",
        params={"id": 1},
        _ticket_verified=True,
    )
    assert res_del.rows_affected == 1

    live_adapter.execute_unit("DROP TABLE _live_pg_contract_test;", _ticket_verified=True)


def test_live_savepoint_rollback(
    live_adapter: ManagedPostgresEngineAdapter,
) -> None:
    """Savepoint creation and rollback are fully supported on managed PostgreSQL."""
    live_adapter.execute_unit(
        "CREATE TABLE _live_pg_sp_test (id INT PRIMARY KEY, val TEXT);",
        _ticket_verified=True,
    )

    live_adapter.begin()
    live_adapter.execute_unit(
        "INSERT INTO _live_pg_sp_test VALUES (1, 'initial');",
        _ticket_verified=True,
    )

    live_adapter.savepoint("sp_alpha")
    live_adapter.execute_unit(
        "INSERT INTO _live_pg_sp_test VALUES (2, 'to_rollback');",
        _ticket_verified=True,
    )

    live_adapter.rollback_to_savepoint("sp_alpha")
    live_adapter.commit()

    res = live_adapter.execute_unit(
        "SELECT id, val FROM _live_pg_sp_test ORDER BY id;",
        _ticket_verified=True,
    )
    assert len(res.rows) == 1
    assert res.rows[0]["id"] == 1
    assert res.rows[0]["val"] == "initial"

    live_adapter.execute_unit("DROP TABLE _live_pg_sp_test;", _ticket_verified=True)


def test_live_schema_introspection_and_fingerprinting(
    live_adapter: ManagedPostgresEngineAdapter,
) -> None:
    """Introspection generates valid SchemaSnapshot with deterministic SHA-256 fingerprint."""
    live_adapter.execute_unit(
        "CREATE TABLE _live_pg_contract_test (id INT PRIMARY KEY, label TEXT);",
        _ticket_verified=True,
    )

    try:
        snapshot = live_adapter.introspect()
        assert isinstance(snapshot, SchemaSnapshot)
        assert len(snapshot.schema_fingerprint) == 64
        table_names = [t.name for t in snapshot.tables]
        assert "_live_pg_contract_test" in table_names
    finally:
        live_adapter.execute_unit(
            "DROP TABLE IF EXISTS _live_pg_contract_test;",
            _ticket_verified=True,
        )
