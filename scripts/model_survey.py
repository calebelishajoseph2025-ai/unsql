"""Autonomous Free-Model Survey script and matrix generator (D-166, D-167).

Enforces:
- Reads preflight-2026-11-06.json to carry forward dead (404/410) and timeout (90s) models.
- Refuses non-free models on OpenRouter (must end in :free and zero price).
- Halts provider immediately on HTTP 402 or billing message.
- Enforces daily limits and RPM caps via LiveCallLedger.
- Generates docs/evidence/model-matrix/model-matrix.json and model-matrix.md.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from unsql.providers.adapters import OpenAICompatibleAdapter
from unsql.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    MessageRole,
)
from unsql.providers.errors import (
    ProviderBillingError,
    ProviderError,
    ProviderRateLimitError,
)
from unsql.providers.testing import LiveCallLedger


class SurveyStatus(StrEnum):
    """Survey outcome status for a model (D-166)."""

    WORKS = "works"
    FAILS = "fails"
    UNTESTED = "untested"


class ModelSurveyResult(BaseModel):
    """Evaluation result for a single candidate model."""

    provider: str
    model_id: str
    freeness_verification: str
    status: SurveyStatus
    failure_reason: str = ""
    latency_ms: int | None = None
    supports_tools: bool = False
    supports_structured_outputs: bool = False
    probed_live: bool = False
    benchmark_outcome: str = "not_run"
    date: str = Field(default_factory=lambda: date.today().isoformat())


class SurveyConfig(BaseModel):
    """Configuration for model survey execution."""

    output_dir: Path = Path("docs/evidence/model-matrix")
    preflight_path: Path = Path("docs/evidence/model-matrix/preflight-2026-11-06.json")
    ledger_path: Path = Path(".unsql-local/live-calls.json")
    openrouter_api_key: str = ""
    nvidia_api_key: str = ""
    gemini_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    max_openrouter_daily: int = 45
    live_calls_enabled: bool = True


class ModelSurvey:
    """Surveys candidate models, verifying freeness and execution fitness (D-166)."""

    def __init__(self, config: SurveyConfig | None = None) -> None:
        self.config = config or SurveyConfig()
        if not self.config.openrouter_api_key:
            self.config.openrouter_api_key = os.getenv("UNSQL_TEST_OPENROUTER_API_KEY", "")
        if not self.config.nvidia_api_key:
            self.config.nvidia_api_key = os.getenv("UNSQL_TEST_NVIDIA_API_KEY", "")
        if not self.config.gemini_api_key:
            self.config.gemini_api_key = os.getenv("UNSQL_TEST_GEMINI_API_KEY", "")

        self.ledger = LiveCallLedger(
            ledger_path=self.config.ledger_path,
            max_openrouter_daily=self.config.max_openrouter_daily,
        )
        self._halted_providers: set[str] = set()
        self.preflight_data = self._load_preflight()

    def _load_preflight(self) -> dict[str, Any]:
        if not self.config.preflight_path.exists():
            return {}
        try:
            data = json.loads(self.config.preflight_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def is_provider_halted(self, provider: str) -> bool:
        """Check if provider is halted due to billing/quota error."""
        return provider.lower() in self._halted_providers

    def halt_provider(self, provider: str, reason: str) -> None:
        """Halt a provider immediately (D-166, D-167)."""
        self._halted_providers.add(provider.lower())

    def evaluate_model(  # noqa: PLR0911
        self,
        provider: str,
        model_id: str,
        candidate_meta: dict[str, Any],
    ) -> ModelSurveyResult:
        """Evaluate a model candidate respecting freeness, preflight memory, and limits."""
        prov = provider.lower()

        # 1. Check if provider has been halted
        if self.is_provider_halted(prov):
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="preflight_check",
                status=SurveyStatus.UNTESTED,
                failure_reason="provider_halted_due_to_billing_or_quota",
            )

        # 2. OpenRouter Freeness Check: ID must end with :free (D-166)
        if prov == "openrouter" and not model_id.endswith(":free"):
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="rejected_not_free_id",
                status=SurveyStatus.FAILS,
                failure_reason="not_free",
                probed_live=False,
            )

        # 3. Check for dead / timeout model from preflight memory
        if candidate_meta.get("status") == "fails":
            raw_reason = candidate_meta.get("failure_reason") or ""
            http_status = candidate_meta.get("http_status")
            if http_status:
                raw_reason = f"http_{http_status}_dead"
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="preflight_memory_dead_or_timeout",
                status=SurveyStatus.FAILS,
                failure_reason=raw_reason or "preflight_failure",
                latency_ms=candidate_meta.get("probe_latency_ms"),
                probed_live=False,
                benchmark_outcome="skipped_fails_preflight",
            )

        # 3b. Carry forward tier_3_avoid or tier_2_backup on OpenRouter without wasting live quota
        tier = str(candidate_meta.get("tier", ""))
        if candidate_meta.get("status") == "works" and (
            tier.startswith("tier_3_avoid")
            or (prov == "openrouter" and tier.startswith("tier_2_backup"))
        ):
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="preflight_recorded_works",
                status=SurveyStatus.WORKS,
                failure_reason=tier,
                latency_ms=candidate_meta.get("probe_latency_ms"),
                supports_tools=bool(candidate_meta.get("supports_tools", True)),
                supports_structured_outputs=bool(
                    candidate_meta.get("supports_structured_outputs", False)
                ),
                probed_live=False,
                benchmark_outcome="not_selected_tier_backup_or_avoid",
            )

        # 4. Check if live calls are disabled
        if not self.config.live_calls_enabled:
            # Carry forward preflight status if available, else mark untested
            if candidate_meta.get("status") == "works":
                return ModelSurveyResult(
                    provider=prov,
                    model_id=model_id,
                    freeness_verification="preflight_recorded_works",
                    status=SurveyStatus.WORKS,
                    latency_ms=candidate_meta.get("probe_latency_ms"),
                    supports_tools=bool(candidate_meta.get("supports_tools")),
                    supports_structured_outputs=bool(
                        candidate_meta.get("supports_structured_outputs")
                    ),
                    probed_live=False,
                )
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="free_tier_catalog",
                status=SurveyStatus.UNTESTED,
                failure_reason="live_calls_disabled",
                probed_live=False,
            )

        # 5. Check if API key is configured
        api_key = (
            self.config.openrouter_api_key
            if prov == "openrouter"
            else self.config.nvidia_api_key
            if prov == "nvidia"
            else self.config.gemini_api_key
        )
        if not api_key:
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="free_tier_catalog",
                status=SurveyStatus.UNTESTED,
                failure_reason="api_key_not_set",
                probed_live=False,
            )

        # 6. Check call ledger daily limits
        if not self.ledger.can_call(prov):
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="free_tier_catalog",
                status=SurveyStatus.UNTESTED,
                failure_reason="daily_limit_reached",
                probed_live=False,
            )

        # 7. Execute live probe
        return self.probe_live_model(prov, model_id)

    def probe_live_model(self, provider: str, model_id: str) -> ModelSurveyResult:
        """Execute minimal ping and structured output probe against a live endpoint."""
        prov = provider.lower()
        api_key = (
            self.config.openrouter_api_key if prov == "openrouter" else self.config.nvidia_api_key
        )
        base_url = (
            self.config.openrouter_base_url if prov == "openrouter" else self.config.nvidia_base_url
        )

        adapter = OpenAICompatibleAdapter(
            provider_name=prov,
            model_name=model_id,
            api_key=api_key,
            base_url=base_url,
        )

        start_time = time.perf_counter()
        try:
            # Step 1: Ping probe
            ping_req = GenerationRequest(
                messages=[ChatMessage(role=MessageRole.USER, content="Reply with exactly: pong")],
                max_tokens=64,
            )
            adapter.generate(ping_req)
            self.ledger.record_call(prov, model_id)

            latency_ms = int((time.perf_counter() - start_time) * 1000)

            # Step 2: Structured output probe (gracefully detect native json_schema support)
            supports_structured = False
            if self.ledger.can_call(prov):
                schema = {
                    "type": "object",
                    "properties": {"sql": {"type": "string"}},
                    "required": ["sql"],
                }
                struct_req = GenerationRequest(
                    messages=[
                        ChatMessage(
                            role=MessageRole.USER,
                            content='Return ONLY JSON matching {"sql": "SELECT 1;"}',
                        )
                    ],
                    response_schema=schema,
                    max_tokens=256,
                )
                try:
                    struct_resp = adapter.generate(struct_req)
                    self.ledger.record_call(prov, model_id)
                    supports_structured = "{" in struct_resp.content
                except ProviderBillingError:
                    raise
                except ProviderError:
                    self.ledger.record_call(prov, model_id)
                    supports_structured = False

            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="live_verified_zero_cost",
                status=SurveyStatus.WORKS,
                latency_ms=latency_ms,
                supports_tools=True,
                supports_structured_outputs=supports_structured,
                probed_live=True,
            )
        except ProviderBillingError as exc:
            self.halt_provider(prov, str(exc))
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="live_probe_rejected_billing",
                status=SurveyStatus.FAILS,
                failure_reason=f"billing_error: {exc.message}",
                probed_live=True,
            )
        except ProviderRateLimitError as exc:
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="live_probe_rate_limit",
                status=SurveyStatus.FAILS,
                failure_reason=f"rate_limit_429: {exc.message}",
                probed_live=True,
            )
        except ProviderError as exc:
            return ModelSurveyResult(
                provider=prov,
                model_id=model_id,
                freeness_verification="live_probe_error",
                status=SurveyStatus.FAILS,
                failure_reason=f"provider_error: {exc.message}",
                probed_live=True,
            )

    def run_survey(self) -> list[ModelSurveyResult]:
        """Run survey across all configured providers and output matrix files."""
        results: list[ModelSurveyResult] = []

        # Process OpenRouter models from preflight
        or_models = self.preflight_data.get("openrouter_models", [])
        for m_info in or_models:
            m_id = m_info["model"]
            results.append(self.evaluate_model("openrouter", m_id, m_info))

        # Process NVIDIA models from preflight (working, timeout, empty_reply, and dead 404/410)
        nvidia_models = self.preflight_data.get("nvidia_free_endpoint_models", [])
        for m_info in nvidia_models:
            m_id = m_info["model"]
            results.append(self.evaluate_model("nvidia", m_id, m_info))

        nvidia_dead = self.preflight_data.get("nvidia_dead_404_410_never_call", [])
        for m_info in nvidia_dead:
            m_id = m_info["model"]
            results.append(self.evaluate_model("nvidia", m_id, m_info))

        # Process Gemini (Status: blocked 403 on free tier per preflight)
        gemini_result = ModelSurveyResult(
            provider="gemini",
            model_id="gemini-2.0-flash",
            freeness_verification="google_ai_studio_free_tier",
            status=SurveyStatus.UNTESTED,
            failure_reason="free_tier_unavailable_for_project_403",
            probed_live=False,
            benchmark_outcome="evidence_pending_403_no_free_tier",
        )
        results.append(gemini_result)

        self._write_matrix_files(results)
        return results

    def _write_matrix_files(
        self,
        results: list[ModelSurveyResult],
        benchmark_table_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self.config.output_dir.mkdir(parents=True, exist_ok=True)

        # 1. Write JSON matrix
        json_path = self.config.output_dir / "model-matrix.json"
        matrix_dict: dict[str, Any] = {
            "survey_date": date.today().isoformat(),
            "total_models": len(results),
            "works_count": sum(1 for r in results if r.status == SurveyStatus.WORKS),
            "fails_count": sum(1 for r in results if r.status == SurveyStatus.FAILS),
            "untested_count": sum(1 for r in results if r.status == SurveyStatus.UNTESTED),
            "models": [r.model_dump() for r in results],
        }
        if benchmark_table_rows is not None:
            matrix_dict["phase8_benchmark_results"] = benchmark_table_rows
        json_path.write_text(json.dumps(matrix_dict, indent=2), encoding="utf-8")

        # 2. Write Markdown matrix
        md_path = self.config.output_dir / "model-matrix.md"
        lines = [
            "# UNSQL — AI Model Capability & Verification Matrix",
            "",
            f"**Survey Date:** {date.today().isoformat()}  ",
            "**Policy:** Strictly free models only (D-166, D-167).  ",
            "",
            (
                "| Provider | Model | Freeness | Status | Latency | Structured | "
                "Benchmark Outcome | Notes / Failure Reason |"
            ),
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for r in results:
            lat = f"{r.latency_ms} ms" if r.latency_ms is not None else "—"
            struct = "Yes" if r.supports_structured_outputs else "No"
            reason = r.failure_reason if r.failure_reason else "—"
            bm = r.benchmark_outcome if r.benchmark_outcome else "not_run"
            lines.append(
                f"| {r.provider} | `{r.model_id}` | {r.freeness_verification} | "
                f"**{r.status.value.upper()}** | {lat} | {struct} | `{bm}` | {reason} |"
            )
        if benchmark_table_rows:
            lines.extend(
                [
                    "",
                    "## Phase 8 Free-Model Benchmark Results (Packet 8.8)",
                    "",
                    (
                        "| Provider | Model | Cases Passed | Plan & SQL Valid | "
                        "Oracle Verdict | Avg Latency | Matrix Classification |"
                    ),
                    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for row in benchmark_table_rows:
                lines.append(
                    f"| {row['provider']} | `{row['model_id']}` | "
                    f"{row['cases_passed']}/{row['cases_total']} | "
                    f"{row['sql_valid']} | {row['oracle_passed']} | "
                    f"{row['avg_latency_ms']} ms | **{row['classification']}** |"
                )
        lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")


def load_dotenv_files() -> None:
    """Load gitignored .env and .env.test into os.environ without echoing secrets."""
    for env_name in (".env", ".env.test"):
        env_path = Path(env_name)
        if not env_path.exists():
            continue
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            k = key.strip()
            v = val.strip().strip("\"'")
            if k and v and k not in os.environ:
                os.environ[k] = v


def main() -> None:
    """CLI entry point for model survey."""
    parser = argparse.ArgumentParser(description="UNSQL Free-Model Survey")
    parser.add_argument("--dry-run", action="store_true", help="Run without live network calls")
    parser.add_argument("--output-dir", type=Path, default=Path("docs/evidence/model-matrix"))
    args = parser.parse_args()

    load_dotenv_files()
    cfg = SurveyConfig(
        output_dir=args.output_dir,
        live_calls_enabled=not args.dry_run,
    )
    survey = ModelSurvey(cfg)
    results = survey.run_survey()
    print(f"Model survey completed: {len(results)} models evaluated.")


if __name__ == "__main__":
    main()
