"""Benchmark seeder, invariants verification, and query conformance tests
for Managed PostgreSQL (Packet 23.8).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on live Neon Managed PostgreSQL.
- Verifying baseline invariants (oracle: seed_baseline_invariants) with 0 failures.
- Execution and validation of all 10 Managed PostgreSQL benchmark cases (BM-083 through BM-092).
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Generator
from pathlib import Path

import pytest

from tests.benchmark.cases_managed_pg import (
    build_managed_pg_benchmark_cases,
    dump_managed_pg_benchmark_cases,
)
from tests.benchmark.oracles import seed_benchmark_database, verify_seed_invariants
from unsql.engines.postgres import (
    ManagedPostgresEngineAdapter,
    parse_managed_pg_dsn,
)


def _get_live_dsn() -> str | None:
    dsn = os.environ.get("UNSQL_TEST_MANAGED_PG_DSN")
    if dsn:
        return dsn
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    if env_file.exists():
        for raw_line in env_file.read_text().splitlines():
            cleaned = raw_line.strip()
            if cleaned.startswith("UNSQL_TEST_MANAGED_PG_DSN="):
                val = cleaned.split("=", 1)[1].strip()
                if val and val != "unset":
                    return val
    return None


LIVE_DSN = _get_live_dsn()


@pytest.fixture(scope="module")
def managed_pg_db() -> Generator[ManagedPostgresEngineAdapter, None, None]:
    if not LIVE_DSN:
        pytest.skip("UNSQL_TEST_MANAGED_PG_DSN is not configured")
    config = parse_managed_pg_dsn(LIVE_DSN)
    context = config.to_connection_context()
    adapter = ManagedPostgresEngineAdapter(context)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"Live Managed PostgreSQL endpoint unreachable: {exc}")

    yield adapter

    # Cleanup benchmark tables
    cleanup_tables = [
        "loyalty_ledger_1",
        "order_items",
        "orders",
        "customer_spend_summary",
        "archived_orders",
        "audit_trail",
        "products",
        "customers",
        "departments",
    ]
    for tbl in cleanup_tables:
        with contextlib.suppress(Exception):
            adapter.execute_unit(f"DROP TABLE IF EXISTS {tbl} CASCADE;")
    adapter.disconnect()


@pytest.mark.real_engine
def test_seed_benchmark_database_managed_pg(managed_pg_db: ManagedPostgresEngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(managed_pg_db)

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


@pytest.mark.real_engine
def test_verify_seed_invariants_managed_pg(managed_pg_db: ManagedPostgresEngineAdapter) -> None:
    """Verify baseline relationships, intentional gaps, ties, NULLs, and empty tables pass."""
    seed_benchmark_database(managed_pg_db)
    verdict = verify_seed_invariants(managed_pg_db)
    assert verdict.passed is True, f"Seed invariants failed: {verdict.failures}"
    assert len(verdict.failures) == 0


def test_managed_pg_benchmark_cases_export(tmp_path: Path) -> None:
    """Export canonical case files without modifying tracked fixtures."""
    paths = dump_managed_pg_benchmark_cases(tmp_path)
    assert len(paths) == 10


@pytest.mark.real_engine
def test_managed_pg_benchmark_cases_execution(managed_pg_db: ManagedPostgresEngineAdapter) -> None:
    """All 10 Managed PostgreSQL benchmark cases execute each golden step successfully."""
    cases = build_managed_pg_benchmark_cases()
    assert len(cases) == 10

    # Re-seed database fresh before running cases
    seed_benchmark_database(managed_pg_db)

    for case in cases:
        for step in case.golden_steps:
            sql = step.sql_for_engine("postgres")
            res = managed_pg_db.execute_unit(sql, raise_on_error=True)
            assert res.status == "ok", (
                f"Case {case.case_id} step {step.step_id} failed: {res.error_message}"
            )
