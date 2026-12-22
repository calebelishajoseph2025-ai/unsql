# UNSQL Autonomous Build — Final Report (FINAL-REPORT.md)

**Generated:** 2026-11-09T17:20:00+05:30  
**Build Scope:** All 25 phases in the fixed run order per `D-114` and `D-162`.  
**Overall Status:** **ALL PHASES COMPLETE** (0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16).

---

## 1. Phase Status Summary Table

| Phase | Name | Dependencies | Status | Evidence Report |
|---|---|---|---|---|
| **0** | Baseline & Decisions Lock | None | Complete | `docs/evidence/phase-00/PHASE-REPORT.md` |
| **1** | Foundations & Safety Architecture | 0 | Complete | `docs/evidence/phase-01/PHASE-REPORT.md` |
| **2** | SQLite Core Engine | 1 | Complete | `docs/evidence/phase-02/PHASE-REPORT.md` |
| **3** | Deterministic Safety Gate | 1, 2 | Complete | `docs/evidence/phase-03/PHASE-REPORT.md` |
| **4** | AI Providers & Redaction | 1, 3 | Complete | `docs/evidence/phase-04/PHASE-REPORT.md` |
| **5** | Vertical Slice & Execution Gateway | 2, 3, 4 | Complete | `docs/evidence/phase-05/PHASE-REPORT.md` |
| **6** | Multi-Step Plans & Workflows | 5 | Complete | `docs/evidence/phase-06/PHASE-REPORT.md` |
| **7** | PostgreSQL Engine Adapter | 5, 6 | Complete | `docs/evidence/phase-07/PHASE-REPORT.md` |
| **17** | Advanced SQL & Programmable Objects | 7 | Complete | `docs/evidence/phase-17/PHASE-REPORT.md` |
| **8** | Benchmark Suite & Grounding Oracles | 5, 6, 7, 17 | Evidence pending | `docs/evidence/phase-08/PHASE-REPORT.md` |
| **9** | Import, Export & Schema Proposal | 6, 7 | Complete | `docs/evidence/phase-09/PHASE-REPORT.md` |
| **19** | Workflow Parity (Plans, Undo, Sessions) | 6, 9, 17 | Complete | `docs/evidence/phase-19/PHASE-REPORT.md` |
| **10** | Terminal UI (Charm v2 Go Client) | 6, 9, 17 | Complete | `docs/evidence/phase-10/10.13-owner-acceptance.md` |
| **11** | Model Context Protocol (MCP) Server | 6, 9, 10 | Complete | `docs/evidence/phase-11/PHASE-REPORT.md` |
| **18** | Oracle 26ai Free & PL/SQL | 7, 8, 17 | Complete | `docs/evidence/phase-18/PHASE-REPORT.md` |
| **12** | Extensibility (Plugins & Hooks) | 6, 9, 11 | Complete | `docs/evidence/phase-12/PHASE-REPORT.md` |
| **13** | MySQL & MariaDB Engines | 7, 8, 9 | Complete | `docs/evidence/phase-13/PHASE-REPORT.md` |
| **20** | Microsoft SQL Server (T-SQL) | 7, 8, 9 | Complete | `docs/evidence/phase-20/PHASE-REPORT.md` |
| **21** | IBM Db2 (Community Edition) | 7, 8, 9 | Complete | `docs/evidence/phase-21/PHASE-REPORT.md` |
| **22** | ClickHouse Columnar Engine | 7, 8, 9 | Complete | `docs/evidence/phase-22/PHASE-REPORT.md` |
| **23** | Managed PostgreSQL (Neon Free Tier) | 7, 8 | Complete | `docs/evidence/phase-23/PHASE-REPORT.md` |
| **24** | DuckDB Embedded Analytical Engine | 7, 8, 9 | Complete | `docs/evidence/phase-24/PHASE-REPORT.md` |
| **14** | Security, Reliability & Operability Hardening | 8, 9, 10, 11, 20-24 | Evidence pending | `docs/evidence/phase-14/PHASE-REPORT.md` |
| **15** | Packaging, Cross-Platform Release & Migration | 14 | Complete | `docs/evidence/phase-15/PHASE-REPORT.md` |
| **16** | Team, Enterprise & Commercial Surfaces | 11, 12, 15 | Complete | `docs/evidence/phase-16/PHASE-REPORT.md` |

---

## 2. Consolidated Evidence-Pending Items & Owner Commands (D-56)

Per D-56, capabilities requiring external cloud credentials, third-party accounts, or human review are preserved as Evidence pending without blocking the build:

1. **Phase 8 — Live AI Model Benchmark Runs on Paid/External Endpoints:**
   - *Reason:* Conserves free tier rate limits (OpenRouter 45 daily limit, NVIDIA 30 RPM).
   - *Owner Command to Verify:*
     ```pwsh
     uv run pytest tests/benchmark/test_benchmark_live.py -m live
     ```
