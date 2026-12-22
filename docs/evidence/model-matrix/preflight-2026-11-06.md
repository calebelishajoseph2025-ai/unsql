# Model Preflight & UNSQL Fitness Ranking — 2026-11-06

Free endpoints only (D-166, D-167). Probed on **2026-11-06** with one minimal chat request (`Reply with exactly: pong`, `max_tokens=64`).
Machine-readable companion: `docs/evidence/model-matrix/preflight-2026-11-06.json`.

> **Contract note:** This file is an owner-requested preflight memory to prevent wasting daily caps and probing dead endpoints. Packet 4.10 (`scripts/model_survey.py`) still runs its own two-step verification (ping + UNSQL structured-output envelope) and writes the authoritative `model-matrix.md` / `model-matrix.json`, but it MUST read this file first so it probes in ranked order, skips known-dead 404/410 endpoints, and avoids timing out on hung models.

---

## How UNSQL Fitness Is Scored

UNSQL is **not** a generic chatbot. Every database-affecting turn requires the model to:
1. **Emit a strict machine-readable JSON envelope** (`response_format` / `structured_outputs` / tool call) — any prose wrapper or broken JSON fails closed and triggers bounded repair.
2. **Write dialect-exact SQL & procedural bodies** (SQLite, PostgreSQL + PL/pgSQL, Oracle + PL/SQL, MySQL/MariaDB, T-SQL, Db2, ClickHouse, DuckDB) with exact schema/column grounding (hallucinated identifiers are rejected by the Phase 3 validator).
3. **Produce dependency-aware multi-step plans** with explicit preconditions and observable postconditions.
4. **Respond fast enough** for multi-turn benchmark suites and bounded repair loops without burning rate-limit windows or hitting client timeouts.

Each model is scored across **Capability & SQL/Code Reasoning**, **Structured-Output Support**, and **Observed Probe Latency**.

---

## Table 1 — OpenRouter (`:free` models, zero prompt/completion price)

*Account limit: 20 req/min, 50 req/day (`UNSQL_OPENROUTER_DAILY_LIMIT=45`). 11 calls used during preflight on 2026-11-06.*

