"""Integration tests for DuckDB engine adapter contract suite (Packet 24.3, D-165, D-167)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import StepID
from unsql.engines.duckdb import (
    DuckDBConnectionConfig,
    DuckDBEngineAdapter,
)


@pytest.fixture
def temp_duckdb_adapter() -> DuckDBEngineAdapter:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "contract_test.duckdb"
        cfg = DuckDBConnectionConfig(database=str(db_path), read_only=False)
        ctx = cfg.to_connection_context()
        adapter = DuckDBEngineAdapter(ctx, cfg)
        adapter.connect()
        yield adapter
        adapter.disconnect()


def test_duckdb_adapter_health_check(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    health = temp_duckdb_adapter.health_check()
    assert health.ok is True
    assert health.server_version is not None
    assert health.latency_ms >= 0.0


def test_duckdb_adapter_crud_and_params(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    # 1. Create table
    create_res = temp_duckdb_adapter.execute_unit(
        "CREATE TABLE test_crud (id INT PRIMARY KEY, name VARCHAR, score DOUBLE);"
    )
    assert create_res.status == "ok"

    # 2. Insert with positional params
    ins1 = temp_duckdb_adapter.execute_unit(
        "INSERT INTO test_crud VALUES (?, ?, ?);",
        parameters=[1, "Alpha", 95.5],
    )
    assert ins1.status == "ok"

    # 3. Insert with named params (:id, :name, :score)
    ins2 = temp_duckdb_adapter.execute_unit(
        "INSERT INTO test_crud VALUES (:id, :name, :score);",
        parameters={"id": 2, "name": "Beta", "score": 88.0},
    )
    assert ins2.status == "ok"

    # 4. Select
    sel = temp_duckdb_adapter.execute_unit(
        "SELECT id, name, score FROM test_crud ORDER BY id;",
    )
    assert sel.status == "ok"
    assert len(sel.rows) == 2
    assert sel.rows[0]["name"] == "Alpha"
    assert sel.rows[1]["name"] == "Beta"
    assert sel.columns == ["id", "name", "score"]

    # 5. Update
    upd = temp_duckdb_adapter.execute_unit(
        "UPDATE test_crud SET score = :new_score WHERE id = :id;",
        parameters={"new_score": 99.0, "id": 1},
    )
    assert upd.status == "ok"

    # 6. Delete
    dele = temp_duckdb_adapter.execute_unit(
        "DELETE FROM test_crud WHERE id = ?;",
        parameters=[2],
    )
    assert dele.status == "ok"

    # 7. Verify remaining
    sel2 = temp_duckdb_adapter.execute_unit("SELECT COUNT(*) AS total FROM test_crud;")
    assert sel2.rows[0]["total"] == 1


def test_duckdb_adapter_transaction_commit(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    temp_duckdb_adapter.execute_unit("CREATE TABLE tx_test (val INT);")

    temp_duckdb_adapter.begin()
    assert temp_duckdb_adapter.in_transaction is True

    temp_duckdb_adapter.execute_unit("INSERT INTO tx_test VALUES (100);")
    temp_duckdb_adapter.commit()
    assert temp_duckdb_adapter.in_transaction is False

    sel = temp_duckdb_adapter.execute_unit("SELECT val FROM tx_test;")
    assert len(sel.rows) == 1
    assert sel.rows[0]["val"] == 100


def test_duckdb_adapter_transactional_ddl_rollback(
    temp_duckdb_adapter: DuckDBEngineAdapter,
) -> None:
    temp_duckdb_adapter.begin()
    assert temp_duckdb_adapter.in_transaction is True

    temp_duckdb_adapter.execute_unit("CREATE TABLE ddl_rollback_test (id INT);")
    temp_duckdb_adapter.execute_unit("INSERT INTO ddl_rollback_test VALUES (42);")

    temp_duckdb_adapter.rollback()
    assert temp_duckdb_adapter.in_transaction is False

    # Verify table does not exist
    check = temp_duckdb_adapter.execute_unit(
        "SELECT * FROM information_schema.tables WHERE table_name = 'ddl_rollback_test';"
    )
    assert len(check.rows) == 0


def test_duckdb_adapter_savepoint_refusal(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    with pytest.raises(PolicyError) as exc_info:
        temp_duckdb_adapter.create_savepoint("sp1")
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "savepoints" in str(exc_info.value).lower()

    with pytest.raises(PolicyError) as exc_info2:
        temp_duckdb_adapter.rollback_savepoint("sp1")
    assert exc_info2.value.error_code == ErrorCode.POLICY_DENIED


def test_duckdb_adapter_error_normalization(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    # 1. Syntax error
    res_syntax = temp_duckdb_adapter.execute_unit("SELCT * FROM invalid_syntax;")
    assert res_syntax.status == "error"
    assert res_syntax.error_code == ErrorCode.ANALYSIS_UNPARSEABLE

    # 2. Table not found
    res_notfound = temp_duckdb_adapter.execute_unit("SELECT * FROM non_existent_table_12345;")
    assert res_notfound.status == "error"
    assert res_notfound.error_code == ErrorCode.ANALYSIS_AMBIGUOUS_TARGET


def test_duckdb_adapter_verify(temp_duckdb_adapter: DuckDBEngineAdapter) -> None:
    temp_duckdb_adapter.execute_unit("CREATE TABLE v_test (x INT);")
    temp_duckdb_adapter.execute_unit("INSERT INTO v_test VALUES (1);")

    v_pass = temp_duckdb_adapter.verify(
        step_id=StepID.generate(),
        verification_sql="SELECT x FROM v_test WHERE x = 1;",
    )
    assert v_pass.passed is True

    v_fail = temp_duckdb_adapter.verify(
        step_id=StepID.generate(),
        verification_sql="SELECT x FROM v_test WHERE x = 999;",
    )
    assert v_fail.passed is False
