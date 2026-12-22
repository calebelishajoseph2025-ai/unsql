"""Benchmark seeder, invariants verification, and query conformance tests
for DuckDB (Packet 24.9).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on DuckDB.
- Verifying baseline invariants (oracle: seed_baseline_invariants) with 0 failures.
- Execution and validation of all 10 DuckDB benchmark cases (BM-093 through BM-102).
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from tests.benchmark.cases_duckdb import (
    build_duckdb_benchmark_cases,
    dump_duckdb_benchmark_cases,
)
from tests.benchmark.oracles import seed_benchmark_database, verify_seed_invariants
from unsql.engines.duckdb import (
    DuckDBConnectionConfig,
    DuckDBEngineAdapter,
)


@pytest.fixture
def duckdb_db(tmp_path: Path) -> Generator[DuckDBEngineAdapter, None, None]:
    db_file = tmp_path / "bench.duckdb"
    config = DuckDBConnectionConfig(database=str(db_file), read_only=False)
    context = config.to_connection_context()
    adapter = DuckDBEngineAdapter(context)
    adapter.connect()

    yield adapter

    adapter.disconnect()


def test_seed_benchmark_database_duckdb(duckdb_db: DuckDBEngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(duckdb_db)

    expected = {
        "departments": 4,
        "customers": 4,
        "products": 4,
        "orders": 5,
        "order_items": 6,
        "customer_spend_summary": 4,
        "archived_orders": 0,
        "audit_trail": 0,
    }
    for tbl, exp_cnt in expected.items():
        assert counts[tbl] == exp_cnt, (
            f"Row count mismatch for {tbl}: got {counts[tbl]}, expected {exp_cnt}"
        )


def test_verify_seed_invariants_duckdb(duckdb_db: DuckDBEngineAdapter) -> None:
    """Verify baseline relationships, intentional gaps, ties, NULLs, and empty tables pass."""
    seed_benchmark_database(duckdb_db)
    verdict = verify_seed_invariants(duckdb_db)
    assert verdict.passed is True, f"Seed invariants failed: {verdict.failures}"
    assert len(verdict.failures) == 0


def test_duckdb_benchmark_cases_execution(duckdb_db: DuckDBEngineAdapter) -> None:
    """All 10 DuckDB benchmark cases execute each golden step successfully."""
    paths = dump_duckdb_benchmark_cases()
    assert len(paths) == 10

    cases = build_duckdb_benchmark_cases()
    assert len(cases) == 10

    # Re-seed database fresh before running cases
    seed_benchmark_database(duckdb_db)

    for case in cases:
        for step in case.golden_steps:
            sql = step.sql_for_engine("duckdb")
            res = duckdb_db.execute_unit(sql, raise_on_error=True)
            assert res.status == "ok", (
                f"Case {case.case_id} step {step.step_id} failed: {res.error_message}"
            )
