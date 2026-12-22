# UNSQL — AI Model Capability & Verification Matrix

**Survey Date:** 2026-11-07  
**Policy:** Strictly free models only (D-166, D-167).  

| Provider | Model | Freeness | Status | Latency | Structured | Benchmark Outcome | Notes / Failure Reason |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| openrouter | `dots-studio/dots-3-note-preview:free` | live_verified_zero_cost | **WORKS** | 1686 ms | Yes | `works (passes UNSQL benchmark 3/3)` | — |
| openrouter | `recursive/flint-v1.0:free` | live_verified_zero_cost | **WORKS** | 1651 ms | Yes | `works (passes UNSQL benchmark 3/3)` | — |
| openrouter | `nvidia/nemotron-3-ultra-550b-a55b:free` | live_verified_zero_cost | **WORKS** | 1144 ms | Yes | `not_run` | — |
| openrouter | `cohere/north-mini-code:free` | live_verified_zero_cost | **WORKS** | 840 ms | Yes | `not_run` | — |
| openrouter | `nvidia/nemotron-3.5-lightning:free` | preflight_recorded_works | **WORKS** | 1127 ms | No | `not_selected_tier_backup_or_avoid` | tier_2_backup |
| openrouter | `nvidia/nemotron-3.5-super-vl:free` | preflight_recorded_works | **WORKS** | 6672 ms | Yes | `not_selected_tier_backup_or_avoid` | tier_2_backup |
| openrouter | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | preflight_recorded_works | **WORKS** | 880 ms | No | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| openrouter | `xingchen-agi/xing4.0-29b-a4b:free` | preflight_recorded_works | **WORKS** | 16246 ms | Yes | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| openrouter | `liquid/lfm-2.5-2.6b:free` | preflight_recorded_works | **WORKS** | 523 ms | Yes | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| openrouter | `google/gemma-4-26b-a4b-it:free` | live_verified_zero_cost | **WORKS** | 964 ms | Yes | `not_run` | — |
| openrouter | `google/gemma-4-31b-it:free` | live_probe_rate_limit | **FAILS** | — | No | `not_run` | rate_limit_429: Provider rate limit exceeded (429): {"error":{"message":"Provider returned error","code":429,"metadata":{"raw":"google/gemma-4-31b-it:free is temporarily rate-limited upstream. Please retry shortly, or add your own provider key to use your own limits: https://openrouter.ai/workspaces/default/byok","provider_name":"Google AI Studio","is_byok":false,"provider_error_code":"429","limit_source":"upstream_provider_shared_pool","remedy_hint":"Retry shortly, add your own provider key to use your own limits (https://openrouter.ai/workspaces/default/byok), or route to another provider with provider routing: https://openrouter.ai/docs/features/provider-routing."}},"user_id":"user_3GrbsCx6MYs0J9FTSySAvULaDy2"} |
| nvidia | `nvidia/nemotron-3-ultra-550b-a55b` | live_verified_zero_cost | **WORKS** | 762 ms | Yes | `works (passes UNSQL benchmark 3/3)` | — |
| nvidia | `stepfun-ai/step-5-preview` | live_verified_zero_cost | **WORKS** | 1412 ms | Yes | `works for chat, fails the UNSQL benchmark (0/1: Request to nvidia timed out: The read operation timed out)` | — |
| nvidia | `poolside/laguna-xs-2.1` | live_verified_zero_cost | **WORKS** | 339 ms | Yes | `works (passes UNSQL benchmark 3/3)` | — |
| nvidia | `nvidia/nemotron-3.5-lightning-30b-a3b` | live_verified_zero_cost | **WORKS** | 651 ms | No | `works (passes UNSQL benchmark 3/3)` | — |
| nvidia | `nvidia/nemotron-3.5-bolt-e4b` | live_verified_zero_cost | **WORKS** | 249 ms | Yes | `works (passes UNSQL benchmark 3/3)` | — |
| nvidia | `nvidia/nemotron-3.5-super-vl-120b-a12b` | live_verified_zero_cost | **WORKS** | 1017 ms | Yes | `not_run` | — |
| nvidia | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | preflight_recorded_works | **WORKS** | 726 ms | No | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| nvidia | `mistralai/mistral-large-4-1t-a52b` | preflight_recorded_works | **WORKS** | 22185 ms | No | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| nvidia | `google/gemma-4-31b-it` | preflight_recorded_works | **WORKS** | 55095 ms | No | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| nvidia | `meta/muse-glimmer-30b` | preflight_recorded_works | **WORKS** | 88877 ms | No | `not_selected_tier_backup_or_avoid` | tier_3_avoid |
| nvidia | `google/diffusiongemma-26b-a4b-it` | preflight_memory_dead_or_timeout | **FAILS** | 13040 ms | No | `skipped_fails_preflight` | empty_reply_http_200 |
| nvidia | `openai/gpt-oss-20b` | preflight_memory_dead_or_timeout | **FAILS** | 90028 ms | No | `skipped_fails_preflight` | timeout_90s |
| nvidia | `z-ai/glm-5.3-flash` | preflight_memory_dead_or_timeout | **FAILS** | 90012 ms | No | `skipped_fails_preflight` | timeout_90s |
| nvidia | `deepseek-ai/deepseek-v4.1-flash` | preflight_memory_dead_or_timeout | **FAILS** | 90012 ms | No | `skipped_fails_preflight` | timeout_90s |
| nvidia | `meta/llama-3.2-90b-vision-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 90006 ms | No | `skipped_fails_preflight` | timeout_90s |
| nvidia | `minimaxai/minimax-m3.1-flash` | preflight_memory_dead_or_timeout | **FAILS** | 90004 ms | No | `skipped_fails_preflight` | timeout_90s |
| nvidia | `01-ai/yi-large` | preflight_memory_dead_or_timeout | **FAILS** | 307 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `ai21labs/jamba-1.5-large-instruct` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `aisingapore/sea-lion-7b-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 83 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `bigcode/starcoder2-15b` | preflight_memory_dead_or_timeout | **FAILS** | 66 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `databricks/dbrx-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 86 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `deepseek-ai/deepseek-coder-6.7b-instruct` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/codegemma-1.1-7b` | preflight_memory_dead_or_timeout | **FAILS** | 152 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/codegemma-7b` | preflight_memory_dead_or_timeout | **FAILS** | 99 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/gemma-2b` | preflight_memory_dead_or_timeout | **FAILS** | 94 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/gemma-3-12b-it` | preflight_memory_dead_or_timeout | **FAILS** | 130 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/gemma-3-4b-it` | preflight_memory_dead_or_timeout | **FAILS** | 92 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `google/recurrentgemma-2b` | preflight_memory_dead_or_timeout | **FAILS** | 95 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `ibm/granite-3.0-3b-a800m-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 84 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `ibm/granite-3.0-8b-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 95 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `ibm/granite-34b-code-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 97 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `ibm/granite-8b-code-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 151 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `meta/codellama-70b` | preflight_memory_dead_or_timeout | **FAILS** | 101 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `meta/llama2-70b` | preflight_memory_dead_or_timeout | **FAILS** | 105 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `meta/llama-3.1-8b-instruct` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_410_dead |
| nvidia | `meta/llama-3.3-70b-instruct` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_410_dead |
| nvidia | `microsoft/phi-3.5-moe-instruct` | preflight_memory_dead_or_timeout | **FAILS** | 95 ms | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `mistralai/codestral-22b-instruct-v0.1` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `mistralai/mistral-7b-instruct-v0.3` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `mistralai/mistral-large` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| nvidia | `mistralai/mistral-large-2-instruct` | preflight_memory_dead_or_timeout | **FAILS** | — | No | `skipped_fails_preflight` | http_404_dead |
| gemini | `gemini-2.0-flash` | google_ai_studio_free_tier | **UNTESTED** | — | No | `evidence_pending_403_no_free_tier` | free_tier_unavailable_for_project_403 |