| Rank | Model ID | Tier | Probe Status | Probe Time | Active / Total Params | Context | Structured Output / Tools | Why It Fits (or Doesn't Fit) UNSQL |
|---:|---|---|---|---:|---|---:|---|---|
| **1** | `dots-studio/dots-3-note-preview:free` | **Tier 1 — Primary** | `works` | **1,508 ms** | 16B / 280B MoE | 512K | `structured_outputs`, `response_format`, `tools` | **Best overall on OpenRouter.** Large 280B-total / 16B-active agentic MoE with native `structured_outputs` + `response_format` and fast 1.5s latency. Ideal for multi-step SQL planning and strict JSON envelopes. |
| **2** | `recursive/flint-v1.0:free` | **Tier 1 — Primary** | `works` | **1,607 ms** | 2.5B / 40B MoE | 262K | `response_format`, `tools` | **Purpose-built coding agent model** (Recursive Eureka Machine). Supports `response_format` and `tools` at 1.6s latency. Strong second choice for SQL generation and repair loops. |
| **3** | `nvidia/nemotron-3-ultra-550b-a55b:free` | **Tier 1 — Heavy Planner** | `works` | **3,122 ms** | 55B / 550B Hybrid MoE | 1,000K | `tools`, `reasoning_effort` (no `response_format` flag) | **Strongest raw reasoning model** on OpenRouter (550B frontier orchestrator) at a brisk 3.1s. Best for complex PL/pgSQL, PL/SQL, recursive CTEs, and multi-step plans; enforce JSON via tool-calling or strict prompt schema. |
| **4** | `cohere/north-mini-code:free` | **Tier 1 — Fast Smoke** | `works` | **561 ms** | 3B / 30B MoE | 256K | `tools`, `tool_choice` (no `response_format` flag) | **Fastest coding-specialized model (561 ms).** Built by Cohere for agentic coding and terminal tool use. Best for Phase 4 live-adapter smoke tests where conserving latency matters. |
| **5** | `nvidia/nemotron-3.5-lightning:free` | **Tier 2 — Backup** | `works` | **1,127 ms** | 3B / 30B MoE | 1,000K | `tools`, `tool_choice` | Fast (1.1s) high-throughput agent execution model, but smaller active capacity (3B) than `dots-3-note` or `nemotron-3-ultra`. Good backup for single-step queries. |
| **6** | `nvidia/nemotron-3.5-super-vl:free` | **Tier 2 — Backup** | `works` | **6,672 ms** | 12B / 120B MoE | 1,000K | `structured_outputs`, `response_format`, `tools` | Full `structured_outputs` support and solid 12B/120B capacity, but slower (6.7s) and vision-oriented. Use only if Ranks 1–4 are rate-limited. |
| **7** | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | **Tier 3 — Avoid for SQL** | `works` | **880 ms** | 3B / 30B MoE | 256K | `tools`, `tool_choice` | Fast (880 ms), but built as an audio/video/image perception sub-agent rather than a code/SQL generator. |
| **8** | `xingchen-agi/xing4.0-29b-a4b:free` | **Tier 3 — Too Slow** | `works` | **16,246 ms** | 4B / 29B MoE | 262K | `structured_outputs`, `response_format`, `tools` | Has `structured_outputs`, but **16.2s** for a 1-token ping is 10x slower than `dots-3-note` or `flint-v1.0` with only 4B active parameters. Do not pick unless top models fail. |
| **9** | `liquid/lfm-2.5-2.6b:free` | **Tier 3 — Do Not Use for SQL** | `works` | **523 ms** | 2.6B dense | 65K | `structured_outputs`, `response_format`, `tools` | Fastest ping (523 ms), **but Liquid AI's own model card explicitly warns against using LFM 2.5 2.6B for agentic coding**. High risk of SQL dialect hallucinations. Use only for trivial connectivity pings if needed. |
| **—** | `google/gemma-4-26b-a4b-it:free` | **Untested (429)** | `untested` | **450 ms** | 3.8B / 25.2B MoE | 262K | `response_format`, `tools` | Returned HTTP 429 (upstream provider rate-limited on OpenRouter). Re-probe once in Packet 4.10; if 429 persists, leave `untested`. |
| **—** | `google/gemma-4-31b-it:free` | **Untested (429)** | `untested` | **396 ms** | 30.7B dense | 262K | `response_format`, `tools` | Returned HTTP 429 (upstream provider rate-limited on OpenRouter). Re-probe once in Packet 4.10; if 429 persists, leave `untested`. |

---

## Table 2 — NVIDIA (`build.nvidia.com` Free Endpoint catalog only)

*Rate limit: `UNSQL_NVIDIA_RPM=30` req/min. Higher throughput than OpenRouter — **prefer NVIDIA for multi-case benchmark runs (Phase 8)** to preserve the 50/day OpenRouter cap.*

| Rank | Model ID | Tier | Probe Status | Probe Time | Active / Total Params | Context | Architecture & Focus | Why It Fits (or Doesn't Fit) UNSQL |
|---:|---|---|---|---:|---|---:|---|---|
| **1** | `nvidia/nemotron-3-ultra-550b-a55b` | **Tier 1 — Primary** | `works` | **1,061 ms** | 55B / 550B Hybrid MoE | 1,000K | Frontier reasoning & agent orchestration | **#1 choice across the entire repo.** Frontier 550B/55B model responding in **1.06 seconds** (3x faster on NVIDIA directly than via OpenRouter). Best for multi-step planning, complex SQL, PL/pgSQL, PL/SQL, and Phase 8 benchmarks. |
| **2** | `stepfun-ai/step-5-preview` | **Tier 1 — Primary** | `works` | **1,873 ms** | 27B / 600B MoE | 1,000K | Flagship software engineering & reasoning MoE | **#2 choice on NVIDIA.** Massive 600B-total / 27B-active flagship model specialized in software engineering and structured knowledge work, responding in **1.87 seconds**. |
| **3** | `poolside/laguna-xs-2.1` | **Tier 1 — Fast Code/SQL** | `works` | **312 ms** | 3B / 33B MoE | — | Purpose-built agentic coding & terminal tasks | **Fastest working model in the entire preflight (312 ms)** and specifically trained by Poolside for agentic coding. Ideal for Phase 4 adapter tests, rapid SQL generation, and repair loops. |
| **4** | `nvidia/nemotron-3.5-lightning-30b-a3b` | **Tier 1 — Fast Agent** | `works` | **942 ms** | 3B / 30B MoE | 1,000K | High-throughput agent execution & tool use | Sub-second (**942 ms**) agentic MoE built for high-frequency tool calling and structured execution. Great fast companion to `nemotron-3-ultra`. |
| **5** | `nvidia/nemotron-3.5-bolt-e4b` | **Tier 2 — Lightweight Smoke** | `works` | **400 ms** | 4B / ~8B | — | Compact reasoning, tool calling, chat | Extremely fast (**400 ms**) and explicitly tuned for tool calling, but only 4B effective parameters. Good for smoke tests; too small for complex procedural SQL. |
| **6** | `nvidia/nemotron-3.5-super-vl-120b-a12b` | **Tier 2 — Backup** | `works` | **9,550 ms** | 12B / 120B MoE | 1,000K | Multimodal agentic reasoning & coding | Strong 120B/12B model, but **9.55s** latency is 9x slower than `nemotron-3-ultra` (which is 550B and takes 1.06s). Keep as backup only. |
| **7** | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | **Tier 3 — Avoid for SQL** | `works` | **726 ms** | 3B / 30B MoE | 256K | Multimodal perception sub-agent | Fast (726 ms), but omni-modal perception focus makes it inferior to `laguna-xs-2.1` and `nemotron-3.5-lightning` for SQL. |
| **8** | `mistralai/mistral-large-4-1t-a52b` | **Tier 3 — Slow** | `works` | **22,185 ms** | 52B / 1.05T MoE | 1,000K | Frontier 1T reasoning & coding | Very high capability (1T total / 52B active), but **22.2s** per ping will bottleneck multi-turn benchmark runs. Use only if `nemotron-3-ultra` and `step-5-preview` are unavailable. |
| **9** | `google/gemma-4-31b-it` | **Tier 3 — Too Slow** | `works` | **55,095 ms** | 30.7B dense | 256K | Dense reasoning & coding | Works, but **55.1s** latency for a 1-token ping makes it impractical for test suites. Skip in normal runs. |
| **10** | `meta/muse-glimmer-30b` | **Tier 3 — Too Slow** | `works` | **88,877 ms** | 30B | — | Multimodal reasoning & tool use | Barely completed before the 90s timeout (**88.9s**). Do not use in automated suites. |
| **—** | `google/diffusiongemma-26b-a4b-it` | **Fails (Empty Reply)** | `fails` | **13,040 ms** | 4B / 26B | — | Diffusion text model | Returned HTTP 200 with an empty message content after 13.0s. Incompatible with standard chat/SQL completion expectations. **Do not call.** |
| **—** | `openai/gpt-oss-20b` | **Fails (Timeout)** | `fails` | **90,028 ms** | 20B MoE | — | Text reasoning | Timed out at 90s (cold/overloaded free queue). **Do not call.** |
| **—** | `z-ai/glm-5.3-flash` | **Fails (Timeout)** | `fails` | **90,012 ms** | 18B / 320B MoE | — | Multimodal reasoning | Timed out at 90s. **Do not call.** |
| **—** | `deepseek-ai/deepseek-v4.1-flash` | **Fails (Timeout)** | `fails` | **90,012 ms** | 8B / 552B MoE | — | Vision-language MoE | Timed out at 30s and again at 90s. **Do not call.** |
| **—** | `meta/llama-3.2-90b-vision-instruct` | **Fails (Timeout)** | `fails` | **90,006 ms** | 90B | — | Vision-language | Timed out at 90s. **Do not call.** |
| **—** | `minimaxai/minimax-m3.1-flash` | **Fails (Timeout)** | `fails` | **90,004 ms** | MoE | — | Multimodal coding | Timed out at 30s and again at 90s. **Do not call.** |

---

## Dead / Non-Free / Non-Chat Endpoints — Never Probe Again

1. **NVIDIA dead legacy models (HTTP 404 or 410 Verified on 2026-11-06):**
   - `01-ai/yi-large` (404, 307 ms)
   - `ai21labs/jamba-1.5-large-instruct` (404)
   - `aisingapore/sea-lion-7b-instruct` (404, 83 ms)
   - `bigcode/starcoder2-15b` (404, 66 ms)
   - `databricks/dbrx-instruct` (404, 86 ms)
   - `deepseek-ai/deepseek-coder-6.7b-instruct` (404)
   - `google/codegemma-1.1-7b` (404, 152 ms), `google/codegemma-7b` (404, 99 ms)
   - `google/gemma-2b` (404, 94 ms), `google/gemma-3-12b-it` (404, 130 ms), `google/gemma-3-4b-it` (404, 92 ms), `google/recurrentgemma-2b` (404, 95 ms)
   - `ibm/granite-3.0-3b-a800m-instruct` (404, 84 ms), `ibm/granite-3.0-8b-instruct` (404, 95 ms), `ibm/granite-34b-code-instruct` (404, 97 ms), `ibm/granite-8b-code-instruct` (404, 151 ms)
   - `meta/codellama-70b` (404, 101 ms), `meta/llama2-70b` (404, 105 ms), `meta/llama-3.1-8b-instruct` (410), `meta/llama-3.3-70b-instruct` (410)
   - `microsoft/phi-3.5-moe-instruct` (404, 95 ms)
   - `mistralai/codestral-22b-instruct-v0.1` (404), `mistralai/mistral-7b-instruct-v0.3` (404), `mistralai/mistral-large` (404), `mistralai/mistral-large-2-instruct` (404)
2. **NVIDIA non-chat models (skip by modality):**
   - Embeddings/rerankers (`nemotron-3.5-embed-1b`, `nemotron-3.5-embed-8b`, `nemotron-3-embed-1b`, `nemotron-3.5-rerank-8b`), content safety (`nemotron-3.5-content-safety`, `llama-3.1-nemotron-safety-guard-8b-v3`, `llama-guard-4-12b`), OCR/parse (`nemotron-3.5-parse`), audio/TTS (`nemotron-voicechat`, `magpie-tts-zeroshot`, `Studio Voice`, `Background Noise Removal`), vision/video/robotics/bio (`cosmos*`, `sparsedrive`, `bevformer`, `streampetr`, `rfd4-proteina`, `Kumo*`, `3D Body Pose`, `Active Speaker Detection`, `synthetic-video-detector`, `ising-calibration*`, `paligemma`, `riva-translate*`).
3. **Google Gemini (`UNSQL_TEST_GEMINI_API_KEY`):**
   - Verified **HTTP 403** (`The Gemini API free tier is not available for this project. To use the Gemini API, please set up billing`). Never enable billing (D-167). Record Gemini live gates as **Evidence pending** without burning retry loops.

---

## Agent Selection Policy for Phases 4 and 8

1. **In Packet 4.10 (`scripts/model_survey.py`):**
   - Probe **OpenRouter** `:free` models in Rank order (`dots-3-note-preview:free`, `recursive/flint-v1.0:free`, `nemotron-3-ultra-550b-a55b:free`, `cohere/north-mini-code:free`, `nemotron-3.5-lightning:free`, `nemotron-3.5-super-vl:free`, `nemotron-3-nano-omni-30b-a3b-reasoning:free`, `xing4.0-29b-a4b:free`, `liquid/lfm-2.5-2.6b:free`, then the two `gemma-4` models).
   - Probe **NVIDIA** using only the 10 working Free Endpoint chat models above (in Rank 1–10 order), and carry forward the verified `fails` rows (404/410 and 90s timeouts) with their exact probe times and dates so zero calls are wasted on dead or hung endpoints.
2. **In Phase 4 live adapter tests:**
   - **NVIDIA default test model:** `poolside/laguna-xs-2.1` (312 ms) or `nvidia/nemotron-3-ultra-550b-a55b` (1,061 ms).
   - **OpenRouter default test model:** `dots-studio/dots-3-note-preview:free` (1,508 ms) or `recursive/flint-v1.0:free` (1,607 ms).
3. **In Phase 8 benchmark runs (Packet 8.8):**
   - Run **NVIDIA Tier 1 models first** (`nvidia/nemotron-3-ultra-550b-a55b`, `stepfun-ai/step-5-preview`, `poolside/laguna-xs-2.1`, `nvidia/nemotron-3.5-lightning-30b-a3b`) because NVIDIA allows 30 RPM and has no 50/day cliff.
   - Run **OpenRouter Tier 1 models second** (`dots-studio/dots-3-note-preview:free`, `recursive/flint-v1.0:free`, `nvidia/nemotron-3-ultra-550b-a55b:free`, `cohere/north-mini-code:free`), strictly inside `UNSQL_OPENROUTER_DAILY_LIMIT`.
   - Never select Tier 3 models (`liquid/lfm-2.5-2.6b:free`, `xing4.0-29b-a4b:free`, `gemma-4-31b-it`, `muse-glimmer-30b`) for benchmark execution unless explicitly testing failure behavior.
