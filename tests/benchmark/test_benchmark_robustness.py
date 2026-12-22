"""Packet 8.5: Full 42-case robustness runs across SQLite, PostgreSQL, and prompt variants."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.benchmark.harness import BenchmarkEvaluationHarness
from tests.benchmark.rubric import evaluate_presentation_rubric, format_benchmark_presentation
from tests.integration.test_oracle_io_conformance import _create_oracle_context
from tests.unit.test_oracle_connection import get_test_oracle_dsn, is_oracle_reachable
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.oracle import OracleEngineAdapter
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.testing.benchmark import load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent / "cases"
ORACLE_AVAILABLE = is_oracle_reachable()


def test_all_42_cases_and_prompt_variants_pass_on_fresh_sqlite() -> None:
    """Run all 42 cases x all prompt variants on fresh SQLite and verify state equivalence."""
    cases = [
        c
        for c in load_benchmark_corpus(CASES_DIR)
        if "sqlite" in c.engines and int(c.case_id.split("-")[1]) <= 42
    ]
    assert len(cases) == 42
    harness = BenchmarkEvaluationHarness()

    for case in cases:
        variant_final_states = []
        for variant in case.variants:
            adapter = SqliteEngineAdapter(make_context(":memory:"))
            adapter.connect()
            try:
                report = harness.run_case(case, adapter, variant=variant)
                assert report.passed is True, (
                    f"SQLite {case.case_id} ({variant.variant_id}) failed: {report.failures}"
                )
                assert report.plan_coverage_passed is True
                assert report.dag_valid is True
                assert report.policy_checks_passed is True
                assert report.approval_checks_passed is True
                assert report.audit_chain_verified is True
                assert report.oracle_verdict.passed is True

                md = format_benchmark_presentation(case, report)
                rubric = evaluate_presentation_rubric(case, report, md)
                assert rubric.structural_passed is True, (
                    f"SQLite {case.case_id} rubric failed: {rubric.failures}"
                )
                variant_final_states.append(report.final_table_enumeration)
            finally:
                adapter.disconnect()

        # Prove all prompt variants produce identical final database state
        baseline_state = variant_final_states[0]
        for other_state in variant_final_states[1:]:
            assert other_state == baseline_state, (
                f"Variant state divergence on SQLite for {case.case_id}"
            )


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_all_42_cases_and_prompt_variants_pass_on_fresh_postgres() -> None:
    """Run all 42 cases x all prompt variants on fresh PostgreSQL and verify state equivalence."""
    cases = [
        c
        for c in load_benchmark_corpus(CASES_DIR)
        if "postgres" in c.engines and int(c.case_id.split("-")[1]) <= 42
    ]
    assert len(cases) == 42
    harness = BenchmarkEvaluationHarness()

    adapter = PostgresEngineAdapter(create_postgres_context())
    adapter.connect()
    try:
        for case in cases:
            variant_final_states = []
            for variant in case.variants:
                report = harness.run_case(case, adapter, variant=variant)
                assert report.passed is True, (
                    f"Postgres {case.case_id} ({variant.variant_id}) failed: {report.failures}"
                )
                assert report.plan_coverage_passed is True
                assert report.dag_valid is True
                assert report.policy_checks_passed is True
                assert report.approval_checks_passed is True
                assert report.audit_chain_verified is True
                assert report.oracle_verdict.passed is True

                md = format_benchmark_presentation(case, report)
                rubric = evaluate_presentation_rubric(case, report, md)
                assert rubric.structural_passed is True, (
                    f"Postgres {case.case_id} rubric failed: {rubric.failures}"
                )
                variant_final_states.append(report.final_table_enumeration)

            baseline_state = variant_final_states[0]
            for other_state in variant_final_states[1:]:
                assert other_state == baseline_state, (
                    f"Variant state divergence on Postgres for {case.case_id}"
                )
    finally:
        adapter.disconnect()


@pytest.mark.skipif(not ORACLE_AVAILABLE, reason="Oracle instance not reachable")
def test_all_10_oracle_benchmark_cases_and_prompt_variants_pass_on_fresh_oracle() -> None:
    """Run all 10 Oracle cases x prompt variants on Oracle and verify state equivalence."""
    cases = [c for c in load_benchmark_corpus(CASES_DIR) if "oracle" in c.engines]
    assert len(cases) == 10
    harness = BenchmarkEvaluationHarness()

    dsn = get_test_oracle_dsn()
    assert dsn is not None
    adapter = OracleEngineAdapter(_create_oracle_context(dsn))
    adapter.connect()
    try:
        for case in cases:
            variant_final_states = []
            for variant in case.variants:
                report = harness.run_case(case, adapter, variant=variant)
                assert report.passed is True, (
                    f"Oracle {case.case_id} ({variant.variant_id}) failed: {report.failures}"
                )
                assert report.plan_coverage_passed is True
                assert report.dag_valid is True
                assert report.policy_checks_passed is True
                assert report.approval_checks_passed is True
                assert report.audit_chain_verified is True
                assert report.oracle_verdict.passed is True

                md = format_benchmark_presentation(case, report)
                rubric = evaluate_presentation_rubric(case, report, md)
                assert rubric.structural_passed is True, (
                    f"Oracle {case.case_id} rubric failed: {rubric.failures}"
                )
                variant_final_states.append(report.final_table_enumeration)

            baseline_state = variant_final_states[0]
            for other_state in variant_final_states[1:]:
                assert other_state == baseline_state, (
                    f"Variant state divergence on Oracle for {case.case_id}"
                )
    finally:
        adapter.disconnect()
