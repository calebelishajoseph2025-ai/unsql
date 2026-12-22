# Phase 8 Plan — Versioned Messy-Request Benchmark and Conformance Gate

**Goal:** Validate realistic high-complexity behavior after safety, multi-step planning, PostgreSQL, and programmable SQL foundations exist.  
**Decisions:** D-45, D-56, D-96, D-148, D-166, D-167.  
**Invariants:** INV-01 through INV-17.

---

## Dependency-Ordered Work Packets

### Packet 8.1 — Scenario Contract, Noise Operators, and 40+ Case Corpus
- **Objective:** Define the flagship scenario with two noisy, semantically equivalent prompt variants and an explicit commitment manifest, plus >= 40 benchmark cases across >= 10 scenario families (including the 3 required programmable families of D-148: audit-trail trigger, cursor-loop procedure within declared write set, and window-plus-recursive-CTE analytics) using deterministic seeded noise operators.
- **Deliverables:**
  - `src/unsql/testing/benchmark.py` (or `tests/benchmark/contracts.py`): Pydantic contracts for `BenchmarkCase`, `CommitmentManifest`, `PromptVariant`, `NoiseOperator`, and `ScenarioFamily`.
  - Deterministic seeded noise generator (typos, casing, filler words, reordering, abbreviations, unit mixing, ambiguous phrasing per D-96).
  - Versioned JSON corpus under `tests/benchmark/cases/` (>= 40 cases across >= 10 families).
  - Unit tests in `tests/unit/test_benchmark_scenario_contract.py`.
- **Evidence:** `docs/evidence/phase-08/8.1-scenario-contract.md` and `docs/evidence/phase-08/artifacts/8.1-scenario-contract.txt`.

### Packet 8.2 — Seed & Deterministic Oracle Design
- **Objective:** Implement deterministic database seeders and verification oracles checking relationships, foreign keys, intentional unmatched rows, ties, nulls, empty-result tables, bounded/broad mutations, deletes, stale aggregate invalidation/recomputation, programmable write-set enforcement, and final state.
- **Deliverables:**
  - `tests/benchmark/oracles.py`: Deterministic database seeders and state/effect/rollback/audit oracles for SQLite and PostgreSQL.
  - Unit & integration tests in `tests/unit/test_benchmark_oracles.py`.
- **Evidence:** `docs/evidence/phase-08/8.2-seed-oracles.md` and `docs/evidence/phase-08/artifacts/8.2-seed-oracles.txt`.

### Packet 8.3 — Benchmark Evaluation Harness
- **Objective:** Build the evaluation harness verifying plan commitment coverage, DAG dependency correctness, executed SQL evidence, policy decisions, approval events, audit chain completeness, postconditions, and final schema/data checks.
- **Deliverables:**
  - `tests/benchmark/harness.py`: `BenchmarkEvaluationHarness` running cases against fresh SQLite and PostgreSQL instances, replaying golden transcripts via `ScriptedProvider` in the deterministic lane and supporting live providers in the live lane.
  - Tests in `tests/unit/test_benchmark_harness.py`.
- **Evidence:** `docs/evidence/phase-08/8.3-evaluation-harness.md` and `docs/evidence/phase-08/artifacts/8.3-evaluation-harness.txt`.

### Packet 8.4 — Presentation Rubric and Exhaustive Final Enumeration
- **Objective:** Implement the structured presentation formatter, automated structural rubric checks (grouped sections, explicit assumptions, row counts, ties/nulls/empty explanations, partial failures, exhaustive final table enumeration including empty tables), and human-review rubric template per D-45 and D-56.
- **Deliverables:**
  - `tests/benchmark/rubric.py` and `docs/phase8/presentation-rubric.md`.
  - Sample outputs for owner human review.
  - Tests in `tests/unit/test_benchmark_rubric.py`.
- **Evidence:** `docs/evidence/phase-08/8.4-presentation-rubric.md` and `docs/evidence/phase-08/artifacts/8.4-presentation-rubric.txt`.

### Packet 8.5 — Robustness Runs (SQLite, PostgreSQL, Prompt Variants)
- **Objective:** Execute deterministic robustness runs across fresh SQLite and PostgreSQL databases per case, proving both noisy prompt variants preserve identical semantic commitments without model-specific shims.
- **Deliverables:**
  - `tests/benchmark/test_benchmark_robustness.py`.
- **Evidence:** `docs/evidence/phase-08/8.5-robustness-runs.md` and `docs/evidence/phase-08/artifacts/8.5-robustness-runs.txt`.

### Packet 8.6 — Safety Stress (Approval Grouping, Cancellation, Repair, Prompt Injection)
- **Objective:** Stress-test benchmark runs under confirmation batching, mid-plan cancellation at safe boundaries, bounded repair of broken SQL, undeclared procedural write rollback, and attempted prompt injection embedded in seeded database text (`<untrusted_data>` containment).
- **Deliverables:**
  - `tests/benchmark/test_benchmark_safety_stress.py`.
- **Evidence:** `docs/evidence/phase-08/8.6-safety-stress.md` and `docs/evidence/phase-08/artifacts/8.6-safety-stress.txt`.

### Packet 8.7 — Reproducible Benchmark Artifacts
- **Objective:** Emit immutable run bundles containing run config, provider/model identifier, prompt version, before/after schema snapshots, event/audit trace, check report, and final database dump.
- **Deliverables:**
  - Artifact bundler in `tests/benchmark/artifacts.py` and tests in `tests/unit/test_benchmark_artifacts.py`.
- **Evidence:** `docs/evidence/phase-08/8.7-reproducible-artifacts.md` and `docs/evidence/phase-08/artifacts/8.7-reproducible-artifacts.txt`.

### Packet 8.8 — Free-Model Survey Update and Live Benchmark Runs (D-166)
- **Objective:** Update `scripts/model_survey.py` for any new/untested models within rate caps, run hosted-model benchmark evaluations on `works` models (using NVIDIA Tier 1 first per preflight rankings, conserving OpenRouter daily cap), record per-model benchmark outcomes in `docs/evidence/model-matrix/model-matrix.json` and `.md`, and verify `.unsql-local/live-calls.json` ledger compliance.
- **Deliverables:**
  - Updated `scripts/model_survey.py`, `docs/evidence/model-matrix/model-matrix.json`, `docs/evidence/model-matrix/model-matrix.md`.
  - Live benchmark runner and test in `tests/benchmark/test_live_benchmark.py`.
- **Evidence:** `docs/evidence/phase-08/8.8-free-model-benchmark.md` and `docs/evidence/phase-08/artifacts/8.8-free-model-benchmark.txt`.
