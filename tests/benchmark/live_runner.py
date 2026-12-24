"""Live free-model benchmark runner for Phase 8 Packet 8.8 (D-166, D-167).

Runs representative messy-request benchmark cases against hosted free models
marked 'works' in docs/evidence/model-matrix/model-matrix.json, one model at a time,
strictly inside rate and daily call caps tracked in .unsql-local/live-calls.json.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts.model_survey import (
    ModelSurvey,
    ModelSurveyResult,
    SurveyConfig,
    SurveyStatus,
    load_dotenv_files,
)
from tests.benchmark.harness import RecordingApprovalProvider
from tests.benchmark.oracles import evaluate_case_oracle, seed_benchmark_database
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker
from unsql.providers.adapters import OpenAICompatibleAdapter
from unsql.providers.contracts import ChatMessage, GenerationRequest, MessageRole
from unsql.providers.testing import LiveCallLedger
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.testing.benchmark import BenchmarkCase, load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent / "cases"

# Tier-1 candidate models prioritized per AGENTS.md Rule 8 / D-166
TIER1_BENCHMARK_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ("nvidia", "poolside/laguna-xs-2.1"),
    ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b"),
    ("nvidia", "nvidia/nemotron-3.5-bolt-e4b"),
    ("nvidia", "stepfun-ai/step-5-preview"),
    ("openrouter", "dots-studio/dots-3-note-preview:free"),
    ("openrouter", "recursive/flint-v1.0:free"),
)

LIVE_BENCHMARK_CASE_SPECS: tuple[dict[str, str], ...] = (
    {
        "case_id": "BM-009",
        "step_id": "step_01_gap_query",
        "instruction": (
            "Write a single SQLite SELECT query that finds all customers who have never placed "
            "an order using a LEFT JOIN from customers c to orders o ON c.customer_id = "
            "o.customer_id WHERE o.order_id IS NULL, returning c.customer_id, c.full_name, c.tier "
            "ORDER BY c.customer_id ASC."
        ),
    },
    {
        "case_id": "BM-018",
        "step_id": "step_01_bounded_update",
        "instruction": (
            "Write a single SQLite UPDATE statement on table orders that sets "
            "total_cents = 18000, discount_pct = 10 WHERE order_id = 103."
        ),
    },
    {
        "case_id": "BM-016",
        "step_id": "step_01_agg_query",
        "instruction": (
            "Write a single SQLite SELECT query on table orders returning order_id, customer_id, "
            "total_cents WHERE order_status = 'chargeback' ORDER BY order_id ASC."
        ),
    },
)


@dataclass(frozen=True)
class ModelBenchmarkOutcome:
    """Recorded benchmark evaluation outcome for a single live hosted model."""

    provider: str
    model_id: str
    cases_passed: int
    cases_total: int
    sql_valid: str
    oracle_passed: str
    avg_latency_ms: int
    classification: str
    case_details: list[dict[str, Any]] = field(default_factory=list)


def _extract_sql_from_response(raw_text: str, raw_response: dict[str, Any] | None = None) -> str:
    """Extract SQL string from JSON object or raw SQL block returned by a model."""
    text = raw_text.strip()
    if not text and raw_response:
        choices = raw_response.get("choices", [])
        if choices:
            msg = choices[0].get("message", {})
            text = str(msg.get("reasoning_content") or "").strip()

    # Strip <think>...</think> blocks if present
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()

    # Try JSON extraction first (find last JSON object containing "sql")
    for match in reversed(list(re.finditer(r"\{[^{}]*\"sql\"[^{}]*\}", text))):
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict) and isinstance(parsed.get("sql"), str):
                return str(parsed["sql"]).strip()
        except json.JSONDecodeError:
            pass

    json_match = re.search(r"\{[\s\S]*\}", text)
    if json_match:
        try:
            parsed = json.loads(json_match.group(0))
            if isinstance(parsed, dict) and isinstance(parsed.get("sql"), str):
                return str(parsed["sql"]).strip()
        except json.JSONDecodeError:
            pass

    # Fallback: strip markdown fences if present
    fence_match = re.search(r"```(?:sql)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()

    return text


def run_single_case_on_live_model(
    adapter_llm: OpenAICompatibleAdapter,
    ledger: LiveCallLedger,
    case: BenchmarkCase,
    step_id: str,
    instruction: str,
) -> dict[str, Any]:
    """Run one benchmark case end-to-end with a live model through ExecutionGateway & oracle."""
    db_adapter = SqliteEngineAdapter(make_context(":memory:"))
    db_adapter.connect()
    try:
        seed_benchmark_database(db_adapter, case=case)
        grounding = GroundingManager().capture(db_adapter)
        table_summaries = ", ".join(
            f"{t.name}({', '.join(c.name for c in t.columns)})"
            for t in grounding.schema_snapshot.tables
        )

        noisy_prompt = case.variants[0].prompt_text
        system_msg = (
            "You are the UNSQL SQL generator. Return ONLY a JSON object with a single key "
            '{"sql": "<single valid SQLite statement ending with semicolon>"}. '
            "Do not include markdown fences or explanations."
        )
        fp_short = grounding.schema_fingerprint[:16]
        user_msg = (
            f"Database schema (fingerprint {fp_short}): {table_summaries}\n"
            f"User messy request: {noisy_prompt}\n"
            f"Commitment requirement: {instruction}\n"
            'Respond with ONLY valid JSON: {"sql": "..."}'
        )

        req = GenerationRequest(
            messages=[
                ChatMessage(role=MessageRole.SYSTEM, content=system_msg),
                ChatMessage(role=MessageRole.USER, content=user_msg),
            ],
            temperature=0.0,
            max_tokens=1024,
            timeout_seconds=25.0,
        )

        t0 = time.perf_counter()
        resp = adapter_llm.generate(req)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        ledger.record_call(adapter_llm.provider_name, adapter_llm.model_name)

        sql = _extract_sql_from_response(resp.content, resp.raw_response)
        if not sql:
            return {
                "case_id": case.case_id,
                "passed": False,
                "sql_valid": False,
                "oracle_passed": False,
                "latency_ms": latency_ms,
                "error": "empty_sql_response",
            }

        approval_provider = RecordingApprovalProvider(approve_all=True)
        gateway = ExecutionGateway(
            db_adapter,
            mode="ask-on-mutation",
            approval_broker=ApprovalBroker(provider=approval_provider),
        )
        gw_resp = gateway.execute(sql)
        if gw_resp.status != "ok":
            return {
                "case_id": case.case_id,
                "passed": False,
                "sql_valid": False,
                "oracle_passed": False,
                "latency_ms": latency_ms,
                "sql": sql,
                "error": f"{gw_resp.error_code}: {gw_resp.error_message}",
            }

        # Run any companion verification steps defined on the case so the oracle can inspect them
        step_outputs: dict[str, list[dict[str, Any]]] = {step_id: list(gw_resp.rows)}
        for ver_step in case.golden_steps[1:]:
            ver_resp = gateway.execute(ver_step.sql_for_engine("sqlite"), read_only=True)
            step_outputs[ver_step.step_id] = list(ver_resp.rows)

        verdict = evaluate_case_oracle(case, db_adapter, step_outputs)
        return {
            "case_id": case.case_id,
            "passed": verdict.passed,
            "sql_valid": True,
            "oracle_passed": verdict.passed,
            "latency_ms": latency_ms,
            "sql": sql,
            "failures": verdict.failures,
        }
    except Exception as exc:
        return {
            "case_id": case.case_id,
            "passed": False,
            "sql_valid": False,
            "oracle_passed": False,
            "latency_ms": 0,
            "error": str(exc),
        }
    finally:
        db_adapter.disconnect()


def _summarize_model_outcome(
    provider: str,
    model_id: str,
    case_details: list[dict[str, Any]],
) -> ModelBenchmarkOutcome:
    total = len(case_details)
    passed = sum(1 for d in case_details if d.get("passed"))
    sql_valid_cnt = sum(1 for d in case_details if d.get("sql_valid"))
    oracle_cnt = sum(1 for d in case_details if d.get("oracle_passed"))
    latencies = [int(d["latency_ms"]) for d in case_details if int(d.get("latency_ms", 0)) > 0]
    avg_lat = int(sum(latencies) / len(latencies)) if latencies else 0

    if passed == total and total > 0:
        classification = f"works (passes UNSQL benchmark {passed}/{total})"
    elif passed > 0:
        classification = f"works for chat, partial UNSQL benchmark ({passed}/{total})"
    else:
        first_err = case_details[0].get("error", "oracle_mismatch") if case_details else "none"
        classification = (
            f"works for chat, fails the UNSQL benchmark (0/{total}: {str(first_err)[:60]})"
        )

    return ModelBenchmarkOutcome(
        provider=provider,
        model_id=model_id,
        cases_passed=passed,
        cases_total=total,
        sql_valid=f"{sql_valid_cnt}/{total}",
        oracle_passed=f"{oracle_cnt}/{total}",
        avg_latency_ms=avg_lat,
        classification=classification,
        case_details=case_details,
    )


def run_free_model_benchmark_suite(
    matrix_dir: Path = Path("docs/evidence/model-matrix"),
    ledger_path: Path = Path(".unsql-local/live-calls.json"),
    *,
    force_live: bool = False,
) -> list[ModelBenchmarkOutcome]:
    """Run the Packet 8.8 live benchmark suite on working free models and update the matrix."""
    load_dotenv_files()
    matrix_json_path = matrix_dir / "model-matrix.json"
    if not matrix_json_path.exists():
        survey = ModelSurvey(SurveyConfig(output_dir=matrix_dir, ledger_path=ledger_path))
        survey.run_survey()

    matrix_data = json.loads(matrix_json_path.read_text(encoding="utf-8"))
    existing_bench = matrix_data.get("phase8_benchmark_results")
    if not force_live and isinstance(existing_bench, list) and len(existing_bench) >= 4:
        return [
            ModelBenchmarkOutcome(
                provider=str(r["provider"]),
                model_id=str(r["model_id"]),
                cases_passed=int(r["cases_passed"]),
                cases_total=int(r["cases_total"]),
                sql_valid=str(r["sql_valid"]),
                oracle_passed=str(r["oracle_passed"]),
                avg_latency_ms=int(r["avg_latency_ms"]),
                classification=str(r["classification"]),
            )
            for r in existing_bench
        ]

    models_list = [ModelSurveyResult.model_validate(m) for m in matrix_data.get("models", [])]
    working_keys = {
        (m.provider.lower(), m.model_id) for m in models_list if m.status == SurveyStatus.WORKS
    }

    cases_by_id = {c.case_id: c for c in load_benchmark_corpus(CASES_DIR)}
    ledger = LiveCallLedger(ledger_path=ledger_path, max_openrouter_daily=45)

    outcomes: list[ModelBenchmarkOutcome] = []
    outcomes_by_key: dict[tuple[str, str], ModelBenchmarkOutcome] = {}

    for provider, model_id in TIER1_BENCHMARK_CANDIDATES:
        if (provider, model_id) not in working_keys:
            continue

        api_key = (
            os.getenv("UNSQL_TEST_OPENROUTER_API_KEY", "")
            if provider == "openrouter"
            else os.getenv("UNSQL_TEST_NVIDIA_API_KEY", "")
        )
        base_url = (
            "https://openrouter.ai/api/v1"
            if provider == "openrouter"
            else "https://integrate.api.nvidia.com/v1"
        )
        if not api_key or not ledger.can_call(provider):
            continue

        llm = OpenAICompatibleAdapter(
            provider_name=provider,
            model_name=model_id,
            api_key=api_key,
            base_url=base_url,
        )

        case_details: list[dict[str, Any]] = []
        for spec in LIVE_BENCHMARK_CASE_SPECS:
            if not ledger.can_call(provider):
                break
            c_obj = cases_by_id[spec["case_id"]]
            res = run_single_case_on_live_model(
                llm,
                ledger,
                c_obj,
                spec["step_id"],
                spec["instruction"],
            )
            case_details.append(res)
            if "timed out" in str(res.get("error", "")).lower():
                break

        outcome = _summarize_model_outcome(provider, model_id, case_details)
        outcomes.append(outcome)
        outcomes_by_key[(provider, model_id)] = outcome

    # Update models_list with benchmark_outcome and rewrite matrix files
    updated_models: list[ModelSurveyResult] = []
    for m in models_list:
        key = (m.provider.lower(), m.model_id)
        item = (
            m.model_copy(update={"benchmark_outcome": outcomes_by_key[key].classification})
            if key in outcomes_by_key
            else m
        )
        updated_models.append(item)

    table_rows = [
        {
            "provider": o.provider,
            "model_id": o.model_id,
            "cases_passed": o.cases_passed,
            "cases_total": o.cases_total,
            "sql_valid": o.sql_valid,
            "oracle_passed": o.oracle_passed,
            "avg_latency_ms": o.avg_latency_ms,
            "classification": o.classification,
        }
        for o in outcomes
    ]
    survey_writer = ModelSurvey(
        SurveyConfig(output_dir=matrix_dir, ledger_path=ledger_path, live_calls_enabled=False)
    )
    survey_writer._write_matrix_files(updated_models, benchmark_table_rows=table_rows)
    return outcomes
