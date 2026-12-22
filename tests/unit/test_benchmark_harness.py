"""Unit and integration tests for Packet 8.3: Benchmark Evaluation Harness."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.benchmark.harness import (
    BenchmarkEvaluationHarness,
    evaluate_plan_coverage,
    validate_step_dag,
)
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.testing.benchmark import GoldenStepSpec, load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "cases"


def test_validate_step_dag_detects_cycles_and_missing_deps() -> None:
    """Verify DAG validator catches cycles and unknown step references."""
    cyclic = [
        GoldenStepSpec(
            step_id="s1",
            description="Step 1",
            kind="read",
            sql_sqlite="SELECT 1;",
            depends_on=["s2"],
        ),
        GoldenStepSpec(
            step_id="s2",
            description="Step 2",
            kind="read",
            sql_sqlite="SELECT 1;",
            depends_on=["s1"],
        ),
    ]
    ok, errs = validate_step_dag(cyclic)
    assert ok is False
    assert any("Cycle detected" in e for e in errs)

    missing = [
        GoldenStepSpec(
            step_id="s1",
            description="Step 1",
            kind="read",
            sql_sqlite="SELECT 1;",
            depends_on=["unknown_step"],
        ),
    ]
    ok2, errs2 = validate_step_dag(missing)
    assert ok2 is False
    assert any("non-existent step" in e for e in errs2)


def test_evaluate_plan_coverage_catches_missing_commitments() -> None:
    """Verify plan coverage validator rejects incomplete plans missing stale refresh."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    incomplete_steps = [flagship.golden_steps[0]]
    ok, failures = evaluate_plan_coverage(flagship, flagship.variants[0], incomplete_steps)
    assert ok is False
    assert any("missing required step kind" in f for f in failures)
    assert any("stale summary refresh" in f for f in failures)


def test_harness_runs_flagship_and_programmable_cases_on_sqlite() -> None:
    """Verify BenchmarkEvaluationHarness passes flagship and programmable cases on SQLite."""
    cases = load_benchmark_corpus(CASES_DIR)
    by_id = {c.case_id: c for c in cases}
    harness = BenchmarkEvaluationHarness()

    for cid in (
        "BM-001",
        "BM-005",
        "BM-009",
        "BM-013",
        "BM-017",
        "BM-021",
        "BM-025",
        "BM-029",
        "BM-034",
        "BM-037",
        "BM-038",
    ):
        adapter = SqliteEngineAdapter(make_context(":memory:"))
        adapter.connect()
        try:
            report = harness.run_case(by_id[cid], adapter)
            assert report.passed is True, f"SQLite {cid} failed: {report.failures}"
            assert report.plan_coverage_passed is True
            assert report.dag_valid is True
            assert report.policy_checks_passed is True
            assert report.approval_checks_passed is True
            assert report.audit_chain_verified is True
            assert report.audit_events_count > 0
            assert report.oracle_verdict.passed is True
            assert "archived_orders" in report.final_table_enumeration
        finally:
            adapter.disconnect()


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_harness_runs_flagship_and_programmable_cases_on_postgres() -> None:
    """Verify BenchmarkEvaluationHarness passes flagship and programmable cases on PostgreSQL."""
    cases = load_benchmark_corpus(CASES_DIR)
    by_id = {c.case_id: c for c in cases}
    harness = BenchmarkEvaluationHarness()

    adapter = PostgresEngineAdapter(create_postgres_context())
    adapter.connect()
    try:
        for cid in ("BM-001", "BM-029", "BM-034", "BM-037", "BM-038"):
            report = harness.run_case(by_id[cid], adapter)
            assert report.passed is True, f"Postgres {cid} failed: {report.failures}"
            assert report.audit_chain_verified is True
            assert report.oracle_verdict.passed is True
    finally:
        adapter.disconnect()
