# Phase 1 Implementation Plan — Foundations, Domain Contracts, and Audit Primitives

- **Phase:** 1 — Foundations
- **Status:** In progress
- **Run Order Position:** 1 of 25
- **Goal:** Build the stable vocabulary, package layout, domain contracts, deterministic state machine, event system, audit primitives, configuration, and security redaction infrastructure every later phase depends on.

---

## Work Packets in Dependency Order

### Packet 1.1: Package Boundaries and Architecture Layering
- **Objective:** Establish the clean package structure under `src/unsql/` defined in `README.md` and enforce strict import directionality tests that prevent interfaces (UI, CLI, MCP) from bypassing policy/runtime to touch concrete database execution.
- **In scope:**
  - Create `src/unsql/` package trees:
    - `unsql.domain`: Core domain models, IDs, results, and interfaces.
    - `unsql.sql`: SQL parsing, lexing, analysis, and validation abstractions.
    - `unsql.policy`: Deterministic risk classification, approval brokering, policy evaluation.
    - `unsql.runtime`: Execution gateway, transaction manager, state machine, verification.
    - `unsql.engines`: Database engine adapters (SQLite, PostgreSQL, etc.).
    - `unsql.providers`: LLM provider clients, prompt templates, response parsers.
    - `unsql.workflow`: Multi-step plan execution, session state, undo journal.
    - `unsql.events`: Typed event bus and subscribers.
    - `unsql.audit`: Append-only audit logger and reconstruction.
    - `unsql.config`: Versioned configuration and secret references.
    - `unsql.ui`: Terminal UI and console formats.
    - `unsql.mcp`: MCP server implementation.
  - Implement import-linter / AST directionality unit test ensuring:
    - `domain` imports nothing from outer layers.
    - `ui` and `mcp` import only from `runtime`, `workflow`, `domain`, `config` (never direct `engines`).
    - `engines` do not import from `ui`, `mcp`, or `providers`.
- **Out of scope:** Concrete database engine implementations (Phase 2), LLM API clients (Phase 4).
- **Invariants touched:** `INV-02` (One execution gateway).
- **Acceptance tests:** AST test scanning all imports across `src/unsql/` asserting legal dependencies.

---

### Packet 1.2: Domain IDs and Result Families
- **Objective:** Implement typed, collision-resistant ULID identifiers with prefix validation and immutable result/error families (D-11, D-13).
- **In scope:**
  - Standard-library in-repo ULID implementation: 48-bit millisecond timestamp + 80-bit randomness (Crockford base32, monotonic within same millisecond).
  - Strongly typed ID types with distinct prefixes:
    - `ses_` (SessionID)
    - `trn_` (TurnID)
    - `pln_` (PlanID)
    - `stp_` (StepID)
    - `stm_` (StatementID)
    - `con_` (ConnectionID)
    - `apr_` (ApprovalID)
    - `evt_` (EventID)
  - Result families: `Result[T, E]`, `ExecutionOutcome` (`Success`, `Failed`, `Cancelled`, `Unknown`), `ErrorCode` catalog.
  - Hypothesis property tests for ID monotonicity, bit-length, prefix validation, and Crockford base32 round-tripping.
- **Invariants touched:** `INV-13` (Cancellation is bounded and honest).

---

### Packet 1.3: Versioned Contracts (Pydantic v2 Models)
- **Objective:** Implement frozen, strict Pydantic v2 models for all contracts defined in `PROMPT.md` §5 and matching `docs/phase0/contracts/` JSON Schemas.
- **In scope:**
  - `ConnectionContext` (`con_`, engine type, credentials ref, capabilities, dialect).
  - `SchemaSnapshot` (tables, columns, indexes, foreign keys, triggers, fingerprint).
  - `StatementProposal` (`stm_`, raw SQL, dialect, declared intent).
  - `AnalyzedStatement` (`stm_`, statement kind, target/read resources, risk class).
  - `PolicyDecision` (allow/deny, required approval, reasons, matched rules).
  - `ExecutionResult` (rows, affected count, duration_ms, outcome).
  - `TurnResult` (summary, plan outcome, step results).
  - `schema_version` (`major.minor`) validation and schema drift tests comparing model JSON schemas to `docs/phase0/contracts/`.
