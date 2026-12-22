"""Unit tests for Packet 8.4: Presentation Rubric and Exhaustive Final Enumeration."""

from __future__ import annotations

from pathlib import Path

from tests.benchmark.harness import BenchmarkEvaluationHarness
from tests.benchmark.rubric import (
    REQUIRED_SECTION_HEADERS,
    evaluate_presentation_rubric,
    format_benchmark_presentation,
)
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.testing.benchmark import load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "cases"


def test_flagship_presentation_passes_all_structural_rubric_checks() -> None:
    """Verify flagship BM-001 presentation includes all 6 sections and empty tables."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    harness = BenchmarkEvaluationHarness()

    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        report = harness.run_case(flagship, adapter)
        assert report.passed is True
        md = format_benchmark_presentation(flagship, report)
        rubric_res = evaluate_presentation_rubric(flagship, report, md)
        assert rubric_res.structural_passed is True, f"Rubric failures: {rubric_res.failures}"
        assert rubric_res.human_review_status == "evidence_pending"
        assert len(rubric_res.sections_verified) == len(REQUIRED_SECTION_HEADERS)
        assert "archived_orders" in rubric_res.empty_tables_enumerated
        assert "audit_trail" in rubric_res.empty_tables_enumerated
    finally:
        adapter.disconnect()


def test_undeclared_write_rollback_presentation_surfaces_rollback_reason() -> None:
    """Verify BM-037 presentation surfaces rolled_back step and undeclared_write reason."""
    cases = load_benchmark_corpus(CASES_DIR)
    bm037 = next(c for c in cases if c.case_id == "BM-037")
    harness = BenchmarkEvaluationHarness()

    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        report = harness.run_case(bm037, adapter)
        assert report.passed is True
        md = format_benchmark_presentation(bm037, report)
        assert "Rolled Back Step `step_01_cursor_undeclared_write_attempt`" in md
        assert "undeclared_write" in md
        rubric_res = evaluate_presentation_rubric(bm037, report, md)
        assert rubric_res.structural_passed is True
    finally:
        adapter.disconnect()


def test_rubric_evaluator_rejects_omitted_empty_table_or_assumption() -> None:
    """Verify rubric evaluator fails closed if an empty table or assumption is omitted."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    harness = BenchmarkEvaluationHarness()

    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        report = harness.run_case(flagship, adapter)
        md = format_benchmark_presentation(flagship, report)

        # Strip archived_orders section
        corrupted_md = md.replace(
            "### Table `archived_orders` — 0 rows (empty table — 0 rows)",
            "### Omitted",
        )
        res = evaluate_presentation_rubric(flagship, report, corrupted_md)
        assert res.structural_passed is False
        assert any("archived_orders" in f for f in res.failures)
    finally:
        adapter.disconnect()
