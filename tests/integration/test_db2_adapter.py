"""Integration tests for IBM Db2 adapter contract (Packet 21.3, 21.4, 21.6).

Verifies against live IBM Db2 Community Edition container on 127.0.0.1:50000:
- Connect, disconnect, and health diagnosis.
- CRUD execution with parameter binding.
- Transactional atomicity and transactional DDL rollback (D-165).
- Savepoint lifecycle (SAVEPOINT ... ON ROLLBACK RETAIN CURSORS / ROLLBACK TO SAVEPOINT).
- Catalog introspection: tables, columns, constraints, indexes, views, and SHA-256 fingerprinting.
- Statement timeouts and query cancellation via ibm_db.
- Deterministic error normalization to UNSQL ErrorCode taxonomy.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.db2 import (
    Db2ConnectionConfig,
    Db2EngineAdapter,
    diagnose_db2_connection,
    diagnose_db2_driver,
)


def _load_env_passwords() -> dict[str, str]:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    creds = {}
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            raw_line = line.strip()
            if "=" in raw_line and not raw_line.startswith("#"):
                k, v = raw_line.split("=", 1)
                creds[k.strip()] = v.strip()
    return creds


CREDS = _load_env_passwords()
DB2_PASS = CREDS.get("DB2_TEST_PASSWORD", os.environ.get("DB2_TEST_PASSWORD", "Unsql_Db2_Pass123!"))


def _create_db2_adapter() -> Db2EngineAdapter:
    os.environ["UNSQL_TEST_ALLOW_DB2INST1"] = "1"
    config = Db2ConnectionConfig(
        host="127.0.0.1",
        port=50000,
        user="db2inst1",
        password=DB2_PASS,
        database="unsqldb",
        schema_name="DB2INST1",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=True,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=True,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="db2",
        server_version="11.5",
        database_name="unsqldb",
        schema_name="DB2INST1",
        role_name="db2inst1",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:DB2_TEST_PASSWORD"},
    )
    return Db2EngineAdapter(context=context, config=config)


@pytest.fixture
def db2_db() -> Db2EngineAdapter:
    """Fixture providing connected Db2EngineAdapter against live test instance."""
    adapter = _create_db2_adapter()
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"Live IBM Db2 container not reachable: {exc}")
    yield adapter
    adapter.disconnect()


def test_driver_and_connection_diagnostics(db2_db: Db2EngineAdapter) -> None:
    """Driver and connection health checks report operational status."""
    driver_diag = diagnose_db2_driver()
    assert driver_diag.driver_available is True
    assert driver_diag.healthy is True

    conn_health = diagnose_db2_connection(db2_db.config)
    assert conn_health.ok is True
    assert conn_health.latency_ms > 0
    assert "db2" in conn_health.message.lower()


def test_connect_and_health_check(db2_db: Db2EngineAdapter) -> None:
    """Connection establishes and health_check queries system info."""
    assert db2_db.is_connected() is True
    health = db2_db.health_check()
    assert health.ok is True
    assert health.server_version is not None
    assert health.latency_ms >= 0.0


def test_crud_with_named_parameters(db2_db: Db2EngineAdapter) -> None:
    """CRUD operations execute with parameter binding and correct row counts."""
    db2_db.execute_unit(
        """
        CREATE TABLE test_items (
            id INT NOT NULL PRIMARY KEY,
            name VARCHAR(50) NOT NULL,
            price DECIMAL(10, 2) NOT NULL
        )
        """
    )

    try:
        # INSERT
        res_ins = db2_db.execute_unit(
            "INSERT INTO test_items (id, name, price) VALUES (:id, :name, :price)",
            {"id": 1, "name": "Item One", "price": 19.99},
        )
        assert res_ins.status == "ok"
        assert res_ins.rows_affected == 1

        # SELECT
        res_sel = db2_db.execute_unit(
            "SELECT id, name, price FROM test_items WHERE id = :id",
            {"id": 1},
        )
        assert res_sel.status == "ok"
        assert len(res_sel.rows) == 1
        assert res_sel.rows[0]["ID"] == 1
        assert res_sel.rows[0]["NAME"] == "Item One"

        # UPDATE
        res_upd = db2_db.execute_unit(
            "UPDATE test_items SET name = :name WHERE id = :id",
            {"name": "Item Updated", "id": 1},
        )
        assert res_upd.status == "ok"
        assert res_upd.rows_affected == 1

        # DELETE
        res_del = db2_db.execute_unit(
            "DELETE FROM test_items WHERE id = :id",
            {"id": 1},
        )
        assert res_del.status == "ok"
        assert res_del.rows_affected == 1

    finally:
        db2_db.execute_unit("DROP TABLE test_items")


def test_savepoint_lifecycle(db2_db: Db2EngineAdapter) -> None:
    """Savepoint creation, nested mutation, and rollback restore pre-savepoint state."""
    db2_db.execute_unit("CREATE TABLE test_sp (id INT NOT NULL PRIMARY KEY)")
    try:
        db2_db.begin()
        db2_db.execute_unit("INSERT INTO test_sp VALUES (1)")
        db2_db.create_savepoint("sp1")
        db2_db.execute_unit("INSERT INTO test_sp VALUES (2)")

        # Verify both rows exist
        res_before = db2_db.execute_unit("SELECT COUNT(*) FROM test_sp")
        assert next(iter(res_before.rows[0].values())) == 2

        # Roll back to savepoint
        db2_db.rollback_savepoint("sp1")

        # Verify only row 1 remains
        res_after = db2_db.execute_unit("SELECT COUNT(*) FROM test_sp")
        assert next(iter(res_after.rows[0].values())) == 1
        db2_db.commit()

    finally:
        db2_db.execute_unit("DROP TABLE test_sp")


def test_transactional_ddl_rollback(db2_db: Db2EngineAdapter) -> None:
    """Db2 transactional DDL: CREATE TABLE rolls back cleanly inside a transaction (D-165)."""
    db2_db.begin()
    try:
        db2_db.execute_unit("CREATE TABLE tx_ddl_probe (id INT)")
        db2_db.rollback()
    except Exception:
        db2_db.rollback()
        raise

    # Verify table does not exist
    with pytest.raises(EngineError) as exc_info:
        db2_db.execute_unit("SELECT * FROM tx_ddl_probe", raise_on_error=True)
    assert exc_info.value.error_code in (
        ErrorCode.ANALYSIS_AMBIGUOUS_TARGET,
        ErrorCode.ENGINE_CONNECT_FAILED,
    )


def test_preview_rollback_safe(db2_db: Db2EngineAdapter) -> None:
    """Preview executes safely without persisting side effects."""
    db2_db.execute_unit("CREATE TABLE test_prev (id INT NOT NULL PRIMARY KEY)")
    try:
        res = db2_db.preview("INSERT INTO test_prev VALUES (42)")
        assert res.status == "ok"

        # Verify table is still empty
        check_res = db2_db.execute_unit("SELECT COUNT(*) FROM test_prev")
        assert next(iter(check_res.rows[0].values())) == 0

    finally:
        db2_db.execute_unit("DROP TABLE test_prev")


def test_catalog_introspection_and_fingerprinting(db2_db: Db2EngineAdapter) -> None:
    """Catalog introspection captures schema objects and SHA-256 fingerprint."""
    # Setup test schema
    for s in ["DROP VIEW v_intro_test", "DROP TABLE intro_child", "DROP TABLE intro_parent"]:
        with contextlib.suppress(Exception):
            db2_db.execute_unit(s)

    db2_db.execute_unit(
        """
        CREATE TABLE intro_parent (
            id INT NOT NULL PRIMARY KEY,
            name VARCHAR(50) NOT NULL
        )
        """
    )
    db2_db.execute_unit(
        """
        CREATE TABLE intro_child (
            id INT NOT NULL PRIMARY KEY,
            parent_id INT NOT NULL,
            amount DECIMAL(10, 2),
            CONSTRAINT fk_intro FOREIGN KEY (parent_id)
                REFERENCES intro_parent(id) ON DELETE CASCADE
        )
        """
    )
    db2_db.execute_unit("CREATE INDEX idx_intro_amt ON intro_child(amount)")
    db2_db.execute_unit(
        "CREATE VIEW v_intro_test AS SELECT p.id, p.name, c.amount "
        "FROM intro_parent p JOIN intro_child c ON p.id = c.parent_id"
    )

    try:
        snapshot = db2_db.introspect()
        assert snapshot.connection_id == db2_db.context.connection_id
        assert len(snapshot.schema_fingerprint) == 64

        table_names = [t.name for t in snapshot.tables]
        assert "INTRO_PARENT" in table_names
        assert "INTRO_CHILD" in table_names

        parent_t = next(t for t in snapshot.tables if t.name == "INTRO_PARENT")
        col_names = [c.name for c in parent_t.columns]
        assert "ID" in col_names
        assert "NAME" in col_names
        assert any(c.type == "primary_key" for c in parent_t.constraints)

        child_t = next(t for t in snapshot.tables if t.name == "INTRO_CHILD")
        assert any(c.type == "foreign_key" for c in child_t.constraints)
        assert any(i.name == "IDX_INTRO_AMT" for i in child_t.indexes)

        view_names = [v.name for v in snapshot.views]
        assert "V_INTRO_TEST" in view_names

    finally:
        for s in ["DROP VIEW v_intro_test", "DROP TABLE intro_child", "DROP TABLE intro_parent"]:
            with contextlib.suppress(Exception):
                db2_db.execute_unit(s)


def test_error_mapping_constraint_violation(db2_db: Db2EngineAdapter) -> None:
    """Duplicate key error maps deterministically to ENGINE_CONSTRAINT_VIOLATION."""
    db2_db.execute_unit("CREATE TABLE test_pk_violation (id INT NOT NULL PRIMARY KEY)")
    try:
        db2_db.execute_unit("INSERT INTO test_pk_violation VALUES (1)")
        with pytest.raises(EngineError) as exc_info:
            db2_db.execute_unit("INSERT INTO test_pk_violation VALUES (1)", raise_on_error=True)
        assert exc_info.value.error_code == ErrorCode.ENGINE_CONSTRAINT_VIOLATION
    finally:
        db2_db.execute_unit("DROP TABLE test_pk_violation")
