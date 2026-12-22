"""Unit tests for Phase 4 Packet 4.10: Free-Model Survey (D-166).

Tests:
- Non-free models are strictly refused and never called.
- HTTP 402 / billing error immediately halts provider probing.
- Daily call cap exhaustion marks remaining candidate models as 'untested'.
- Dead and timed-out models from preflight memory carried forward without calls.
- Model matrix JSON and Markdown are generated accurately.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.model_survey import (
    ModelSurvey,
    SurveyConfig,
    SurveyStatus,
)
from unsql.providers.testing import LocalHTTPFailureServer


def test_non_free_model_refused_without_network_call(tmp_path: Path) -> None:
    """A model without :free suffix on OpenRouter is refused as not_free without probing."""
    out_dir = tmp_path / "matrix"
    survey = ModelSurvey(
        config=SurveyConfig(
            output_dir=out_dir,
            openrouter_api_key="sk-or-test-key",
            live_calls_enabled=False,
        )
    )

    result = survey.evaluate_model(
        provider="openrouter",
        model_id="anthropic/claude-3.5-sonnet",  # Paid model without :free
        candidate_meta={"model": "anthropic/claude-3.5-sonnet"},
    )

    assert result.status == SurveyStatus.FAILS
    assert result.failure_reason == "not_free"
    assert result.probed_live is False


def test_dead_and_timeout_models_carried_forward_without_calls(tmp_path: Path) -> None:
    """Preflight dead (404/410) and timeout (90s) models are carried forward with zero calls."""
    out_dir = tmp_path / "matrix"
    survey = ModelSurvey(
        config=SurveyConfig(
            output_dir=out_dir,
            nvidia_api_key="nvapi-test-key",
            live_calls_enabled=False,
        )
    )

    # 1. Dead 404 model
    result_dead = survey.evaluate_model(
        provider="nvidia",
        model_id="01-ai/yi-large",
        candidate_meta={"model": "01-ai/yi-large", "status": "fails", "http_status": 404},
    )
    assert result_dead.status == SurveyStatus.FAILS
    assert "404" in result_dead.failure_reason or "dead" in result_dead.failure_reason
    assert result_dead.probed_live is False

    # 2. Timeout model
    result_timeout = survey.evaluate_model(
        provider="nvidia",
        model_id="openai/gpt-oss-20b",
        candidate_meta={
            "model": "openai/gpt-oss-20b",
            "status": "fails",
            "failure_reason": "timeout_90s",
        },
    )
    assert result_timeout.status == SurveyStatus.FAILS
    assert "timeout" in result_timeout.failure_reason
    assert result_timeout.probed_live is False


def test_402_billing_halts_provider_immediately(tmp_path: Path) -> None:
    """HTTP 402 Payment Required halts the provider immediately for the rest of the run."""
    with LocalHTTPFailureServer() as server:
        server.set_response(
            status_code=402,
            body={"error": {"message": "Insufficient balance or payment required"}},
        )

        out_dir = tmp_path / "matrix"
        survey = ModelSurvey(
            config=SurveyConfig(
                output_dir=out_dir,
                openrouter_api_key="sk-or-test",
                openrouter_base_url=server.base_url,
                live_calls_enabled=True,
            )
        )

        # First model triggers 402
        res1 = survey.probe_live_model("openrouter", "test-model-1:free")
        assert res1.status == SurveyStatus.FAILS
        assert "billing" in res1.failure_reason.lower() or "402" in res1.failure_reason
        assert survey.is_provider_halted("openrouter") is True

        # Second model is skipped because provider is halted
        res2 = survey.evaluate_model(
            provider="openrouter",
            model_id="test-model-2:free",
            candidate_meta={"model": "test-model-2:free", "status": "works"},
        )
        assert res2.status == SurveyStatus.UNTESTED
        assert "provider_halted" in res2.failure_reason


def test_daily_cap_exhaustion_marks_models_untested(tmp_path: Path) -> None:
    """When daily call limit is reached, remaining models are left untested."""
    out_dir = tmp_path / "matrix"
    ledger_path = tmp_path / "live-calls.json"

    survey = ModelSurvey(
        config=SurveyConfig(
            output_dir=out_dir,
            openrouter_api_key="sk-or-test",
            ledger_path=ledger_path,
            max_openrouter_daily=2,
            live_calls_enabled=True,
        )
    )

    # Exhaust the 2-call quota in ledger
    survey.ledger.record_call("openrouter", "m1")
    survey.ledger.record_call("openrouter", "m2")

    res = survey.evaluate_model(
        provider="openrouter",
        model_id="dots-studio/dots-3-note-preview:free",
        candidate_meta={"model": "dots-studio/dots-3-note-preview:free", "status": "works"},
    )
    assert res.status == SurveyStatus.UNTESTED
    assert "daily_limit" in res.failure_reason.lower() or "cap" in res.failure_reason.lower()


def test_matrix_json_and_md_generation(tmp_path: Path) -> None:
    """Survey writes valid model-matrix.json and model-matrix.md files."""
    out_dir = tmp_path / "matrix"
    survey = ModelSurvey(
        config=SurveyConfig(
            output_dir=out_dir,
            live_calls_enabled=False,
        )
    )

    survey.run_survey()

    json_file = out_dir / "model-matrix.json"
    md_file = out_dir / "model-matrix.md"

    assert json_file.exists()
    assert md_file.exists()

    data: dict[str, Any] = json.loads(json_file.read_text(encoding="utf-8"))
    assert "survey_date" in data
    assert "models" in data
    assert len(data["models"]) > 0

    md_text = md_file.read_text(encoding="utf-8")
    assert "# UNSQL — AI Model Capability & Verification Matrix" in md_text
    assert "| Provider | Model | Freeness | Status | Latency |" in md_text