## Phase 8 Free-Model Benchmark Results (Packet 8.8)

| Provider | Model | Cases Passed | Plan & SQL Valid | Oracle Verdict | Avg Latency | Matrix Classification |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| nvidia | `nvidia/nemotron-3-ultra-550b-a55b` | 3/3 | 3/3 | 3/3 | 4351 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `poolside/laguna-xs-2.1` | 3/3 | 3/3 | 3/3 | 586 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `nvidia/nemotron-3.5-lightning-30b-a3b` | 3/3 | 3/3 | 3/3 | 6178 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `nvidia/nemotron-3.5-bolt-e4b` | 3/3 | 3/3 | 3/3 | 701 ms | **works (passes UNSQL benchmark 3/3)** |
| nvidia | `stepfun-ai/step-5-preview` | 0/1 | 0/1 | 0/1 | 0 ms | **works for chat, fails the UNSQL benchmark (0/1: Request to nvidia timed out: The read operation timed out)** |
| openrouter | `dots-studio/dots-3-note-preview:free` | 3/3 | 3/3 | 3/3 | 7345 ms | **works (passes UNSQL benchmark 3/3)** |
| openrouter | `recursive/flint-v1.0:free` | 3/3 | 3/3 | 3/3 | 1559 ms | **works (passes UNSQL benchmark 3/3)** |
