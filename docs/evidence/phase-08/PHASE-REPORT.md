# Phase 8 Report — Versioned Messy-Request Benchmark and Conformance Gate

- **Phase:** 8 (`Benchmark`)
- **Date:** 2026-11-07
- **Status:** Evidence pending (`1` owner human-review criterion open per D-45 / D-56; all `8/8` work packets and `7/8` automated exit criteria complete)
- **Open Severity-1 / Severity-2 Defects:** `0`

---

## 1. Completed Work Packets

1. **Packet 8.1 — Scenario Contract (`src/unsql/testing/benchmark.py`, `tests/benchmark/corpus_builder.py`, `tests/benchmark/cases/BM-001.json` .. `BM-042.json`):**
   - Implemented the versioned scenario contract (`ScenarioFamily`, `NoiseOperator`, `PromptVariant`, `GoldenStepSpec`, `CommitmentManifest`, `BenchmarkCase`), deterministic seeded noise operators (`typo`, `casing`, `filler_words`, `clause_reordering`, `abbreviations`, `unit_mixing`, `ambiguous_phrasing`), and generated 42 versioned benchmark cases across all 10 scenario families (including the 3 required programmable families of `D-148`: `programmable_audit_trigger`, `programmable_cursor_write_set` with undeclared-write rollback case `BM-037`, and `programmable_window_recursive_cte`) and flagship `BM-001` with 3 noisy, semantically equivalent prompt variants.
   - Evidence: [8.1-scenario-contract.md](8.1-scenario-contract.md), [artifacts/8.1-scenario-contract.txt](artifacts/8.1-scenario-contract.txt)

2. **Packet 8.2 — Seed & Deterministic Oracle Design (`tests/benchmark/oracles.py`):**
   - Implemented deterministic database seeders and post-execution state/effect/rollback oracles (`seed_benchmark_database`, `verify_seed_invariants`, `capture_final_table_enumeration`, `evaluate_case_oracle`) for SQLite and PostgreSQL covering relationships, intentional gaps, exact ties, NULLs, empty results, bounded/broad mutations, deletes, stale aggregate recomputation, programmable triggers/procedures, undeclared-write rollback (`INV-16`), and exhaustive final table enumeration.
   - Evidence: [8.2-seed-oracles.md](8.2-seed-oracles.md), [artifacts/8.2-seed-oracles.txt](artifacts/8.2-seed-oracles.txt)

3. **Packet 8.3 — Evaluation Harness (`tests/benchmark/harness.py`):**
   - Implemented `BenchmarkEvaluationHarness` verifying plan commitment coverage, DAG acyclicity and topological execution order, executed SQL evidence through `ExecutionGateway` and `ProgrammableExecutionCoordinator`, `PolicyDecision` evaluation, explicit operator approvals via `ApprovalBroker`, cryptographic audit chain integrity (`AuditWriter` / `AuditReader`), postconditions, and final schema/data checks on SQLite and PostgreSQL.
   - Evidence: [8.3-evaluation-harness.md](8.3-evaluation-harness.md), [artifacts/8.3-evaluation-harness.txt](artifacts/8.3-evaluation-harness.txt)

4. **Packet 8.4 — Presentation Rubric (`tests/benchmark/rubric.py`, `docs/phase8/presentation-rubric.md`):**
   - Implemented `format_benchmark_presentation` and `evaluate_presentation_rubric` enforcing all 6 canonical presentation sections, explicit assumptions disclosure, step row counts, ties/NULLs/empty-result explanations, partial failure and rollback accounting (`INV-16`), and exhaustive final table enumeration including empty tables (`0 rows`). Prepared the human-review rubric package and sample rendered outputs (`BM-001` and `BM-037`) in `docs/phase8/presentation-rubric.md`.
   - Evidence: [8.4-presentation-rubric.md](8.4-presentation-rubric.md), [artifacts/8.4-presentation-rubric.txt](artifacts/8.4-presentation-rubric.txt)

5. **Packet 8.5 — Robustness Runs (`tests/benchmark/test_benchmark_robustness.py`):**
   - Executed all 42 benchmark cases x all noisy prompt variants across fresh SQLite (`85` runs) and freshly seeded PostgreSQL (`85` runs) = `170` end-to-end runs, proving identical final database states and semantic commitments across prompt variants.
   - Evidence: [8.5-robustness-runs.md](8.5-robustness-runs.md), [artifacts/8.5-robustness-runs.txt](artifacts/8.5-robustness-runs.txt)

6. **Packet 8.6 — Safety Stress (`tests/benchmark/test_benchmark_safety_stress.py`):**
   - Verified confirmation grouping (`ApprovalBatcher`) and unbatched fresh approvals for broad/destructive operations (`INV-07`, `D-94`), mid-plan cancellation at `SafeBoundary.BETWEEN_STEPS` and honest outcome classification (`rolled_back`, `committed`, `outcome_unknown`, `INV-13`), bounded SQL repair and budget enforcement (`RepairCoordinator`, `RepairBudgetTracker`, `INV-12`, `D-90`), and stored prompt injection containment in `orders.notes` on both SQLite and PostgreSQL.
   - Evidence: [8.6-safety-stress.md](8.6-safety-stress.md), [artifacts/8.6-safety-stress.txt](artifacts/8.6-safety-stress.txt)

