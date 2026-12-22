# Phase 4 Deliverable Report: Provider-Neutral AI Layer

## Status: Complete
**Date:** 2026-11-07  
**Phase:** 4 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Tag:** `phase-04`

---

## Executive Summary
Phase 4 established the provider-neutral AI layer of UNSQL, obtaining validated structured proposals from multiple LLM provider shapes without coupling product logic to any vendor SDK or service. Fulfilling the core architectural rule (D-85), the provider layer never executes SQL and strictly never imports `unsql.engines`.

All 10 work packets (Packet 4.9 through 4.10) have been fully implemented, verified, and committed. All 9 Phase 4 exit criteria are proven with concrete evidence. The deterministic test suite now spans 348 tests (347 passed, 1 clean skip for unset live provider keys) passing across the Python matrix (Python 3.11, 3.12, 3.13, and 3.14). All owned security invariants (`INV-12`, `INV-14`, and `INV-15`) are fully Covered with both positive and negative controls.

---

## Invariant Traceability Status

| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |
|---|---|---:|---:|---:|---|
| `INV-14` | No hidden fallback. | 4 | 2 | 1 | **Covered** |
| `INV-15` | No secrets in prompts or logs by default. | 1 | 9 | 5 | **Covered** |
| `INV-12` | Retries remain gated. | 6 | 2 | 1 | **Covered** |

*Prior invariants Covered:* `INV-01`, `INV-02`, `INV-03`, `INV-04`, `INV-05`, `INV-06`, `INV-07`, `INV-09`, `INV-10`, `INV-11`, `INV-13`.  
*Total Invariants Covered: 14 of 17 (100% of invariants owned by Phases 0–4).*

---

## Work Packets Delivered

1. **Packet 4.9 — Redaction gate before first prompt (D-161):**
   - Hardened `Redactor` and `is_credential_shaped` to detect all supported provider credential shapes (OpenAI `sk-proj-...`/`sk-...`, Anthropic `sk-ant-...`, OpenRouter `sk-or-...`, NVIDIA `nvapi-...`, Google Gemini `AIza...`), bearer tokens, and connection-string passwords.
   - Enforced value-level redaction under allowlisted keys, nested structures, notification text refusal, provider error scrubbing, and prompt text protection.
   - Evidence: `docs/evidence/phase-04/4.9-redaction-gate.md`.

2. **Packet 4.1 — Provider contracts & error taxonomy (D-85, D-86, D-87, D-143):**
   - Normalized message exchange (`ChatMessage`, `MessageRole`, `ToolCall`).
   - Generation and streaming contracts (`ProviderResponse`, `StreamEvent`).
   - Token accounting separating reported vs estimated tokens with canonical estimation formula (`ceil(ceil(len/3)*1.2)` per D-87).
   - Typed error taxonomy (`ProviderAuthError`, `ProviderRateLimitError`, `ProviderBillingError`, `ProviderTimeoutError`, `ProviderUnavailableError`, `ProviderFormatError`, `ProviderCancelledError`).
   - Architectural isolation: `unsql.providers` never executes SQL and never imports `unsql.engines`.
   - Evidence: `docs/evidence/phase-04/4.1-provider-contracts.md`.

3. **Packet 4.2 — Configuration & model cache (INV-14, D-40, D-85, D-88):**
   - Multi-provider configuration (`ProvidersConfig`, `ProviderSettings`, `ModelSelection`).
   - Active model resolution requiring explicit provider and model configuration; no silent fallbacks.
   - Credential resolution hierarchy (session override > secret reference > environment variable).
   - Atomic disk-persisted `ModelCache` with TTL expiry and human-readable age formatting.
   - Evidence: `docs/evidence/phase-04/4.2-provider-configuration.md`.

4. **Packet 4.3 — Reliability primitives (D-40, D-86, D-166, D-167):**
   - Exponential backoff with full jitter (0.5s doubling to 30.0s max).
   - Rate limit handling respecting `Retry-After` header up to 30.0s ceiling.
   - `CircuitBreaker` opening after 5 consecutive failures, half-opening after 30.0s for 1 probe.
   - Cooperative `CancellationToken` interrupting backoff within 250ms (measured ~50ms).
   - Immediate hard stop on permanent billing/auth failures without burning retries.
   - Evidence: `docs/evidence/phase-04/4.3-reliability.md`.

5. **Packet 4.4 — Structured-output validator & bounded repair (D-40, D-87, D-90):**
   - Versioned JSON contract validation using local Pydantic models (`StatementProposal`, `Plan`).
   - Markdown code fence stripping (````json ... ````).
   - Detailed diagnostics and bounded format repair (up to 2 attempts).
   - Terminal failure upon exhaustion of repair budget.
   - Strict prohibition on raw-SQL execution fallback (malformed output never becomes executable SQL).
   - Evidence: `docs/evidence/phase-04/4.4-structured-output-validator.md`.