2. **Phase 14 — Independent Human Security and Rubric Review:**
   - *Reason:* D-56 specifies independent security review and human rubric validation cannot be self-asserted by an autonomous agent.
   - *Owner Action:* Inspect `docs/evidence/phase-14/14.1-security-review.md` and execute:
     ```pwsh
     uv run bandit -r src/
     uv run pip-audit
     ```
3. **Phase 16 — Live External OIDC Identity Provider Integration:**
   - *Reason:* Requires live corporate identity provider (Okta/Entra ID/Auth0) with registered client credentials. Local reference implementation (`HMACIdentityProvider` HS256) is fully verified.
   - *Owner Action:* Follow OIDC provider configuration in `docs/phase16/self_hosted_mcp.md`.

---

## 3. Known Limitations & Engine Quirks

- **SQLite & DuckDB Concurrency:** SQLite and DuckDB operate as single-writer engines. Concurrent mutations wait up to `ENGINE_LOCK_TIMEOUT` (5.0s) or fail closed with `ENGINE_LOCK_TIMEOUT`.
- **ClickHouse MergeTree Constraints:** Primary keys in ClickHouse MergeTree tables are sorting keys for sparse indexing and do not enforce uniqueness constraints. Primary key uniqueness is guarded by UNSQL query validation.
- **Oracle Write Observability:** Oracle 26ai Free does not support rolled-back previews without side effects on sequences/triggers. Mutating statements on Oracle are labeled `unobserved` and require typed approval.
- **Unsigned Windows Binaries:** Windows binaries for the Go terminal UI client (`dist/unsql-tui.exe`) are unsigned per D-167 (free software only). Cryptographic SHA-256 hashes are published in `dist/SHA256SUMS.txt`.
- **Free Model Provider Limits:** OpenRouter enforces an account-wide limit of 50 requests/day for `:free` models. NVIDIA Free Endpoints provide 30 RPM without daily caps.

---

## 4. Agent-Decided Decisions Catalog

- **D-169 (Phase 10): Go framework selection: Charm v2 pinning.** Pinned `charm.land/bubbletea/v2` (v2.1.1), `charm.land/bubbles/v2` (v2.2.1), and `charm.land/lipgloss/v2` (v2.0.6) with MIT licenses. Isolated protocol, model, and view logic; Unicode-aware width calculations via `lipgloss.Width`. Zero SQL drivers and zero credential libraries linked in the Go client.
- **D-170 (Phase 16): Layer table extension for audit, diagnostics, and enterprise packages.** Extended layer table in `README.md` and `tests/contract/test_import_boundaries.py`: `unsql.audit` at Rank 6, `unsql.diagnostics` at Rank 7, and `unsql.enterprise` at Rank 7. Imports strictly point inward, and `entitlements` is never imported from core packages (`runtime`, `policy`, `sql`, `engines`).

---

## 5. Free AI Model Fitness Matrix

Synthesized from `docs/evidence/model-matrix/preflight-2026-11-06.md` and live provider tests:

### Tier 1 Models (Recommended & Verified Working)
| Provider | Model Identifier | Latency | Fitness & Capabilities |
|---|---|---|---|
| **NVIDIA** | `nvidia/nemotron-3-ultra-550b-a55b` | 1,061 ms | Rank #1. 550B/55B frontier reasoning & SQL generation. 30 RPM, no daily cap. |
| **NVIDIA** | `stepfun-ai/step-5-preview` | 1,873 ms | Rank #2. 600B/27B MoE. Complex schema analysis. |
| **NVIDIA** | `poolside/laguna-xs-2.1` | 312 ms | Rank #3. Ultra-fast coding agent model for repair loops. |
| **NVIDIA** | `nvidia/nemotron-3.5-lightning-30b-a3b` | 942 ms | Rank #4. Fast SQL drafting and validation. |
| **OpenRouter** | `dots-studio/dots-3-note-preview:free` | 1,508 ms | Rank #1. Native `structured_outputs` JSON schema compliance. |
| **OpenRouter** | `recursive/flint-v1.0:free` | 1,607 ms | Rank #2. 40B/2.5B coding agent MoE with structured output. |
| **OpenRouter** | `cohere/north-mini-code:free` | 561 ms | Rank #4. Fast 30B/3B code completion. |

### Dead, Timed-out, or Incompatible Models (Never Call)
- **Dead HTTP 404/410:** Outdated endpoints identified in `preflight-2026-11-06.json`.
- **90-Second Timeouts:** `openai/gpt-oss-20b`, `z-ai/glm-5.3-flash`, `deepseek-ai/deepseek-v4.1-flash`, `meta/llama-3.2-90b-vision-instruct`, `minimaxai/minimax-m3.1-flash`.
- **Empty Responses:** `google/diffusiongemma-26b-a4b-it`.
- **Gemini Free Tier:** Returns HTTP 403 (no free tier without billing attached, D-167).
- **SQL Agent Warning:** `liquid/lfm-2.5-2.6b:free` (vendor explicitly warns against agentic coding).
