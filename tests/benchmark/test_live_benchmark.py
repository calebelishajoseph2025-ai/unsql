"""Packet 8.8: Free-model benchmark runs and matrix verification (D-166, D-167)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.benchmark.live_runner import (
    _extract_sql_from_response,
    run_free_model_benchmark_suite,
)

MATRIX_DIR = Path("docs/evidence/model-matrix")
LEDGER_PATH = Path(".unsql-local/live-calls.json")


@pytest.mark.invariant("INV-01", "positive")
def test_extract_sql_from_json_and_reasoning_blocks() -> None:
    """Verify SQL extraction handles JSON objects, <think> reasoning tags, and code fences."""
    raw_with_think = '<think>Let us write the query carefully.</think>\n{"sql": "SELECT 1 AS val;"}'
    assert _extract_sql_from_response(raw_with_think) == "SELECT 1 AS val;"

    raw_fence = "```sql\nUPDATE orders SET total_cents = 18000 WHERE order_id = 103;\n```"
    assert (
        _extract_sql_from_response(raw_fence)
        == "UPDATE orders SET total_cents = 18000 WHERE order_id = 103;"
    )


@pytest.mark.live_provider
@pytest.mark.invariant("INV-01", "positive")
def test_free_model_benchmark_runs_and_updates_matrix() -> None:
    """Run live free-model benchmark suite on working Tier-1 models and verify matrix & caps."""
    outcomes = run_free_model_benchmark_suite(matrix_dir=MATRIX_DIR, ledger_path=LEDGER_PATH)
    assert len(outcomes) >= 4

    # At least one working hosted model must pass 3/3 benchmark cases
    assert any(o.cases_passed == o.cases_total and o.cases_total == 3 for o in outcomes)

    # Verify model-matrix.json and model-matrix.md contain the per-model benchmark table
    matrix_json = json.loads((MATRIX_DIR / "model-matrix.json").read_text(encoding="utf-8"))
    assert "phase8_benchmark_results" in matrix_json
    assert len(matrix_json["phase8_benchmark_results"]) == len(outcomes)

    matrix_md = (MATRIX_DIR / "model-matrix.md").read_text(encoding="utf-8")
    assert "## Phase 8 Free-Model Benchmark Results (Packet 8.8)" in matrix_md
    for o in outcomes:
        assert o.model_id in matrix_md

    # Verify call ledger respected the 45/day OpenRouter cap
    ledger_data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    assert int(ledger_data["openrouter"]["count"]) <= 45
    assert int(ledger_data["nvidia"]["count"]) > 0