- **Invariants touched:** `INV-04` (Fail closed), `INV-06` (Policy is deterministic).

---

### Packet 1.4: Deterministic Turn and Step State Machine
- **Objective:** Implement strict state machine transitions for Turns and Steps per `PROMPT.md` §6 and `docs/phase0/contracts/state-machine.json`.
- **In scope:**
  - States: `Planning`, `AwaitingApproval`, `Executing`, `Verifying`, `Completed`, `Failed`, `Cancelled`, `Unknown`.
  - Illegal transition guards throwing typed `IllegalStateTransitionError`.
  - Handling of partial, cancelled, and unobserved/unknown outcomes.
  - Hypothesis stateful property testing of valid transition paths.
- **Invariants touched:** `INV-02`, `INV-11`, `INV-13`.

---

### Packet 1.5: Typed Event System and Bus
- **Objective:** Implement in-memory typed event bus with guaranteed sequence ordering, correlation IDs, and non-blocking failure isolation.
- **In scope:**
  - Typed events (`EventID`, timestamp, topic, payload, `TurnID`, `SessionID`).
  - Subscriber registration with synchronous ordering guarantees for audit sinks.
  - Failure isolation for telemetry/informational subscribers.
  - Integration with shared redactor hook before dispatch.
- **Invariants touched:** `INV-10` (Audit precedes side effects).

---

### Packet 1.6: Append-Only Audit Primitives and Turn Reconstruction
- **Objective:** Implement durable append-only local audit log with fsync guarantees, schema versioning, and state reconstruction.
- **In scope:**
  - Append-only JSON Lines format with RFC 3339 UTC timestamps and monotonic sequence numbers.
  - Immediate `flush()` and `os.fsync()` before side effect execution.
  - Reader and parser capable of reconstructing full turn history from audit events.
  - Tamper detection via SHA-256 event chaining (D-12).
- **Invariants touched:** `INV-03`, `INV-10`.

---

### Packet 1.7: Versioned Configuration and Secret References
- **Objective:** Implement additive, versioned configuration system supporting env var overlays and indirection for secrets (D-15).
- **In scope:**
  - TOML configuration format with additive schema migration.
  - Secret references: secrets are referenced by env var name (`${ENV_VAR}`) or secret manager reference, never stored in plaintext in config files.
  - Strict validation of config keys and paths.
- **Invariants touched:** `INV-15` (No secrets in prompts or logs).

---

### Packet 1.8: Deterministic Test Harness and Fakes
- **Objective:** Create reusable test primitives, fake clocks, in-memory audit sinks, fake engine adapters, and fake approval brokers.
- **In scope:**
  - `FrozenClock` for deterministic timestamp generation.
  - `DeterministicIDGenerator` for test reproducibility.
  - `MemoryAuditSink` and `RecordingEventBus`.
  - `FakeEngineAdapter` simulating successes, failures, and connection drops.
- **Invariants touched:** All.

---

### Packet 1.9: Redaction and Notification Hardening (D-161)
- **Objective:** Ensure all sensitive data (passwords, tokens, API keys, DSNs, connection strings) is unconditionally scrubbed before reaching logs, audit files, event bus, or desktop notifications.
- **In scope:**
  - Redaction engine: regexes for common token formats (Bearer, API keys, DSN passwords) and exact-match dictionary scrubbing.
  - Key allowlist hardening: keys like `author`, `authority`, `authentication_method` holding secret-shaped strings must still be redacted.
  - `scripts/notify.py` integration: ensure notification `title` and `message` pass through redactor and refuse secret-shaped content.
  - Unit tests with positive, negative, and adversarial inputs.
- **Invariants touched:** `INV-15` (No secrets in prompts or logs by default).

---

## Phase 1 Exit Criteria Verification
1. Contract round-trip tests and invalid-contract tests pass.
2. Illegal state transitions fail deterministically.
3. A synthetic turn can be reconstructed in order from audit events.
4. Secret fixtures are redacted from operational logs and audit files (including allowlist bypasses and notification payloads).
5. Import-boundary tests prove UI/MCP cannot reach concrete engine adapters.
6. Multi-Python matrix (3.11, 3.12, 3.13, 3.14), ruff, and mypy pass.
