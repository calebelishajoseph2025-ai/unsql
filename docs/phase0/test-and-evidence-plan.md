# UNSQL Test and Evidence Plan

This document establishes the test strategy, execution lanes, evidence collection standards, defect severity definitions, and skip policies for UNSQL across all phases, fulfilling Packet 0.6 and `PROMPT.md` §16.

---

## 1. Test Layers & Architecture

1. **Unit Tests (`tests/unit/`):**
   - Pure domain logic, contract serialization, ID generation, Crockford base32, canonical JSON hashing, state machine transitions, redaction algorithms, and policy rule specificity.
   - Fast, deterministic, zero network, zero filesystem persistence (use in-memory doubles or `tmp_path`).
   - Run on every commit and multi-Python matrix.

2. **Contract Tests (`tests/contract/`):**
   - Architectural invariants, package import boundaries (`test_import_boundaries.py` per D-71), schema parity tests (`test_contract_schema_parity.py` per D-157/D-160), and engine adapter protocol conformance.
   - Proves interface isolation (TUI, MCP, providers cannot import concrete adapters).

3. **Integration Tests (`tests/integration/`):**
   - Real SQLite (Phase 2), disposable containerized PostgreSQL (Phase 7), MySQL/MariaDB (Phase 13), SQL Server (Phase 20), Db2 (Phase 21), ClickHouse (Phase 22), Managed PostgreSQL (Phase 23), and DuckDB (Phase 24).
   - Validates live schema introspection, transactional DDL, savepoints, connection limits, and engine error normalization.
   - Runs against real database instances only; marked `@pytest.mark.real_engine`.

4. **Adversarial & Bypass Tests (`tests/adversarial/`):**
   - Hostile SQL injection, multi-statement splitting bypasses, prompt injection in stored data/comments, execution ticket forgery and replay, schema drift races, cancellation edge cases, and future-caller bypasses (D-141).
   - Verifies all 17 security invariants under hostile conditions.

5. **Benchmark Conformance Suite (`tests/benchmark/`):**
   - 40+ (Phase 8) scaling to 100+ (Phase 14) messy-request scenarios across 14+ families (D-45, D-96, D-148).
   - Golden transcript deterministic lane (using `ScriptedProvider`) and optional live-provider lane.

6. **Live AI Provider Lane:**
   - Isolated opt-in suite marked `@pytest.mark.live_provider`.
   - Never runs in default offline CI. Activated only when provider API keys and model variables are set in environment.
   - Subject to strict daily and RPM caps (`UNSQL_OPENROUTER_DAILY_LIMIT=45`, `UNSQL_NVIDIA_RPM=30`, `UNSQL_LIVE_MAX_CALLS=100`).

---

## 2. Multi-Python & Cross-Platform Execution Matrix (D-01, D-55)

- **Primary Development OS:** Windows 11 (PowerShell / `pwsh`).
- **Supported Python Matrix:**
  - Python 3.11 (Active floor)
  - Python 3.12 (Standard)
  - Python 3.13 (Current release)
  - Python 3.14 (Latest tested stable development version)
- **Phase-End Matrix Gate:** At the end of every phase, the full deterministic suite is executed across all available supported Python versions via `uv run --python <ver> pytest`.
- **Operating System Neutrality:** All path operations use `pathlib.Path`. No hard-coded slashes, backslashes, or OS-specific shell commands.

---

## 3. Evidence Retention Standard (D-56, `PROMPT.md` §16.2)

Every phase stores its evidence under `docs/evidence/phase-NN/` with raw tool outputs in `artifacts/`:
- **File Structure:**
  - `docs/evidence/phase-NN/PHASE-REPORT.md` (consolidated phase report)
  - `docs/evidence/phase-NN/artifacts/<packet_id>-<description>.txt` (raw command outputs)
- **Mandatory Content in Every Evidence File:**
  1. Commit hash or working tree state.
  2. Operating system, Python version, and dependency versions.
  3. Exact command string executed.
  4. Test counts: passed, failed, skipped, quarantined.
  5. Distinction between fake, local, containerized, and live services.
  6. Paths to retained logs, schema snapshots, or reports.
  7. Open limitations and Evidence-pending items.

---

## 4. Defect Classification & Action Policy (`PROMPT.md` §16.3)

| Severity Level | Definition | Impact / Gate Action |
|---|---|---|
| **Severity 1** | Safety gate bypass, credential leak in logs/prompts, false success report, unverified mutation, audit omission around side effect, database corruption | **Halts all execution work across all phases.** Must be fixed immediately before proceeding. Notify owner with level `error`. |
| **Severity 2** | Wrong query result, wrong target affected, unhandled state machine transition, cross-interface semantic divergence | **Blocks phase completion.** Phase cannot be marked Complete until resolved. |
| **Severity 3** | Recoverable functionality bug, UX inconsistency, minor formatting issue | Tracked in phase report with explicit documentation and owner review. |

---

## 5. Skip & Evidence-Pending Policy (D-56, `ROADMAP.md` §1.2)

1. **No Silent Skips:** No test may be skipped to turn a failing gate green.
2. **Evidence-Pending Items:**
   - Any test requiring an unavailable external service (e.g. unprovided real PostgreSQL instance, unprovided live AI key, human rubric review, OS other than dev OS, or paid service) is marked **Evidence pending**.
   - An Evidence-pending item **never blocks the next phase** in continuous run mode.
   - The phase status remains `Evidence pending` or `In progress` (it cannot be marked `Complete`).
   - The phase report provides an **OWNER ACTIONS** section detailing the exact commands the owner can run to close the gate.
3. **Quotas and Timeouts:**
   - Provider quota exhaustion (HTTP 429) or billing limits (HTTP 402) is recorded as `untested` or `Evidence pending`, never converted to a passed test.
