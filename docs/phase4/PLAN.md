# Phase 4 Plan: Provider-Neutral AI Layer

## Goal
Obtain validated structured proposals from multiple provider shapes (OpenAI-compatible and Anthropic) without coupling product logic to any vendor SDK, enforcing strict timeouts, circuit breaking, retry bounds, context budgeting, schema validation, prompt-injection defense, and token accounting, while strictly preventing credential leakage and adhering to the safety gate (no execution of SQL).

---

## Packet Breakdown & Dependency Order

### Packet 4.9: Redaction Gate Before the First Prompt (D-161, Worked First)
- **Objective:** Re-run Packet 1.9 redaction tests and add comprehensive provider-specific cases: credential-shaped values (API keys for OpenAI, Anthropic, OpenRouter, NVIDIA, bearer tokens, connection-string passwords) under allowlisted keys, inside nested structures, in notification text, in provider error messages, and in prompt builders. Must include negative controls and fail without fix.
- **Files touched:**
  - `src/unsql/domain/redaction.py`
  - `tests/unit/test_redaction.py`
- **Invariants touched:** `INV-15`.

---

### Packet 4.1: Provider Contracts
- **Objective:** Define provider-neutral contracts (`ProviderAdapter`, `ChatMessage`, `MessageRole`, `ChatCompletionRequest`, `ChatCompletionResponse`, `TokenUsage`, `StreamChunk`, `ProviderCapabilities`, `ProviderError` taxonomy). The provider layer must never execute SQL and must never import the `engines` package (D-40, D-85, INV-01).
- **Files touched:**
  - `src/unsql/providers/base.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_contracts.py`
- **Invariants touched:** `INV-01`, `INV-14`.

---

### Packet 4.2: Configuration
- **Objective:** Multiple providers configuration, explicit active model and provider (no default provider or model per D-85 / INV-14), credential resolution order (session override -> secret reference -> documented environment variables), model cache with age tracking, and strict prohibition of silent fallbacks.
- **Files touched:**
  - `src/unsql/providers/config.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_config.py`
- **Invariants touched:** `INV-14`, `INV-15`.

---

### Packet 4.3: Reliability
- **Objective:** Timeouts (connect 10s, read 120s non-streaming, 60s idle streaming, 300s total per call), bounded transient-only retries (429, 5xx, timeouts only) with exponential backoff, full jitter, and `Retry-After` header adherence up to 30s. Circuit breaker: opens after 5 consecutive failures for one provider/model, half-opens after 30s with 1 probe request. Interruptible backoff waits responding within 250ms (D-40, D-86).
- **Files touched:**
  - `src/unsql/providers/reliability.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_reliability.py`
- **Invariants touched:** `INV-13`, `INV-14`.

---

### Packet 4.4: Structured-Output Validator
- **Objective:** Versioned JSON schema validation, local Pydantic contract enforcement, bounded format repair (up to 2 attempts per D-40), and terminal failure without falling back to raw-SQL execution (D-40, D-87, INV-01, INV-04).
- **Files touched:**
  - `src/unsql/providers/validator.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_structured_validator.py`
- **Invariants touched:** `INV-01`, `INV-04`.

---

### Packet 4.5: Context & Privacy Controls
- **Objective:** Context budgeting with token estimation (`ceil(characters / 3)` + 20% safety margin per D-87), schema minimization (relevant tables by name and one FK hop first), result data capping (50 rows, 2000 chars/cell), and prompt-injection defense using `<untrusted_data nonce="...">` with per-request random nonces, neutralizing internal delimiters (D-87, INV-15).
- **Files touched:**
  - `src/unsql/providers/context.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_context.py`
- **Invariants touched:** `INV-15`.

---

### Packet 4.6: Provider Adapters
- **Objective:** Implement concrete `OpenAICompatibleProvider` (supporting base URL, headers, JSON schema / tool calls) and `AnthropicProvider` (header `anthropic-version: 2023-06-01`, Messages API) using pure `httpx` with explicit timeouts and no vendor SDKs (D-40, D-85).
- **Files touched:**
  - `src/unsql/providers/openai_compatible.py`
  - `src/unsql/providers/anthropic.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_adapters.py`
- **Invariants touched:** `INV-01`, `INV-14`.

---

### Packet 4.7: Model Capability Registry
- **Objective:** Declarative capability registry mapping models to structured-output suitability (JSON schema, tool call, or prompt-only), context window sizes, streaming support, and unsupported model filtering (D-88).
- **Files touched:**
  - `src/unsql/providers/capabilities.py`
  - `src/unsql/providers/model_registry.toml`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_model_capabilities.py`
- **Invariants touched:** `INV-09`, `INV-14`.

---

### Packet 4.8: Test Separation
- **Objective:** Deterministic `ScriptedProvider` for CI, local loopback `http.server` failure server for fault injection, and opt-in live verification jobs (`live_provider` marker, strictly honoring call caps and redaction rules) (D-88, D-166).
- **Files touched:**
  - `src/unsql/providers/testing.py`
  - `src/unsql/providers/__init__.py`
  - `tests/unit/test_provider_testing.py`
- **Invariants touched:** `INV-14`, `INV-15`.

---

### Packet 4.10: Free-Model Survey
- **Objective:** Build `scripts/model_survey.py` surveying candidate models from `docs/evidence/model-matrix/preflight-2026-11-06.json`, verifying freeness under D-166, probing with minimal ping and structured output, enforcing rate pacing and daily caps, recording ledger `.unsql-local/live-calls.json`, and writing `model-matrix.json` and `model-matrix.md` (D-166).
- **Files touched:**
  - `scripts/model_survey.py`
  - `tests/unit/test_model_survey.py`
  - `docs/evidence/model-matrix/model-matrix.md`
  - `docs/evidence/model-matrix/model-matrix.json`
- **Invariants touched:** `INV-14`, `INV-15`.