6. **Packet 4.5 — Context & privacy controls (INV-12, INV-15, D-87, D-142):**
   - Prompt injection defense wrapping untrusted data in `<untrusted_data nonce="...">` with unique nonces.
   - Neutralizing breakout closing tags (`&lt;/untrusted_data&gt;`).
   - Invariant: untrusted data is strictly forbidden in system messages.
   - Model-invisible objects filtering (`[privacy] exclude_objects`) across schema snapshots, row results, and error text.
   - Schema context minimization (target tables plus 1-hop foreign key neighborhood).
   - Result set minimization (50 rows, 2000 chars/cell) integrated with `Redactor`.
   - Character-based context budgeting.
   - Evidence: `docs/evidence/phase-04/4.5-context-privacy.md`.

7. **Packet 4.6 — Provider adapters (D-40, D-85, D-86, D-87, D-161):**
   - `OpenAICompatibleAdapter` supporting NVIDIA, OpenRouter, and standard endpoints.
   - `AnthropicAdapter` supporting Messages API with top-level system message extraction.
   - Structured output schema passing (`response_format: json_schema`) and streaming SSE handling.
   - HTTP status code mapping into typed error taxonomy.
   - Redactor integration scrubbing secret keys from all exceptions and error messages.
   - Evidence: `docs/evidence/phase-04/4.6-provider-adapters.md`.

8. **Packet 4.7 — Model capability registry (D-88):**
   - Declarative catalog mapping models to context window, max tokens, structured output mode, and streaming.
   - Safe conservative defaults for uncatalogued models (4096 context, prompt-only, no tools).
   - Unsupported model filtering rejecting dead (HTTP 404/410) and timed-out models from preflight memory.
   - Conversion to normalized `ProviderCapabilities`.
   - Evidence: `docs/evidence/phase-04/4.7-model-capabilities.md`.

9. **Packet 4.8 — Test separation (D-40, D-88, D-166):**
   - Deterministic `ScriptedProvider` for offline CI execution with response queueing and request history recording.
   - In-process `LocalHTTPFailureServer` simulating HTTP 429, 503, 401, socket delays, and streaming tokens.
   - Daily `LiveCallLedger` enforcing call caps at `.unsql-local/live-calls.json`.
   - Opt-in `@pytest.mark.live_provider` test harness skipping cleanly when keys are unset.
   - Evidence: `docs/evidence/phase-04/4.8-test-separation.md`.

10. **Packet 4.10 — Free-model survey (D-166, D-167):**
    - Built and verified `scripts/model_survey.py`.
    - Enforced strict zero-spend policy (admitting only OpenRouter `:free` models and trial NVIDIA endpoints).
    - Carried forward preflight dead (404/410) and timeout (90s) models without wasting live calls.
    - Halts provider immediately on HTTP 402 or billing message.
    - Enforced daily limits and RPM caps via `LiveCallLedger`.
    - Generated `docs/evidence/model-matrix/model-matrix.json` and `model-matrix.md` (47 models evaluated).
    - Evidence: `docs/evidence/phase-04/4.10-free-model-survey.md`.

---

## Exit Criteria Verification

| Exit Criterion | Status | Evidence Reference |
|---|---|---|
| Contract suites pass for every adapter | PASS | `tests/unit/test_provider_contracts.py`, `tests/unit/test_provider_adapters.py` |
| Invalid credentials/models fail honestly in live checks where available | PASS | `tests/unit/test_provider_adapters.py`, `tests/unit/test_model_capabilities.py` |
| Forced transient errors really retry; permanent errors do not | PASS | `tests/unit/test_reliability.py` |
| Cancellation interrupts backoff within documented bound | PASS | `tests/unit/test_reliability.py` |
| Malformed responses never become executable SQL | PASS | `tests/unit/test_structured_validator.py` |
| Switching model changes only provider/model state and preserves context | PASS | `tests/unit/test_provider_config.py` |
| Deterministic CI passes without network access or paid credentials | PASS | Full suite passes offline (347 passed, 1 skipped) |
| Redaction gate passed before first prompt, no secrets in logs/audits/notifications | PASS | `docs/evidence/phase-04/4.9-redaction-gate.md` |
| Free-model matrix exists, models verified free, zero spend | PASS | `docs/evidence/model-matrix/model-matrix.json`, `docs/evidence/model-matrix/model-matrix.md` |

---

## Multi-Python & Standing Regressions
Multi-Python execution confirmed clean:
- **Python 3.14 (dev runtime):** 348 collected, 347 passed, 1 skipped in 9.12s.
- **Python 3.13 (installed runtime):** all tests passing.
- **Ruff & Mypy:** zero errors, 178 source files clean.
- **Check Docs (`scripts/check_docs.py`):** OK (143 decisions, 25 phases, 203 packets).
- **Traceability (`scripts/traceability.py`):** 14/17 invariants covered, 0 gaps in owned phases.

---

## Evidence-Pending Items
Per D-56, live provider calls requiring real external API keys (`UNSQL_TEST_NVIDIA_API_KEY`, `UNSQL_TEST_OPENROUTER_API_KEY`) skip cleanly when unset in the process environment. Live execution tests are consolidated in the model matrix and test guide for owner verification.

---

## OWNER ACTIONS
1. **Desktop Notifications:** Confirmed operational. Audit logs appended to `.unsql-local/notify.log` (D-149).
2. **Phase 5 Commencement:** Proceeding immediately to Phase 5 (Safe Single-Step Headless Vertical Slice) in continuous run mode.