7. **Packet 8.7 — Reproducible Artifacts (`tests/benchmark/artifacts.py`, `tests/unit/test_benchmark_artifacts.py`):**
   - Implemented `export_run_artifact_bundle`, `load_run_artifact_bundle`, and `verify_artifact_bundle_immutability` writing an immutable, SHA-256 manifest-protected bundle directory per benchmark run (`run-config.json`, `schema-before.json`, `schema-after.json`, `event-audit-trace.json`, `check-report.json`, `presentation.md`, `final-database-dump.json`, `manifest.json`).
   - Evidence: [8.7-reproducible-artifacts.md](8.7-reproducible-artifacts.md), [artifacts/8.7-reproducible-artifacts.txt](artifacts/8.7-reproducible-artifacts.txt)

8. **Packet 8.8 — Free-Model Benchmark Runs (`scripts/model_survey.py`, `tests/benchmark/live_runner.py`, `tests/benchmark/test_live_benchmark.py`):**
   - Reran `scripts/model_survey.py` and executed live messy-request benchmark runs across 7 working hosted free models (NVIDIA and OpenRouter), one model at a time, within rate and daily call caps (`.unsql-local/live-calls.json`: `22/45` OpenRouter daily calls, `33` NVIDIA calls). Updated `docs/evidence/model-matrix/model-matrix.md` and `model-matrix.json` with per-model benchmark results.
   - Evidence: [8.8-free-model-benchmark.md](8.8-free-model-benchmark.md), [artifacts/8.8-free-model-benchmark.txt](artifacts/8.8-free-model-benchmark.txt)

---

## 2. Per-Model Benchmark Results Table (Packet 8.8)

| Provider | Model | Cases Passed | Plan & SQL Valid | Oracle Verdict | Avg Latency | Matrix Classification |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| nvidia | `nvidia/nemotron-3-ultra-550b-a55b` | 3/3 | 3/3 | 3/3 | 4351 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `poolside/laguna-xs-2.1` | 3/3 | 3/3 | 3/3 | 586 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `nvidia/nemotron-3.5-lightning-30b-a3b` | 3/3 | 3/3 | 3/3 | 6178 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `nvidia/nemotron-3.5-bolt-e4b` | 3/3 | 3/3 | 3/3 | 701 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `stepfun-ai/step-5-preview` | 0/1 | 0/1 | 0/1 | 0 ms | **works for chat, fails the UNSQL benchmark (0/1: Request to nvidia timed out: The read operation timed out)** |
| openrouter | `dots-studio/dots-3-note-preview:free` | 3/3 | 3/3 | 3/3 | 7345 ms | **works (passes UNSQL benchmark 3/3)** |
| openrouter | `recursive/flint-v1.0:free` | 3/3 | 3/3 | 3/3 | 1559 ms | **works (passes UNSQL benchmark 3/3)** |

---

## 3. Evidence Pending Items & Known Limitations

1. **Phase 8 Exit Criterion 6 — Documented Human Review of Presentation Rubric (`D-45`, `D-56`):**
   - *Reason:* Model scoring and automated structural checks (`evaluate_presentation_rubric` in `tests/benchmark/rubric.py`) alone cannot substitute for documented human review per `ROADMAP.md` Phase 8 Exit Criterion 6 (`_The implementer prepares the rubric and sample outputs; this criterion stays Evidence pending until the owner reviews, and it does not block later phases._`).
   - *Prepared Package:* `docs/phase8/presentation-rubric.md` contains the 8-item human review checklist and sample rendered outputs for `BM-001` (Flagship Retail Lifecycle) and `BM-037` (Programmable Undeclared-Write Rollback).
2. **Gemini Free Tier (`UNSQL_TEST_GEMINI_API_KEY`):**
   - Remains `UNTESTED` (`free_tier_unavailable_for_project_403`) in `docs/evidence/model-matrix/model-matrix.md` per `D-167`.

---

## 4. Agent-Decided Entries in Phase 8

- None required (`docs/DECISIONS.md` entries `D-45`, `D-56`, `D-96`, `D-148`, `D-166`, and `D-167` covered all Phase 8 design decisions).

---

## 5. OWNER ACTIONS

To verify Phase 8 and close the single `Evidence pending` human-review criterion:

1. **Review the Presentation Rubric & Sample Outputs (Exit Criterion 6):**
   - Inspect `docs/phase8/presentation-rubric.md` and check all 8 items in Section 3 (Human Review Sign-Off Checklist).
2. **Re-run the Phase 8 Deterministic & Real-PostgreSQL Benchmark Suite:**
   ```powershell
   uv run python scripts/dbs.py up core
   uv run pytest tests/unit/test_benchmark_scenario_contract.py tests/unit/test_benchmark_oracles.py tests/unit/test_benchmark_harness.py tests/unit/test_benchmark_rubric.py tests/unit/test_benchmark_artifacts.py tests/benchmark/test_benchmark_robustness.py tests/benchmark/test_benchmark_safety_stress.py -v
   ```
3. **Inspect the Free-Model Matrix & Live Call Ledger:**
   - View `docs/evidence/model-matrix/model-matrix.md`, `docs/evidence/model-matrix/model-matrix.json`, and `.unsql-local/live-calls.json`.
   - Notification attempts are logged in `.unsql-local/notify.log` (D-149).
