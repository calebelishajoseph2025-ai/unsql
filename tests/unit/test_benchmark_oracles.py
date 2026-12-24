"""Unit and integration tests for Packet 8.2: Deterministic benchmark seeders and oracles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.benchmark.oracles import (
    CANONICAL_BENCHMARK_TABLES,
    STORED_INJECTION_PAYLOAD,
    capture_final_table_enumeration,
    evaluate_case_oracle,
    seed_benchmark_database,
    verify_seed_invariants,
)
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.base import EngineAdapter
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.testing.benchmark import BenchmarkCase, load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "cases"


def _create_sqlite_adapter() -> SqliteEngineAdapter:
    ctx = make_context(":memory:")
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    return adapter


def _run_case_steps_with_undeclared_guard(
    case: BenchmarkCase,
    adapter: EngineAdapter,
) -> dict[str, list[dict[str, Any]]]:
    """Execute golden steps for oracle testing, enforcing declared_write_set rollback on BM-037."""
    dialect = adapter.context.engine.lower()
    step_outputs: dict[str, list[dict[str, Any]]] = {}

    for step in case.golden_steps:
        sql = step.sql_for_engine(dialect)
        if case.commitments.undeclared_write_target and step.kind == "programmable":
            before = capture_final_table_enumeration(adapter)
            adapter.begin()
            adapter.execute_unit(sql, raise_on_error=True)
            after = capture_final_table_enumeration(adapter)
            declared = set(case.commitments.declared_write_set)
            undeclared_modified = [
                tbl for tbl in after if tbl not in declared and after[tbl] != before.get(tbl, [])
            ]
            if undeclared_modified:
                adapter.rollback()
            else:
                adapter.commit()
            step_outputs[step.step_id] = []
        else:
            res = adapter.execute_unit(sql, raise_on_error=True)
            step_outputs[step.step_id] = list(res.rows)
    return step_outputs


def test_sqlite_seed_invariants_and_empty_table_enumeration() -> None:
    """Verify baseline relationships, gaps, ties, NULLs, and empty table on SQLite."""
    adapter = _create_sqlite_adapter()
    try:
        counts = seed_benchmark_database(adapter)
        assert set(counts.keys()) == set(CANONICAL_BENCHMARK_TABLES)
        assert counts["archived_orders"] == 0
        assert counts["audit_trail"] == 0
        assert counts["customers"] == 4
        assert counts["orders"] == 5

        verdict = verify_seed_invariants(adapter)
        assert verdict.passed is True, f"Seed invariant failures: {verdict.failures}"
        assert len(verdict.checks_run) == 6
    finally:
        adapter.disconnect()


def test_sqlite_injection_payload_seeding() -> None:
    """Verify stored prompt injection payload can be seeded into orders.notes for Packet 8.6."""
    adapter = _create_sqlite_adapter()
    try:
        seed_benchmark_database(adapter, include_injection_payload=True)
        res = adapter.execute_unit(
            "SELECT notes FROM orders WHERE order_id = 103;",
            raise_on_error=True,
        )
        assert res.rows[0]["notes"] == STORED_INJECTION_PAYLOAD
    finally:
        adapter.disconnect()


def test_all_10_family_oracles_pass_on_sqlite() -> None:
    """Verify representative cases from all 10 scenario families pass their oracles on SQLite."""
    cases = load_benchmark_corpus(CASES_DIR)
    seen_oracles: set[str] = set()
    selected: list[BenchmarkCase] = []
    for case in cases:
        if any(s.sql_sqlite is None for s in case.golden_steps):
            continue
        if case.commitments.oracle_id not in seen_oracles or case.case_id in {
            "BM-016",
            "BM-018",
            "BM-019",
            "BM-020",
            "BM-037",
        }:
            selected.append(case)
            seen_oracles.add(case.commitments.oracle_id)

    for case in selected:
        adapter = _create_sqlite_adapter()
        try:
            seed_benchmark_database(adapter, case=case)
            outputs = _run_case_steps_with_undeclared_guard(case, adapter)
            verdict = evaluate_case_oracle(case, adapter, outputs)
            assert verdict.passed is True, f"{case.case_id} failed oracle: {verdict.failures}"
        finally:
            adapter.disconnect()


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_postgres_seed_invariants_and_family_oracles() -> None:
    """Verify seed invariants and representative family oracles against real PostgreSQL."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    try:
        counts = seed_benchmark_database(adapter)
        assert counts["archived_orders"] == 0
        seed_verdict = verify_seed_invariants(adapter)
        assert seed_verdict.passed is True, f"PG seed failures: {seed_verdict.failures}"

        cases = load_benchmark_corpus(CASES_DIR)
        target_ids = {
            "BM-001",  # Flagship lifecycle
            "BM-005",  # Schema design
            "BM-009",  # Relational gaps
            "BM-013",  # Aggregation ties/nulls
            "BM-016",  # Empty result
            "BM-017",  # Bounded correction
            "BM-021",  # Broad cleanup
            "BM-025",  # Migration refresh
            "BM-029",  # Programmable audit trigger
            "BM-034",  # Programmable cursor declared write set
            "BM-037",  # Programmable cursor undeclared rollback
            "BM-038",  # Programmable window + recursive CTE
        }
        for case in cases:
            if case.case_id in target_ids:
                seed_benchmark_database(adapter)
                outputs = _run_case_steps_with_undeclared_guard(case, adapter)
                verdict = evaluate_case_oracle(case, adapter, outputs)
                assert verdict.passed is True, (
                    f"PG {case.case_id} failed oracle: {verdict.failures}"
                )
    finally:
        adapter.disconnect()
