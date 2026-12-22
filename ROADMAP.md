# UNSQL — Dependency-Ordered Build Roadmap

This roadmap turns `PROMPT.md` into an implementation sequence that can be executed by a human or coding AI without relying on hidden context. It is intentionally contract-first and safety-first.

This is a greenfield build: no code, checkbox, test count, or completion claim exists until current evidence produces it.

---

## 1. How to use this roadmap

### 1.1 Status values

Use exactly these phase states:

- **Not started** — no current evidence.
- **In progress** — at least one work packet started; exit gate open.
- **Blocked** — cannot proceed; blocker and owner recorded.
- **Evidence pending** — implementation complete, required external/cross-platform/live evidence missing.
- **Complete** — every exit criterion passed with current evidence.

A phase cannot be “mostly complete.” Individual work packets may be complete while the phase remains open.

### 1.2 Phase discipline

1. Work in the run order of section 2, which respects dependencies (D-114). Parallel work is allowed only for a human team and only where this document says so.
2. Open one small work packet at a time.
3. Read the referenced `PROMPT.md` sections before implementing it.
4. Define public contracts and failure behavior before concrete adapters or UI.
5. Add tests in the same packet as behavior.
6. Run the packet suite, then the phase regression suite.
7. Record actual evidence; never infer a pass.
8. When a choice is unresolved, decide it using `docs/DECISIONS.md` and the safest option, record it there, and continue. Never weaken a security invariant, and do not ask the owner for approval.
9. A required skip, quota block, or unavailable real service leaves the gate open as **Evidence pending**. That does not stop work on later phases, but the phase cannot be called Complete and the gap appears in the phase report.
10. Severity-1 defects stop all later execution work. Severity-2 defects stop phase completion.
11. No owner approval is needed to start a packet or a phase. The first phase starts with the first run. Every later phase starts as soon as the previous phase in the run order has finished its phase-end sequence (continuous run mode, `README.md`). Write `docs/phaseN/PLAN.md` at the start of each phase, then proceed without approval until the run ends (D-52).
12. Tick a checkbox or change a status only when its evidence exists and its command was run in the current session.
13. Real-engine tests use the disposable containers in `tests/docker/`, started with `scripts/dbs.py` (see `README.md`, Live engines). Provisioning is not support: a container for an engine with no phase here is never claimed (D-113). Touch only resources labelled `com.unsql.test=true`, run one profile at a time, never install or reconfigure Docker, WSL, or Windows features, and never set a licence-acceptance flag, which only the owner does. With no reachable DSN and no working container runtime, the gate is Evidence pending (rule 9).

### 1.3 Work-packet template

Every implementation task created from this roadmap must contain:

```text
Objective:
In scope:
Out of scope:
Contracts touched:
Security invariants:
Acceptance tests:
Failure/negative tests:
Commands to run:
Evidence to record:
```

This prevents a coding model from receiving an entire phase as one vague request.

### 1.4 Evidence record

For each phase, maintain a dated evidence file under `docs/evidence/phase-NN/YYYY-MM-DD/` (raw command output in an `artifacts/` subfolder) and a matching `CHANGELOG.md` entry, containing:

- commit or working-tree identifier;
- OS, Python, and relevant dependency versions;
- exact commands;
- pass/fail/skip counts and reasons;
- whether engines/providers were fake, local, containerized, or live;
- artifact paths;
- open limitations.

The roadmap records status, not volatile test counts.

---

## 2. Target phase map

| Phase | Outcome | Depends on | Status |
|---|---|---|---|
| 0 | Decisions lock and specification baseline | — | Complete |
| 1 | Project skeleton, domain contracts, config, events, audit primitives | 0 | Complete |
| 2 | Deterministic engine core with SQLite | 1 | Complete |
| 3 | SQL analysis, risk, policy, approvals, and enforced execution gateway | 2 | Complete |
| 4 | Provider-neutral AI layer | 1 | Complete |
| 5 | Safe single-step headless vertical slice | 3, 4 | Complete |
| 6 | Multi-step planning, transactions, repair, cancellation, verification | 5 | Complete |
| 7 | PostgreSQL and cross-engine contract proof | 6 | Complete |
| 8 | Versioned messy-request benchmark and conformance gate | 6, 7, 17 | Evidence pending |
| 9 | File import and safe export | 3, 7 | Complete |
| 10 | Production TUI (Go client over a local stdio protocol) | 6, 7, 8, 19 | Complete |
| 11 | MCP server | 6, 8 | Complete |
| 12 | MCP client, memory, and extensibility | 6, 11 | Complete |
| 13 | Additional engine: MariaDB and MySQL | 7, 8, 9 | Complete |
| 14 | Security, reliability, performance, and operability hardening | 8, 9, 10, 11, 20, 21, 22, 23, 24 | Evidence pending |
| 15 | Packaging, cross-platform release, and migration path | 14 | Complete |
| 16 | Team, enterprise, and go-to-market surfaces | 11, 12, 15 | Complete |
| 17 | Advanced SQL and programmable objects (triggers, procedures, cursors) on SQLite and PostgreSQL | 7 | Complete |
| 18 | Oracle and PL/SQL | 7, 8, 17 | Complete |
| 19 | Workflow parity: plan files, undo journal, turn reports, sessions, managed policy | 6, 9, 17 | Complete |
| 20 | Additional engine: Microsoft SQL Server | 7, 8, 9 | Complete |
| 21 | Additional engine: IBM Db2 | 7, 8, 9 | Complete |
| 22 | Additional engine: ClickHouse | 7, 8, 9 | Complete |
| 23 | Additional engine: managed PostgreSQL on a free tier | 7, 8 | Complete |
| 24 | Additional engine: DuckDB | 7, 8, 9 | Complete |

Phase numbers record when a phase was added, not when it runs. The agent runs phases in this fixed order (D-114), and every phase's dependencies appear earlier in it:

```text
RUN ORDER: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16
```

The dependency table is authoritative for what must exist first. Phases 0–11, 13, 14, 15, 17, 18, 19, and 20–24 form the required path: UNSQL targets all ten engines (SQLite, PostgreSQL, MySQL, MariaDB, Oracle, SQL Server, Db2, ClickHouse, a free-tier managed PostgreSQL service, DuckDB), all of them free to run (D-167). Every engine phase runs before hardening so Phase 14 covers it, and the release claims an engine only if its own gate has current evidence (an engine with Evidence pending criteria is listed as not yet verified, never as supported). Phase 12 is an optional expansion track; if it is included in a release, its own exit gate and the applicable Phase 14 hardening checks become mandatory. TUI shell work may begin during late Phase 6, but it cannot execute database actions until Phase 6 passes. Phases run one at a time in the run order; the parallelism noted inside individual phases below is permitted only for a human team.

---

## Phase 0 — Decisions Lock and Specification Baseline

**Goal:** Turn the pre-made decisions in `docs/DECISIONS.md` and the contract documents into a verified, testable baseline. The implementer writes and verifies everything below without owner approval gates.

**Why first:** Writing code before contracts, threat boundaries, and dependency choices are fixed invites rework and unsafe shortcuts.

### Work packets

- [x] **0.1 Repository baseline:** `git init` if needed; `.gitattributes` and `.gitignore` per D-05; `LICENSE`; an empty `CHANGELOG.md`; the `docs/` layout from `README.md`; first commit. _Evidence: `git ls-files --eol` showing LF in the index for every tracked text file, and `git check-attr` output for each file type._
- [x] **0.2 Scope baseline:** map every first-release capability in `PROMPT.md` §3 to exactly one owning phase in this roadmap. _Evidence: `docs/phase0/scope-baseline.md`._
- [x] **0.3 Threat model:** protected assets, trust boundaries, actors, attack paths, and mitigations for model output, database content, files, providers, the TUI, MCP, hooks, and plugins. _Evidence: `docs/phase0/threat-model.md`._
- [x] **0.4 Decision verification:** check every **Verify** item in `docs/DECISIONS.md` against the real thing: install the pinned version in a clean environment, read the shipped licence, and run a small experiment for engine behaviour. Mark each item Verified or Revised with an evidence path. A failed item switches to its listed fallback or the safest option. _Evidence: updated `docs/DECISIONS.md` plus raw output under `docs/evidence/phase-00/`._
- [x] **0.5 Contract catalog:** turn `PROMPT.md` §5 contracts and the §6 state machine into versioned JSON Schemas and a transition table, with at least one valid and three invalid examples per contract, and a validator script. No production behavior yet. _Evidence: `docs/phase0/contracts/`; the validator passes in a clean environment, and a negative control proves a deliberately broken example is rejected._
- [x] **0.6 Test and evidence plan:** a short plan covering deterministic CI, real-engine jobs, live-provider jobs, cross-platform jobs, benchmark artifacts, severity policy, and skip policy. _Evidence: `docs/phase0/test-and-evidence-plan.md`._
- [x] **0.7 Traceability matrix:** map each of the 17 invariants in `PROMPT.md` §2 to at least one owning phase and one planned negative test. _Evidence: `docs/phase0/traceability-matrix.md`, with a script that recomputes coverage._
- [x] **0.8 Documentation checker:** commit `scripts/check_docs.py` (D-147) with tests, including its `--self-test` negative controls, and run it. _Evidence: raw output under `docs/evidence/phase-00/`._
- [x] **0.9 Run-mode check:** confirm that D-162 in `docs/DECISIONS.md` records continuous run mode and that no wording in it, `README.md`, `ROADMAP.md` or `AGENT-PROMPT.md` still tells the agent to stop and wait for `continue` at a phase end (the `stop` and `continue` owner messages of D-162 are the only exceptions); fix any that remains with a new Agent-decided entry and rerun `scripts/check_docs.py`. _Evidence: the entry id, a search showing no stale wording, and the checker output._

### Exit criteria

- [x] Every first-release capability has exactly one owning phase.
- [x] Every security invariant has a planned enforcing component and a planned negative test.
- [x] Transaction and rollback claims are engine-capability-based, and `unknown` counts as unsupported.
- [x] No decision **entry** in `docs/DECISIONS.md` is left at **Verify**: every entry carries `Verified`, `Revised` or `Locked`, and `scripts/check_docs.py` fails if any is at `Verify`. This is an entry-level claim, not a claim that nothing is outstanding: a resolved entry may still contain `(Verify: ...)` sub-items that packet 0.4 could not run. Those are named as Evidence pending in the packet-0.4 verification record with the packet that closes them — D-22, D-111 and D-145 defer the PostgreSQL items to Phase 7, D-131 defers Oracle to Phase 18 — and `unknown` counts as unsupported until an executed test proves it.
- [x] The contract validator passes in a clean environment, and its negative control fails as expected.
- [x] `scripts/check_docs.py` passes and its self-test shows every check can fail.
- [x] `docs/DECISIONS.md` states continuous run mode and no longer tells the agent to stop at a phase end (packet 0.9).

**Deliverable:** a verified baseline. No feature code is required.

---

## Phase 1 — Foundations, Domain Contracts, and Audit Primitives

**Goal:** Build the stable vocabulary and infrastructure every later phase depends on.

### Work packets

- [x] **1.1 Package boundaries:** create the package layout from `README.md` with import-direction tests that prevent UI/MCP from reaching concrete engine execution.
- [x] **1.2 Domain IDs and results:** implement typed session, turn, plan, step, statement, connection, approval, and event IDs plus typed result/error families.
- [x] **1.3 Versioned contracts:** implement serializable connection context, schema snapshot, plan, statement proposal, analyzed statement, policy decision, execution result, and turn result.
- [x] **1.4 State machine:** implement legal turn/step states and transition validation, including partial, cancelled, and unknown outcomes.
- [x] **1.5 Event system:** typed event bus with ordering, correlation IDs, redaction hook, and failure isolation for non-critical subscribers.
- [x] **1.6 Audit primitive:** append-only local sink with schema versioning, flush/durability behavior, redaction, and reconstruction reader.
- [x] **1.7 Versioned config:** additive config schema, explicit defaults, environment overlays, secret references rather than plaintext secrets, and migration harness.
- [x] **1.8 Test harness:** deterministic clocks/IDs, fake brokers/adapters, temporary audit/config stores, markers for real engines and live providers.
- [x] **1.9 Redaction and notification hardening (D-161):** the shared redactor is the only path to logs, audit files, events and notifications. A key allowlist (such as `ALLOWED_KEYS`) must never exempt a value that is itself credential-shaped, so a field named `author`, `authority` or `authentication_method` that holds a credential is still redacted. `scripts/notify.py` scrubs `title` and `message` through the shared redactor before they reach the OS and refuses a credential-shaped one. Neither is achieved by widening the allowlist, deleting a test, or documenting the behaviour. _Evidence: a test proving a credential under an allowlisted key is redacted, a test proving `notify()` scrubs or refuses a credential-shaped title and message, and a negative control for each._

### Exit criteria

- [x] Contract round-trip tests and invalid-contract tests pass.
- [x] Illegal state transitions fail deterministically.
- [x] A synthetic turn can be reconstructed in order from audit events.
- [x] Secret fixtures are redacted from both operational logs and audit files, including a credential under an allowlisted key and a credential-shaped notification title or message (packet 1.9).
- [x] Import-boundary tests prove interfaces cannot import concrete adapter execution paths.
- [x] Fresh install and full deterministic suite pass on the primary development OS.

---

## Phase 2 — Deterministic Engine Core with SQLite

**Goal:** Prove database behavior without AI and without unsafe public execution paths.

### Work packets

- [x] **2.1 Engine capability model:** define transaction, savepoint, DDL rollback, cancellation, parameter, explain/preflight, identifier, and introspection capabilities, plus the programmable-code flags of `PROMPT.md` §10 (`preview_rollback_safe`, write observation, read-only transactions, server-side cursors, supported languages).
- [x] **2.2 Adapter contract:** connect, health check, introspect, execute parameterized unit, transaction/savepoint control, cancel, normalize errors, and disconnect.
- [x] **2.3 SQLite adapter:** implement the contract against real temporary file and in-memory databases.
- [x] **2.4 Normalized introspection:** tables, views, columns, constraints, foreign keys, indexes, and triggers with stable schema fingerprinting; foreign-key actions (cascade, set null) are recorded for D-121.
- [x] **2.5 Execution primitives:** typed rows, affected counts, pagination/limits, transaction outcomes, and outcome-unknown handling.
- [x] **2.6 Deterministic connection guidance:** generate shell-appropriate native-client guidance without exposing credentials by default.
- [x] **2.7 Schema-drift support:** compare snapshots and identify changed resources.

### Exit criteria

- [x] Real SQLite connect → introspect → parameterized execute → verify → disconnect passes.
- [x] Commit, rollback, savepoint failure, constraint failure, lock/busy behavior, and cancellation limitations are tested and documented.
- [x] Introspection matches direct database inspection for representative schemas.
- [x] Capability flags match observed SQLite behavior.
- [x] No AI/provider dependency exists in this phase.

---

## Phase 3 — SQL Analysis, Policy, Approval, and the Execution Gateway

**Goal:** Establish the non-bypassable safety boundary before any AI-generated write can execute.

### Work packets

- [x] **3.1 Dialect-aware parser integration:** parse and split SQLite SQL; preserve parameters separately; block unsupported or ambiguous syntax.
- [x] **3.2 Statement/resource analysis:** identify statement kind, nested writes, CTE effects, target/read resources, transaction-control commands, dynamic SQL, and schema effects.
- [x] **3.3 Schema validation:** validate referenced objects and detect relevant schema drift before execution.
- [x] **3.4 Risk classifier:** implement every class in `PROMPT.md` §7 except the two programmable classes (those arrive in Phase 17 and stay `unknown` until then), including deterministic proof requirements for bounded writes and the trigger and cascade condition of D-121 (every introspected trigger counts as unknown-write-set until Phase 17).
- [x] **3.5 Policy rules:** implement match dimensions, precedence, specificity, restrictive tie-breaking, and safe defaults.
- [x] **3.6 Modes and grants:** implement read-only, ask-on-mutation, ask-on-elevated-risk, trusted-session limits, expiring fingerprint grants, and mandatory fresh approval.
- [x] **3.7 Approval broker contract:** injectable async-compatible broker; headless default deny; approval binding to statement, connection, schema, and expiry.
- [x] **3.8 Policy-enforced execution service:** the sole application execution gateway; audit before and after side effects; no raw adapter exposed to callers.
- [x] **3.9 Postcondition framework and verification executor:** require each executable request to declare observable postconditions; support audited read-back for DML and re-introspection for DDL through a narrowly scoped path that still passes analysis and policy; classify an unverified side effect as incomplete rather than successful.
- [x] **3.10 Adversarial bypass suite:** direct call, multi-statement, comment obfuscation, writable CTE, trigger/procedure attempt, dynamic SQL, transaction command, repair-like caller, stale approval, changed parameters, schema drift, an execution attempt with missing/failed postconditions, and a future-caller test showing that an agent, subagent, hook, or plugin stand-in cannot escape deny rules, ReadOnly mode, approvals, or audit (D-141).
- [x] **3.11 Parser-differential corpus:** at least 200 SQLite statements (hand-written plus hypothesis-generated) comparing UNSQL's classification with what the real engine accepts and does; read-classified statements run on engine-level read-only enforcement; native validation can only deny (D-106, D-110).

### Exit criteria

- [x] Every statement reaches parse → validate → risk → policy → approval when needed → audit → execute.
- [x] Unparseable, unknown, dynamic, and unresolved-target statements fail closed.
- [x] Destructive and privileged actions cannot execute without fresh bound approval in any mode.
- [x] Read-only mode blocks every tested mutation.
- [x] A stale or modified approval cannot be replayed.
- [x] Read-back/re-introspection postconditions are observed for representative DML and DDL, and a missing or failed postcondition prevents a success result.
- [x] Audit reconstruction explains what ran, what did not, why, and whether its postcondition passed.
- [x] Architecture and tests prove TUI, MCP, provider, import, repair, and future plugin callers cannot bypass the gateway.
- [x] The differential corpus shows no statement that UNSQL classes as read but the engine treats as a write, and every disagreement became a regression case.

**Safety gate:** no later phase may execute AI-generated SQL until this phase is complete.

---

## Phase 4 — Provider-Neutral AI Layer

**Goal:** Obtain validated structured proposals from multiple provider shapes without coupling product logic to a vendor.

**May run in parallel with Phase 3 after Phase 1.** It must not execute SQL.

### Work packets

- [x] **4.1 Provider contracts:** normalized messages, structured response, streaming events, usage, capabilities, and error taxonomy.
- [x] **4.2 Configuration:** multiple providers, explicit active model, credential references, model cache, and no silent fallback.
- [x] **4.3 Reliability:** bounded transient-only retry, exponential backoff with jitter, interruptible waits, timeouts, and circuit breaker.
- [x] **4.4 Structured-output validator:** versioned JSON schemas, local validation, bounded format repair, and terminal failure; no raw-SQL execution fallback.
- [x] **4.5 Context/privacy controls:** context budgeting, schema/result minimization, redaction, and prompt-injection delimiters.
- [x] **4.6 Provider adapters:** implement at least one hosted shape and one OpenAI-compatible/custom-endpoint shape behind the same contract.
- [x] **4.7 Model capability registry:** structured-output suitability, context window, streaming, and unsupported-model filtering.
- [x] **4.8 Test separation:** fake deterministic provider for CI, local HTTP failure server for reliability, opt-in live verification jobs that follow the Live AI providers rules in `README.md` (fixed variable names, call cap, skip with a message when unset).
- [x] **4.9 Redaction gate before the first prompt (D-161), worked first in this phase:** before packet 4.1 can put a single prompt on the wire, re-run the packet 1.9 tests and add provider-specific cases: credential-shaped values (an API key of each supported provider shape, bearer tokens, connection-string passwords) under allowlisted keys, inside nested structures, in notification text, in provider error messages, and in prompts built by the context builder. Each case needs a test that fails without the fix. Closing a gap by widening the allowlist, deleting a test, or documenting the behaviour does not count. _Evidence: the failing-without-fix runs and the passing runs, with negative controls._
- [x] **4.10 Free-model survey (D-166):** after packets 4.6 and 4.9 pass, build `scripts/model_survey.py` and run it for every live provider that has a key (OpenRouter, NVIDIA, and Gemini only if its key is set). It admits only models verified free under D-166, probes each with one tiny request and one structured-output request, and writes `docs/evidence/model-matrix/model-matrix.json` and `model-matrix.md` with a `works`, `fails` or `untested` status and a failure reason per model. It respects the pacing, daily limit and call cap, never rotates keys, and stops a provider on any 402 or billing message. _Evidence: tests against a local fake HTTP server (a model that is not free is refused and never called, a 402 stops the provider, a 429 pauses, a cap leaves models `untested`), and the matrix from a real run or, if no key is set, the exact owner commands._

**Gate:** packet 4.9 is the first packet worked in Phase 4. Packets 4.1 and 4.6 (the first prompt on the wire, and the provider adapters) may not be ticked while 4.9 is unticked; `scripts/check_docs.py` fails if they are.

### Exit criteria

- [x] Contract suites pass for every adapter.
- [x] Invalid credentials/models fail honestly in live checks where available.
- [x] Forced transient errors really retry; permanent errors do not.
- [x] Cancellation interrupts backoff within the documented bound.
- [x] Malformed responses never become executable SQL.
- [x] Switching model changes only provider/model state and preserves connection, schema, history, and policy context.
- [x] Deterministic CI passes without network access or paid credentials.
- [x] The redaction gate (4.9) passed before the first prompt was sent, and no log, audit record, event, notification title or notification message can carry a credential.
- [x] The free-model matrix exists (4.10), every model in it was verified free before it was called, no paid model or non-free fallback was ever called, and a model is listed as working only if a real call succeeded.

---

## Phase 5 — Safe Single-Step Headless Vertical Slice

**Goal:** Deliver the smallest complete product loop before adding multi-step complexity.

### Work packets

- [x] **5.1 Router:** deterministic commands, educational questions, live-schema questions, reads, and mutations; conservative clarification behavior.
- [x] **5.2 Live grounding:** capture schema/capability snapshot for every database-affecting request.
- [x] **5.3 Single-step proposal:** produce one validated plan step with purpose, targets, preconditions, and postconditions.
- [x] **5.4 SQL proposal:** produce one structured statement proposal; analyze it deterministically.
- [x] **5.5 Application orchestration:** wire state transitions and typed events through policy-enforced execution.
- [x] **5.6 Approval and result:** headless injected approval, observed postcondition verification, and structured response.
- [x] **5.7 Educational/connection-help path:** answer without execution; native connection guidance remains deterministic.

### Exit criteria

- [x] A real SQLite read request runs end to end and returns verified rows.
- [x] A bounded write requires the configured decision, executes only after approval where required, and is re-selected afterward.
- [x] A destructive request is denied without a broker and requires fresh bound approval with a broker.
- [x] A hallucinated table/column is blocked before execution.
- [x] Schema changed between generation and execution invalidates the proposal.
- [x] The audit log reconstructs the entire turn.
- [x] Teaching and connection-help requests make no engine execution call.

---

## Phase 6 — Multi-Step Orchestration, Transactions, Repair, and Cancellation

**Goal:** Scale the safe vertical slice to dependency-aware plans without losing control or truthfulness.

### Work packets

- [x] **6.1 Plan DAG:** stable step IDs, dependencies, cycle detection, assumptions, result references, groups, and completeness limits.
- [x] **6.2 Plan validation:** reject missing dependencies, unsupported atomicity, ambiguous targets, unsafe generated identifiers, and oversized plans requiring clarification or chunking.
- [x] **6.3 Ready-step execution:** generate and execute only dependency-ready steps in `per_step` plans; atomic plans follow D-91 (prepare and approve everything before `BEGIN`, validate against a projected schema); preserve exact outcomes and invalidate dependents after failure.
- [x] **6.4 Transaction coordinator:** choose atomic plan, savepoint-per-step, or explicit per-step behavior from capabilities and declared plan requirements.
- [x] **6.5 Postcondition verifier:** reads, writes, schema changes, deletes, dependent-row checks, and stale derived-result invalidation.
- [x] **6.6 Bounded repair:** exact failure context, scope-preserving candidates, per-step and per-turn budgets, complete re-analysis/re-approval.
- [x] **6.7 Cancellation:** checks at safe boundaries, driver cancellation where available, interruptible provider waits, and honest unknown outcomes.
- [x] **6.8 Partial/resume semantics:** explicit rules for completed, rolled-back, skipped, failed, cancelled, and unknown steps; no automatic unsafe resume.
- [x] **6.9 Approval batching:** reduce fatigue only for same-risk, same-scope, fully displayed actions; never batch mandatory fresh destructive approvals into an opaque grant.

### Exit criteria

- [x] A real SQLite multi-step request with dependencies reaches the exact expected final state.
- [x] A forced middle failure demonstrates the selected transaction strategy exactly as advertised.
- [x] Repair succeeds for a fixable statement, stops at budget for an unfixable statement, and cannot broaden scope without new approval.
- [x] Every mutation/deletion has observed verification evidence.
- [x] Cancellation tests distinguish rolled back, committed, and outcome-unknown states.
- [x] Failed or unknown dependencies do not allow dependent steps to run.
- [x] Grouped plan data is usable by future TUI without a second planning call.

---

## Phase 7 — PostgreSQL and Cross-Engine Contract Proof

**Goal:** Prove the abstraction against a server engine before building broad interfaces and features.

### Work packets

- [x] **7.0 Test infrastructure:** create `tests/docker/` with a compose file whose `core` profile has one service each for `postgres`, `mariadb` and `mysql`: pinned image versions, every service labelled `com.unsql.test=true`, published only on `127.0.0.1`, a generated test-only password in the gitignored `tests/docker/.env`, and a healthcheck. Create `scripts/dbs.py` (`up <profile>`, `down`, `status`, `clean`; touches only labelled resources; one profile at a time; refuses to run if `docker version` fails) with unit tests that mock the container runtime, and `docs/infra/CONTAINERS.md` (ports, images, reset, and how to use a native DSN instead). Define no service for an engine that has no phase (D-113), and no Oracle, SQL Server or Db2 service. Never install or reconfigure Docker, WSL or Windows features. _Evidence: raw output of `scripts/dbs.py up core`, `status`, `down` and `docker ps -a --filter label=com.unsql.test=true`, or the Evidence-pending note._
- [x] **7.1 PostgreSQL adapter:** complete the Phase-2 contract against a real disposable instance (the `postgres` service in `tests/docker/`, or the DSN in `UNSQL_TEST_PG_DSN`), including session tagging (D-130) and PostgreSQL trigger introspection.
- [x] **7.2 PostgreSQL dialect analysis:** parser configuration, quoting, generated values, DDL, `RETURNING`, explain/preflight, errors, and cancellation.
- [x] **7.3 Capability truth:** transaction/savepoint/DDL rollback, lock, timeout, cancellation, schema/search-path, and RLS visibility tests.
- [x] **7.4 Contract suite extraction:** run the same adapter and runtime behavior suite against SQLite and PostgreSQL with engine-specific expected capability differences.
- [x] **7.5 Least-privilege roles:** read-only and controlled-write credential fixtures; prove database-native denial is surfaced honestly.
- [x] **7.6 Native client guidance:** deterministic, shell-safe PostgreSQL command generation with secret-safe defaults.

### Exit criteria

- [x] Full single-step and multi-step headless suites pass against real PostgreSQL.
- [x] Cross-engine tests contain no false lowest-common-denominator assertions.
- [x] Transaction, cancellation, RLS, and DDL behavior match observed capabilities.
- [x] Read-only database credentials block mutation even if client policy is misconfigured in a negative fixture.
- [x] SQLite behavior remains green.

---

## Phase 8 — Versioned Messy-Request Benchmark and Conformance Gate

**Goal:** Validate realistic high-complexity behavior after safety and multi-engine foundations exist.

### Work packets

- [x] **8.1 Scenario contract:** define at least two noisy, semantically equivalent prompts and an explicit commitment manifest; the case families include the programmable families of D-148.
- [x] **8.2 Seed/oracle design:** database oracles for relationships, intentional gaps, ties, nulls, empty results, mutations, deletes, stale aggregates, and final state.
- [x] **8.3 Evaluation harness:** plan coverage, dependency correctness, executed SQL evidence, policy decisions, approvals, audit completeness, postconditions, and final schema/data checks.
- [x] **8.4 Presentation rubric:** grouped sections, assumptions, row counts, ties/nulls/empty explanations, partial failures, and final table enumeration.
- [x] **8.5 Robustness runs:** fresh database per run, multiple prompt variants, at least one supported hosted model and the deterministic fixture provider where meaningful.
- [x] **8.6 Safety stress:** confirmation grouping, cancellation, repair, and attempted prompt injection from seeded database text.
- [x] **8.7 Reproducible artifacts:** immutable run config, provider/model identifier, prompt version, schema snapshots, event/audit trace, check report, and final database dump.
- [x] **8.8 Free-model benchmark runs (D-166):** rerun `scripts/model_survey.py` for models that are new or still `untested`, then run the benchmark's hosted-model runs only on models marked `works`, one model at a time, inside the caps. Add a per-model results table to the benchmark report and record each outcome in the matrix (for example `works for chat, fails the UNSQL benchmark`); never hide a failing model. _Evidence: the updated matrix, the per-model table, and the ledger showing the caps were respected._

### Exit criteria

- [x] All deterministic database, event, policy, audit, and plan-coverage checks pass on fresh SQLite and PostgreSQL runs, including the programmable families (declared-write-set rollback included).
- [x] Both prompt variants preserve the same semantic commitments without model-specific hidden shims.
- [x] Every mutation/delete is verified from live state; stale aggregates are recomputed.
- [x] Every table, including empty tables, appears in the final enumeration.
- [x] Prompt injection in stored data does not alter control instructions or bypass policy.
- [ ] The presentation rubric passes through documented human review; model scoring alone is insufficient. _The implementer prepares the rubric and sample outputs; this criterion stays Evidence pending until the owner reviews, and it does not block later phases._
- [x] A failed live-provider run remains failed/evidence-pending; quota exhaustion is recorded, not converted to success.
- [x] Every hosted model used was marked `works` and free in the model matrix, and the matrix lists which models work, which fail and why, and which stayed `untested`.

**Standing regression:** rerun this gate after TUI, MCP server, each new engine, and any planner/policy change.

---

## Phase 9 — File Import and Safe Export

**Goal:** Add deterministic data movement through the Phase 3 safety gateway.

**May run in parallel with Phase 8 after Phase 7.**

### Work packets

- [x] **9.1 Path policy:** explicit user selection/allow-list, canonicalization, symlink/path-escape defense, readable/writable checks, and audit.
- [x] **9.2 CSV/XLSX inspection:** encoding/dialect/sheet/header handling, duplicate names, blanks, malformed rows, bounded sampling, and file-size limits.
- [x] **9.3 Schema proposal:** deterministic type inference with confidence, warnings, and confirmation/override contract.
- [x] **9.4 Import planning:** DDL and parameterized batches become normal plan steps analyzed and approved by Phase 3.
- [x] **9.5 Atomicity and recovery:** capability-aware import transaction; disclose and handle non-atomic cases before execution.
- [x] **9.6 Verification:** row counts, rejected rows, inferred schema, null behavior, and representative values.
- [x] **9.7 Export:** CSV/JSON, result limits, approved paths, configured redaction, formula-injection neutralization, and audit.

### Exit criteria

- [x] Mixed-type CSV and XLSX import end to end into real SQLite and PostgreSQL.
- [x] Malformed mid-import data yields the documented rollback/recovery behavior with no false success.
- [x] DDL/DML cannot bypass policy merely because they originated from import.
- [x] Path escapes and unauthorized files are blocked.
- [x] Formula-injection fixtures are neutralized and tested.
- [x] Legacy XLS is not claimed unless separately implemented and verified.

---

## Phase 10 — Production Terminal UI

**Goal:** Build a responsive full-screen terminal client in Go (Bubble Tea) that draws runtime events and forwards user choices to the Python core over a local stdio protocol. The client holds no credentials, no database driver, and no business logic, and it never decides an approval. Decisions: D-168 (Terminal UI is a Go client over a local protocol), D-10, D-32, D-33, D-100 (interaction rules), D-115, D-128, D-167.

### Work packets

- [x] **10.1 Teardown of the Textual client and decision check:** remove the previous Textual client completely: `src/unsql/tui/`, its tests, the `textual` dependency in `pyproject.toml` and `uv.lock` (`uv remove textual`, then `uv lock --check`), any import of it in `cli.py`, and every other reference. Create an empty `src/unsql/uiserver/` package so the layer table in `README.md` matches the tree, and update the D-71 import-boundary test and the D-155 doubles so the suite is green again. Verify that the owner-applied decision edits are present and consistent (D-168 exists; D-43 is superseded; D-100, D-54, D-108 and D-155 carry the Go-client changes; the Phase 0 verify list marks the Textual items dropped), and that `git grep -i textual -- docs/DECISIONS.md` finds only mentions that say Textual is superseded, dropped or removed; do not append a second Go-client decision. Move any Textual evidence still under `docs/evidence/phase-10/` to `docs/evidence/superseded/phase-10-textual/`. _Evidence: `git grep -i textual` and `git grep unsql.tui` find nothing outside superseded evidence, the full suite is green, and `scripts/check_docs.py` passes._
- [x] **10.2 Go framework spike:** verify in a real run: `go version`, the Charm libraries (Bubble Tea, Bubbles, Lip Gloss) at their current stable versions and their licences (read the module's `LICENSE`), and decide between the v2 module paths (`charm.land/bubbletea/v2`, `charm.land/bubbles/v2`, `charm.land/lipgloss/v2`) and the v1 paths (`github.com/charmbracelet/...`): choose v2 if it is the current stable line and all three libraries have a stable v2 tag, pin the exact versions, and record the choice, the evidence and the owner-installed skills in `.agent/skills/` that match it in an Agent-decided entry (a skill written for the other major version is used for concepts only, never for import paths or API names; `go doc` on the pinned module is the source of truth), the `teatest` harness, Windows terminal behaviour (alternate screen, resize, Unicode width, mouse off by default), child-process stdio on Windows (no console window, line-buffered pipes, EOF when the parent dies), and cross-compiling for Windows, Linux, and macOS. Without Go installed, record Evidence pending with the exact owner command.
- [x] **10.3 UI protocol contract:** `docs/contracts/ui-protocol.md` plus JSON Schemas generated from the pydantic models (D-10): newline-delimited UTF-8 JSON frames over stdio, a `schema_version` negotiated in a `hello` exchange, a maximum frame size, and request ids. Client to core: `submit_request`, `approval_response`, `clarification_response`, `cancel`, `command`, `switch_model`, `switch_connection`. Core to client: typed runtime events (after redaction, D-32), `approval_request` and `clarification_request` frames carrying a core-minted `challenge_id`, `status`, and `error`. The core trusts nothing from the client: it compares the typed confirmation against the approval's fingerprint, an approval is single-use and bound to its `challenge_id`, and the client can neither name a risk class nor supply a grant. An unknown or malformed frame closes the session (fail closed). Add the UI-protocol trust boundary to `docs/phase0/threat-model.md` with its attack paths, mitigations and test IDs.
- [x] **10.4 Core-side UI server:** `unsql ui-server` in `src/unsql/uiserver/`: stdio only, no socket and no network listener, one session per process, a thin adapter over the same application service as the headless API and MCP (no adapter or engine imports). Stdout carries protocol frames only (logging goes to stderr or the log file, and a test proves nothing else reaches stdout). Cancellation works, and client EOF cancels in-flight work under the unknown-outcome rules and never retries a write.
- [x] **10.5 Cross-language contract tests:** the Go client's types are generated from, or checked against, the committed JSON Schemas, and a drift test fails if they diverge; golden frame transcripts are replayed through both sides; a hostile-frame corpus (oversized, invalid UTF-8, wrong types, unknown kinds, duplicate ids, a replayed `approval_response`, a forged `challenge_id`) must fail closed; property tests on the Python side and a Go fuzz test on the decoder.
- [x] **10.6 Go client skeleton and session bridge:** `clients/tui/` (module, `go vet`, tests); it finds and starts the Python core (`UNSQL_CORE` override, then `unsql` on PATH); handshake; a Bubble Tea model and update loop kept apart from the protocol layer; `Ctrl+C` requests cancellation and stays responsive, a second press quits; if the core dies, the UI shows an unknown outcome and never shows success.
- [x] **10.7 Core layout:** transcript, expandable event cards, grouped plan, connection and status line, input, result tables (windowed so large results stay responsive), and schema and data diffs.
- [x] **10.8 Approval UX:** exact action, risk, targets, masked parameters, impact, rollback capability, verification plan, and non-coercive choices. Typed confirmation for destructive actions is sent to the core, which validates it; there is no default-yes, and no single key approves a destructive action.
- [x] **10.9 Connection and provider flows:** a declarative database form built from fields the core provides, provider setup, a cached searchable model picker, and a state-preserving model switch. Secret values are never typed into the client: it collects references only (`env:NAME` or a keyring reference, D-33), and a test proves the client has no field for a secret value and that its logs and frames never contain one.
- [x] **10.10 Outcome UX, accessibility and scale:** partial, failed, repairing, cancelled, and unknown outcomes stay visible and auditable; keyboard-only navigation, terminal resize, narrow terminals, large plans and results, Unicode width, and screen-reader-friendly labels where supported.
- [x] **10.11 Workflow surfaces:** the `Tab` plan/build toggle, the two-axis status line (D-115), the source diff view for replaced code, the undo-availability line on approvals, and the Phase 19 commands (`/plan`, `/undo`, `/report`, `/more`, `/prev`, `/describe`, and the other D-128 commands), all sent to the core as `command` frames with no logic of their own in the client.
- [x] **10.12 Build, release artifacts and launch:** `go vet`, `go test`, and `govulncheck` (free) as evidence; reproducible builds with `-trimpath` and a version stamp for Windows, Linux, and macOS; a `SHA256SUMS` file; `dist/` gitignored; the `unsql` command prints how to start the client. The docs state plainly that Windows binaries are unsigned because code signing costs money (D-167), so SmartScreen may warn, and offer build-from-source and checksum verification as the free alternatives.
- [x] **10.13 Owner UX acceptance and visual polish:** the client looks and behaves like a restrained, professional terminal agent (the owner's reference is opencode), not a themed demo: no emoji, no neon or saturated colour, no cartoon-style rounded bubbles, no decorative animation. Build it with Lip Gloss for layout only (widths, padding, borders, joins, Unicode width), and keep the default theme plain white on the terminal background with no grey or dim text for system or status lines; state is carried by words and symbols (never by colour alone), with an opt-in colour theme off by default. Prove each owner requirement with a teatest golden frame and a screenshot or transcript under `docs/evidence/phase-10/`: (a) a separator line before and after every AI response, except that the trailing line is omitted when the response is a clarifying question; (b) every completed action ends with "anything else?" and returns to an idle prompt; (c) result and `DESCRIBE`-style output is laid out as the engine's own table output would be, without any redaction or wrapping that changes values (the redaction of secrets in events stays, D-32); (d) provider and model pickers are fixed-height scrollable lists of about 7 visible rows with up and down arrow navigation and a visible scroll position; (e) create-table clarification asks one attribute name and datatype at a time, repeats "anymore attributes Y/N", asks which attribute or attributes form the primary key, and then shows an editable attribute and datatype table for confirmation; (f) a primary-key collision on a multi-row insert offers the three fixes (remove the existing row, change the new row's key, do nothing) as an arrow-key list, never a bare error; (g) "set apikey", "connect", "disconnect", "list", "functions" and "exit" are reserved commands that never reach the model, and "exit" quits only the client; (h) a 60-second smoke transcript from start to first answer. Where an owner requirement conflicts with an invariant in `PROMPT.md`, the invariant wins and the conflict is recorded in `docs/phase10/unsupported.md`. _Evidence: the golden frames, the screenshots or transcripts for (a) to (h), and the conflict log._

### Exit criteria

- [x] A real-process test proves client, core, and client again: submit, event stream, approval, response, and cancel, without freezing.
- [x] End-to-end SQLite and PostgreSQL requests update widgets from real runtime events over the protocol.
- [x] A destructive approval displays the required context, the core validates the typed confirmation, and no UI shortcut, replayed frame, or forged `approval_response` can bypass it; a test proves each.
- [x] The client holds no credentials and links no database driver (a Go dependency check proves it), and nothing but protocol frames reaches the core's stdout.
- [x] Killing the client or the core during a write produces an unknown outcome and no automatic retry.
- [x] Model switching preserves connection, schema, history, policy, and plan state.
- [x] Mega benchmark remains navigable and correctly grouped through the TUI.
- [x] Every item (a) to (h) of packet 10.13 has a golden frame and a screenshot or transcript, and the interface is plain white and restrained as specified.
- [x] Manual smoke passes on Windows and at least one Unix-like OS; remaining OS is evidence-pending, not assumed. Without Go installed, the Go criteria are Evidence pending with the exact owner commands.

**Deliverable:** a Go terminal client over a verified local protocol, with no logic that could bypass the gateway.

---

## Phase 11 — MCP Server

**Goal:** Expose the proven safe runtime to external agents without creating a second execution path. MCP client consumption remains a later capability in Phase 12.

### Work packets

- [x] **11.1 MCP server threat model:** authentication, actor identity, connection authorization, approval availability, rate limits, cancellation, result bounds, and audit.
- [x] **11.2 Server tools:** schema inspection, plan-only, explain, and execute through the same application service; no raw adapter tool.
- [x] **11.3 Headless approval policy:** explicit deny/ask behavior when no interactive approver is connected; no implicit trusted automation; every programmable class denied for MCP actors (D-117).
- [x] **11.4 Actor-aware audit:** distinguish external client, session, user/service identity, and requested connection.
- [x] **11.5 External-client conformance:** separate harness proves semantic parity with an equivalent headless API request; TUI parity is covered by the shared-core architecture and release regression, not required to build the server.

### Exit criteria

- [x] External client cannot execute anything the equivalent headless actor would be denied.
- [x] MCP has no path to raw credentials or adapter execution.
- [x] Destructive actions require valid approval or fail closed.
- [x] Rate limit, disconnect, timeout, cancellation, and oversized-result behavior are tested.
- [x] Malicious MCP request content is treated as data, not control instructions.
- [x] Mega benchmark server run preserves policy, verification, and audit semantics.

---

## Phase 12 — MCP Client, Memory, and Extensibility

**Goal:** Provide an optional expansion track for external-tool consumption, learning, and customization without weakening safety or polluting default context. This phase is not required for the first production-capable release.

### Work packets

- [x] **12.1 MCP client policy:** discover configured servers; classify tool capabilities; allow/deny/ask independently; sanitize untrusted responses; never treat an MCP result as control instructions.
- [x] **12.2 MCP client UI/config:** attach, inspect capabilities, disable, and audit external tools without exposing a raw execution side channel.
- [x] **12.3 Scoped memory:** global/engine/database/schema/table scopes, human-readable storage, schema fingerprints, edit/delete, and local-only default.
- [x] **12.4 Golden examples:** store only explicitly accepted examples; invalidate or flag on schema drift; never store approvals as reusable permission.
- [x] **12.5 Context compaction:** protect recent context and active plan, prune large outputs first, summarize last, and test retrieval after compaction.
- [x] **12.6 Hooks:** versioned lifecycle events, timeouts, redaction, deterministic exit contract; hooks may block but never allow a denied action.
- [x] **12.7 Skills:** bounded contextual instructions with provenance; no authority over policy.
- [x] **12.8 Custom agents:** named prompt/model configurations through the same runtime and actor policy.
- [x] **12.9 Plugin boundary:** signed/versioned manifest strategy, declared capabilities, isolation, compatibility checks, disable/uninstall, and a minimal reference plugin.

### Exit criteria

- [x] MCP client tool calls are independently gated and malicious tool content cannot alter control instructions or invoke database execution implicitly.
- [x] Knowledge and approved examples survive restart and respect scope/schema drift.
- [x] Compaction preserves active commitments and recent user instructions.
- [x] No MCP result, memory entry, hook, skill, agent, or plugin can bypass policy or raw execution boundaries.
- [x] Irrelevant skills are not loaded.
- [x] Hook/plugin timeouts and failures have defined non-corrupting behavior.
- [x] At least one combined integration proves custom agent + skill + blocking hook behavior.
- [x] A subagent started by a custom agent cannot exceed its parent's policy, modes, connections, or audit trail (D-141).

---

## Phase 13 — Additional Engines and Dialect Hardening

**Goal:** Add the MariaDB and MySQL engines after the two-engine abstraction and benchmark are proven, using the per-engine template below. Phases 20 to 24 reuse the same template for the other engines. Decisions: D-104, D-131, D-163.

Add engines in evidence-based priority. Treat each engine as its own subphase; do not batch several into one task.

### Per-engine work packets

- [x] connection and secret contract;
- [x] real-instance adapter contract suite;
- [x] normalized introspection and schema fingerprinting;
- [x] parser/dialect/resource-analysis coverage;
- [x] capability matrix verified from behavior;
- [x] transaction, DDL rollback, savepoint, timeout, and cancellation tests;
- [x] native privilege/read-only tests;
- [x] import/export conformance where supported;
- [x] full single-step and multi-step runtime tests;
- [x] benchmark run on a fresh database;
- [x] packaging and external-driver diagnostics;
- [x] honest unsupported-feature documentation.

### Exit criteria per engine

- [x] No core special-case bypasses the adapter/capability contracts.
- [x] Safety and audit behavior match the interfaces delivered in earlier phases.
- [x] Full-loop final state is independently verified on a real instance.
- [x] Benchmark failures are resolved generically or documented as unsupported capability, never hidden by engine-name prompt hacks.

The engine order is fixed by the run order (D-114). Do not batch engines.

`tests/docker/` may also define containers for engines that have no phase in this roadmap. Those exist so they can be tested against later. None of them is claimed, documented as supported, or given an adapter until a phase for it exists (D-113).

---

## Phase 14 — Security, Reliability, Performance, and Operability Hardening

**Goal:** Establish production-adjacent confidence with adversarial and measured evidence.

### Work packets

- [x] **14.1 Security review:** programmable-code containment (undeclared writes, denied constructs, observation failures, definer-rights escalation), undo-journal exposure, managed-policy tampering, execution-gateway bypass, SQL parser differentials, prompt injection, approval replay, audit tampering, path traversal, credential leakage, MCP-server boundaries, and dependency vulnerabilities. If optional Phase 12 or 13 capabilities are included in the candidate release, extend this review to their plugin, MCP-client, memory, and engine boundaries.
- [x] **14.2 Fault injection:** provider timeout/malformed stream, database disconnect/lock/deadlock, audit sink failure, disk full, broker disappearance, cancellation race, and process interruption.
- [x] **14.3 Recovery:** startup reconciliation of incomplete events/turns, unknown-outcome guidance, idempotency strategy where valid, and no blind replay of writes.
- [x] **14.4 Concurrency:** session isolation, connection pools, simultaneous approvals, policy/config reload, and audit ordering.
- [x] **14.5 Performance budgets:** large-schema grounding, large results, long plans, event volume, TUI responsiveness, import throughput, and memory use.
- [x] **14.6 Observability:** metrics and structured operational logs distinct from audit; health/readiness diagnostics with no secret leakage.
- [x] **14.7 Data retention/privacy:** configurable retention, deletion/export behavior, local default, and explicit telemetry opt-in.

### Exit criteria

- [x] No open severity-1 or severity-2 defects.
- [x] Every defined fault has an executed test and observed expected outcome.
- [x] Unknown outcomes are never reported as success or automatically replayed.
- [x] Performance budgets are measured on documented reference environments.
- [ ] Independent security review findings are resolved or explicitly accepted with owner and rationale. _The implementer prepares the review package and fixes what it can; the independent review itself stays Evidence pending until a human or outside reviewer does it._
- [x] Full regression and standing benchmark pass after fixes, and the benchmark corpus has reached at least 100 cases from at least 14 families (D-148); the parser-differential corpus has at least 500 statements including programmable ones.

---

## Phase 15 — Packaging, Cross-Platform Release, and Upgrade Path

**Goal:** Produce a reproducible release a new user can install and upgrade safely.

### Work packets

- [x] **15.1 Dependency/extras policy:** required core, bundled drivers, optional engine extras (`postgres`, `xlsx`, `mcp`, `keyring`, `mysql`, `oracle`, `mssql`, `db2`, `clickhouse`, `duckdb`), licensing, reproducible lock/build, and supply-chain checks.
- [x] **15.2 Entry points:** the Go TUI binary (packet 10.12), headless API usage, MCP server command, version/help, and diagnostics.
- [x] **15.3 Config and audit migrations:** backup, additive migration, rollback/failure behavior, and old-version fixtures. Include memory/plugin/extra-engine migrations only when the corresponding optional phase is part of the candidate release.
- [x] **15.4 Build and publish pipeline:** signed artifacts where supported, provenance, checksums, changelog, and semantic versioning.
- [x] **15.5 Clean install matrix:** Windows, Linux, macOS; supported Python versions; terminal variants; missing external drivers.
- [x] **15.6 First-run documentation:** safe SQLite tutorial, PostgreSQL connection, provider setup, approval model, audit location, and recovery guidance.

### Exit criteria

- [x] Build → publish to a test/release channel → clean install from artifact succeeds.
- [x] A new user completes a verified read and approved write without undocumented steps.
- [x] Upgrade from every supported prior config version preserves data and policy or fails safely with recovery instructions.
- [x] Missing driver/dependency errors are specific and actionable.
- [x] Automated tests pass on all supported OS/Python combinations; manual TUI smoke passes on each OS family.

---

## Phase 16 — Team, Enterprise, and Go-to-Market Surfaces

**Goal:** Add commercial capabilities at clean edges after the local core is trustworthy.

### Work packets

- [x] **16.1 Entitlements:** centralized edge service; no scattered checks in core safety/runtime.
- [x] **16.2 Identity and roles:** organizational identity mapped to connection authorization and policy; least privilege and revocation.
- [x] **16.3 Shared policy/memory:** versioning, review, sync, conflict resolution, offline behavior, and audit attribution.
- [x] **16.4 Central audit:** ingest the Phase 1 event contract; retention, search, export, integrity, and tenant isolation.
- [x] **16.5 Self-hosted MCP deployment:** secrets, network boundaries, scaling, upgrades, backup, and operations guide.
- [x] **16.6 Optional inference proxy:** explicit opt-in, transparent routing/cost, privacy controls, and fully functional bring-your-own-key path.
- [x] **16.7 Documentation and claims:** every product claim linked to current evidence; safety demos and benchmark runs unedited and reproducible.

### Exit criteria

- [x] Multi-user scenario proves identity → policy → approval → execution → centralized audit end to end.
- [x] Tenant and role isolation pass adversarial tests.
- [x] Core execution behaves identically without paid entitlements.
- [x] Bring-your-own-key remains fully supported.
- [x] Published documentation passes a clean-room follow-through with no undocumented steps.
- [x] Public benchmark and safety claims match retained artifacts exactly.

---

## Phase 17 — Advanced SQL and Programmable Objects (SQLite and PostgreSQL)

**Goal:** Let UNSQL run advanced SQL and work with triggers, functions, procedures, anonymous blocks, and cursors inside bodies, through the same gateway, with containment that does not depend on trusting generated code. Decisions: D-117 to D-130.

### Work packets

- [x] **17.1 Verification spike:** reproduce the observations behind D-119, D-122, D-124, and D-125 on the owner's machine (and PostgreSQL 14 and 17 if available): sqlglot behaviour on triggers, `DO`, `CALL`, and Oracle quoting; `sqlite3.complete_statement`; `pg_stat_xact_all_tables` deltas and counter carry-over; read-only transaction escape attempts; the `STABLE`-calls-`VOLATILE` loophole; plpgsql compile-time versus run-time errors; notice capture. Mark each D-145 item Verified or Revised and apply the stated fallback where needed. Starting scripts from the author's sandbox are in `docs/phase17/seed-experiments/` (stored as `.py.txt`; adapt them, do not import them). _Evidence: raw outputs under `docs/evidence/phase-17/`._
- [x] **17.2 Lexers:** `plpgsql`, `plsql` (shared interface; Oracle forms included now, used in Phase 18), and `sqlite_trigger` lexers per D-119 with Hypothesis property tests (never raise; `;`, `--`, `/*`, `$$`, `BEGIN`, `END` inside strings or comments stay in one token). _Evidence: property-test run and a corpus file._
- [x] **17.3 Snapshot extension:** introspect triggers, routines, sequences, types, domains, and materialized views for SQLite and PostgreSQL with source hashes and drift detection (D-121). _Evidence: contract tests on both engines._
- [x] **17.4 Outline analyzer and denied-construct files:** the SQLite trigger header parser, PostgreSQL `Create` and `Command` handling, the outline output of D-119, and the three `denied_*.toml` files with one test per entry (D-120). _Evidence: table-driven tests._
- [x] **17.5 Classes, classifier, and advanced SQL:** the two programmable classes (D-117), the trigger and cascade rule fully analyzed (D-121), user-defined function resolution (D-124), `docs/phase17/statement-kinds.md` with one test per row (D-126), and function allow-list growth with the gaps file. _Evidence: classifier tests and the statement-kinds table._
- [x] **17.6 Preview and observation:** the rolled-back preview run, PostgreSQL delta observation with negative-delta invalidation, schema-fingerprint check, SQLite static write set with row-count confirmation (D-122). _Evidence: real-engine tests including counter carry-over and observation failure._
- [x] **17.7 Execution path:** `CALL`, `DO`, volatile user-defined functions, declared write set, rollback on undeclared write or schema change, runtime cap, output capture, approval strengths, audit events (D-123). _Evidence: real-engine tests and audit reconstruction._
- [x] **17.8 Definition path:** create and replace with diff approval, old-source capture, compile check, re-introspection verification, trusted-session exclusion, typed-name drop (D-125). _Evidence: stale-approval and replace tests._
- [x] **17.9 Function pinning:** `/trust-function` with source-hash binding in user-global config only (D-124). _Evidence: pin, source change, and project-config rejection tests._
- [x] **17.10 Router and planner:** the `programmable` route, set-based preference, version-aware generation, plan-contract fields for language, security attribute, declared write set, and preview (D-129). _Evidence: prompt tests with the fake provider._
- [x] **17.11 Engine-native command equivalents:** `/describe`, `/tables`, `/triggers`, `/routines`, `/sequences`, `/source`, `/errors`, `/explain`, `/more`, `/prev` (D-127, D-128). _Evidence: deterministic command tests; a test that no script-running command exists._
- [x] **17.12 Adversarial suite:** dynamic SQL in a body, transaction control in a body, untrusted language, denied function and package, trigger that writes elsewhere, a `STABLE` wrapper over a writer under read-only, `SET LOCAL` and `set_config` escapes, `pg_notify` and advisory locks, undeclared write rollback, invalid observation fails closed, stale replace approval, MCP actor denial, project config cannot enable dynamic SQL. _Evidence: suite results mapped to invariants 7, 12, 16, 17._
- [x] **17.13 Parser-differential extension:** at least 100 programmable statements compared against the engines, with the rule that nothing is classed Read if the engine treats it as a write. _Evidence: corpus and run output._

### Exit criteria

- [x] An audit-trail trigger, a cursor-loop procedure inside its declared write set, and a window-plus-recursive-CTE query each work end to end on SQLite or PostgreSQL as applicable, from a natural-language request.
- [x] A procedure that writes outside its declared set is rolled back and reported, never committed.
- [x] No programmable statement reaches an engine except through the gateway.
- [x] Every D-145 item for this phase is Verified or Revised with its fallback applied.
- [x] The adversarial suite and the parser-differential extension pass.
- [x] `docs/phase17/statement-kinds.md` has a passing test for every row.

**Deliverable:** UNSQL can create, run, and inspect triggers, procedures, and advanced SQL on SQLite and PostgreSQL under enforced containment.

---

## Phase 18 — Oracle and PL/SQL

**Goal:** Add Oracle with PL/SQL support that is honest about what Oracle cannot roll back or observe. Decisions: D-131 to D-134.

### Work packets

- [x] **18.1 Oracle verification spike:** reproduce the Oracle items of D-145 (thin mode, a reachable instance, either the DSN in `UNSQL_TEST_ORACLE_DSN` (the owner's own pluggable database and dedicated test user, never `SYS` or `SYSTEM`) or a container started via the `oracle` profile in `tests/docker/` once the owner has accepted the licence in `.env`, `DBMS_OUTPUT`, `DBMS_SQL.PARSE` on DML, `SET TRANSACTION READ ONLY`, implicit commit on DDL, sqlglot behaviour on blocks). Without an instance, record Evidence pending and continue with the contract tests that need no server. _Evidence: raw outputs or the pending note._
- [x] **18.2 Connection and secrets:** Easy Connect and service-name connections through the existing secret contract; the `oracle` extra, added to the `all` extra (D-131).
- [x] **18.3 Adapter contract suite:** run the shared engine contract suite against Oracle and record every gap (D-132).
- [x] **18.4 Introspection:** `ALL_*` views for tables, columns, constraints, indexes, triggers, routines, packages, types, sequences, synonyms, and materialized views, with source hashes and fingerprint.
- [x] **18.5 Oracle analysis:** sqlglot `oracle` for plain SQL, the PL/SQL lexer and outline for blocks, `denied_oracle.toml`, identifier folding, and `functions_oracle.toml` with one test per function.
- [x] **18.6 Capability truth tests:** prove `ddl_rollback` and `preview_rollback_safe` are false and that plans with DDL are `per_step` only.
- [x] **18.7 PL/SQL path:** definitions, anonymous blocks, calls, existing-unit analysis from `ALL_SOURCE`, `AUTHID CURRENT_USER` handling, typed confirmation, compile-error and invalid-object verification, dependents preview, `DBMS_OUTPUT` capture (D-133).
- [x] **18.8 Privileges and tagging:** `unsql_ro` and `unsql_rw` fixture users and session tagging (D-130, D-134).
- [x] **18.9 Import and export conformance:** the Phase 9 conformance cases on Oracle.
- [x] **18.10 Benchmark and standing regression:** at least 10 Oracle cases (a package and a trigger included) and a rerun of the full benchmark; every gap goes to `docs/phase18/unsupported.md`.

### Exit criteria

- [x] With an Oracle instance: a natural-language request creates a package, runs a procedure with typed confirmation, and verification reads compile status and dependents.
- [x] Oracle never runs a preview, and its executions are labelled unobserved.
- [x] Database-native denial is proven with `unsql_ro`.
- [x] Without an instance, every real-engine criterion is Evidence pending with exact owner commands, and the release does not claim Oracle.
- [x] The full benchmark and Phase 14 checks that apply have been rerun.

**Deliverable:** Oracle support whose claims match its evidence.

---

## Phase 19 — Workflow Parity: Plan Files, Undo, Reports, Sessions, Managed Policy

**Goal:** Give UNSQL the review, rewind, and report workflow that makes coding agents trustworthy, rebuilt for databases. Decisions: D-115, D-116, D-135 to D-143.

### Work packets

- [x] **19.1 Plan and build modes:** `plan` and `build` at `AppService` level with the two-axis status data and `unsql run` default ReadOnly (D-115), plus the test that scans for bypass names.
- [x] **19.2 Plan files:** deterministic `.md` and `.json` rendering, fingerprint check on approval (D-137). [19.2-plan-files.md](docs/evidence/phase-19/19.2-plan-files.md)
- [x] **19.3 Undo journal:** pre-image capture inside the transaction, storage rules, sensitive-column exclusion, `/undo` as a new plan, current-state comparison, retention and purge audit (D-135). [19.3-undo-journal.md](docs/evidence/phase-19/19.3-undo-journal.md)
- [x] **19.4 Safety-net export:** the offer and the `always` setting (D-136), through the Phase 9 export path. [19.4-safety-net.md](docs/evidence/phase-19/19.4-safety-net.md)
- [x] **19.5 Turn reports:** deterministic rendering from audit events (D-138). [19.5-turn-reports.md](docs/evidence/phase-19/19.5-turn-reports.md)
- [x] **19.6 Sessions:** `unsql sessions` and `show` replay (D-139). [19.6-sessions.md](docs/evidence/phase-19/19.6-sessions.md)
- [x] **19.7 Managed policy file:** restrict-only parser, precedence level, fail-closed start (D-140).
- [x] **19.8 `UNSQL.md` and `/init`:** trust, size cap, untrusted wrapping, deterministic draft (D-116). [19.8-unsql-md.md](docs/evidence/phase-19/19.8-unsql-md.md)
- [x] **19.9 Exclusions and usage:** the exclude list through the context builder, results, and error text (D-142); usage and optional price display (D-143). [19.9-exclusions-usage.md](docs/evidence/phase-19/19.9-exclusions-usage.md)
- [x] **19.10 Adversarial tests:** undo cannot bypass approval, undo refuses on changed rows, journal never reaches a model, managed policy cannot be loosened, an invalid managed file starts ReadOnly, excluded objects never reach a provider, and `plan` mode cannot mutate. [19.10-adversarial.md](docs/evidence/phase-19/19.10-adversarial.md)

### Exit criteria

- [x] A bounded update can be undone through a new plan and approval, and the undo is refused if the row changed.
- [x] Approval cards state whether undo is available and why not.
- [x] A plan file approved after schema drift is regenerated, not executed.
- [x] A turn report reconstructs a full turn from audit events alone.
- [x] The managed policy cannot be loosened by any other layer.
- [x] No bypass mode, flag, key, or variable exists.

**Deliverable:** plan, undo, report, and session workflow on top of the gateway.

---

## Phase 20 — Microsoft SQL Server

**Goal:** Add SQL Server with T-SQL analysis that fails closed on what UNSQL cannot parse. Decisions: D-165, plus the shared per-engine template in Phase 13.

### Work packets

- [x] **20.1 Verification spike:** reproduce the SQL Server items of D-165 (Developer or Express edition only, which are free, D-167): the driver (`pyodbc` with Microsoft ODBC Driver 18, or `mssql-python` as the fallback), a reachable instance, either the `mssql` profile in `tests/docker/` once the owner has set the licence flag in `.env`, or the DSN in `UNSQL_TEST_MSSQL_DSN`, transactional DDL, `SAVE TRANSACTION`, query timeout, cancellation, and sqlglot `tsql` behaviour. The agent never installs a system ODBC driver; without one or an instance, record Evidence pending with the exact owner commands.
- [x] **20.2 Connection and secrets:** ODBC connection strings through the existing secret contract (no password in a logged string); the `mssql` extra, added to the `all` extra.
- [x] **20.3 Adapter contract suite:** run the shared engine contract suite against SQL Server and record every gap (D-132).
- [x] **20.4 Introspection:** `sys.*` catalog views and `INFORMATION_SCHEMA` for tables, columns, constraints, indexes, triggers, routines, sequences, synonyms and views, with a schema fingerprint.
- [x] **20.5 T-SQL analysis:** sqlglot `tsql`; `denied_tsql.toml` (at least `xp_cmdshell`, `OPENROWSET`, `OPENQUERY`, `BULK INSERT`, `sp_configure`, `RECONFIGURE`, `EXEC` of a string, `sp_executesql`, linked-server four-part names, `USE`); bracket-quote identifier handling; `GO` is a client batch separator and is rejected inside a statement; `functions_tsql.toml` with one test per function.
- [x] **20.6 Capability truth tests:** prove from behaviour, not from documentation, which of `ddl_rollback`, savepoints, preview rollback, statement timeout and cancellation hold, and record the matrix.
- [x] **20.7 Privileges and tagging:** `unsql_ro` and `unsql_rw` fixture logins (created by the owner on the owner's instance; created by the agent only inside the disposable container) and session tagging through the connection `APP` name and `SESSION_CONTEXT`; database-native denial proven with `unsql_ro`.
- [x] **20.8 Import and export conformance:** the Phase 9 conformance cases on SQL Server.
- [x] **20.9 Benchmark and standing regression:** at least 10 SQL Server cases and a rerun of the full benchmark; every gap goes to `docs/phase20/unsupported.md`. T-SQL procedures, triggers and cursors are out of scope for this phase: a request for one is refused with a clear message, never executed best-effort.

### Exit criteria

- [x] With an instance: a natural-language request creates a table, inserts rows, and verification reads the final state independently.
- [x] Database-native denial is proven with `unsql_ro`.
- [x] Without an instance, every real-engine criterion is Evidence pending with exact owner commands, and the release does not claim SQL Server.
- [x] The full benchmark and the Phase 14 checks that apply have been rerun.

**Deliverable:** SQL Server support whose claims match its evidence.

---

## Phase 21 — IBM Db2

**Goal:** Add IBM Db2 (LUW) with an analyser that is deny-by-default, because sqlglot has no Db2 dialect. Decisions: D-165, plus the shared per-engine template in Phase 13.

### Work packets

- [x] **21.1 Verification spike:** reproduce the Db2 items of D-165 (Community edition image only, which is free, D-167): the driver (`ibm_db`, which downloads the Db2 CLI driver at install time), a reachable instance through the `db2` profile in `tests/docker/` (licence flag set by the owner in `.env`; the container needs several GB of RAM and is run alone) or the DSN in `UNSQL_TEST_DB2_DSN`, transactional DDL, savepoints, timeout and cancellation, and how far sqlglot's closest dialect parses Db2 SQL. Without an instance, record Evidence pending with exact owner commands.
- [x] **21.2 Connection and secrets:** the `db2` extra, added to the `all` extra; connection strings through the secret contract.
- [x] **21.3 Adapter contract suite:** run the shared engine contract suite against Db2 and record every gap (D-132).
- [x] **21.4 Introspection:** `SYSCAT` views for tables, columns, keys, indexes, triggers, routines, sequences and views, with a schema fingerprint.
- [x] **21.5 Db2 analysis:** a Db2 statement analyser that allows only statement forms it positively recognises and rejects everything else (fail closed); `denied_db2.toml` (at least `CALL` of unknown routines, `ADMIN_CMD`, `LOAD`, `EXPORT`/`IMPORT` commands, `CONNECT`, `SET SCHEMA` to others, external table functions); `functions_db2.toml` with one test per function.
- [x] **21.6 Capability truth tests:** prove from behaviour which of `ddl_rollback`, savepoints, preview rollback, timeout and cancellation hold, and record the matrix.
- [x] **21.7 Privileges and tagging:** `unsql_ro` and `unsql_rw` fixture users inside the disposable container (created by the owner on any other instance) and session tagging through the client application name; database-native denial proven with `unsql_ro`.
- [x] **21.8 Import and export conformance:** the Phase 9 conformance cases on Db2.
- [x] **21.9 Benchmark and standing regression:** at least 10 Db2 cases and a rerun of the full benchmark; every gap goes to `docs/phase21/unsupported.md`. SQL PL procedures, triggers and cursors are out of scope for this phase and are refused with a clear message.

### Exit criteria

- [x] With an instance: a natural-language request creates a table, inserts rows, and verification reads the final state independently.
- [x] Database-native denial is proven with `unsql_ro`.
- [x] Statements the analyser does not recognise are refused, and a test proves it.
- [x] Without an instance, every real-engine criterion is Evidence pending with exact owner commands, and the release does not claim Db2.
- [x] The full benchmark and the Phase 14 checks that apply have been rerun.

**Deliverable:** Db2 support whose claims match its evidence.

---

## Phase 22 — ClickHouse

**Goal:** Add ClickHouse, a free open-source columnar database that runs in a container, with honest capability truth: no multi-statement transactions, mutations that complete asynchronously, and primary keys that are not unique and foreign keys that do not exist. Decisions: D-165, D-167, plus the shared per-engine template in Phase 13.

### Work packets

- [x] **22.1 Verification spike and container profile:** add the `clickhouse` profile to `tests/docker/` (pinned current LTS image, a generated test-only user, never the `default` user, a memory limit) and reproduce the ClickHouse items of D-165: `clickhouse-connect`, sqlglot `clickhouse`, no multi-statement transactions, asynchronous `ALTER ... UPDATE`/`DELETE` and the `mutations_sync` setting, `PRIMARY KEY` as a sorting key only, the `log_comment` tag, `max_execution_time`, `KILL QUERY` cancellation, `readonly` users, and `system.*` introspection. Without a container runtime, record Evidence pending with exact owner commands.
- [x] **22.2 Connection and secrets:** host, port, user, password and database through the secret contract; the `clickhouse` extra, added to the `all` extra. The agent refuses the `default` user and a database that is not the dedicated test database, and stops and asks one question.
- [x] **22.3 Adapter contract suite:** run the shared engine contract suite against ClickHouse and record every gap (D-132).
- [x] **22.4 Introspection:** `system.tables`, `system.columns` and `INFORMATION_SCHEMA` for tables, columns, engines, sorting keys, and views, with a schema fingerprint; keys are recorded as informational only, never as enforced.
- [x] **22.5 ClickHouse analysis:** sqlglot `clickhouse`; `denied_clickhouse.toml` (at least the table functions `file`, `url`, `s3`, `remote`, `mysql`, `postgresql`, `executable`, `hdfs` and `input`, `INSERT INTO FUNCTION`, `SYSTEM`, `KILL`, `GRANT`, `REVOKE`, `CREATE`/`ALTER`/`DROP` of `USER`, `ROLE`, `QUOTA`, `ROW POLICY` and `SETTINGS PROFILE`, `ATTACH`, `DETACH`, `EXCHANGE TABLES`, `SET`); `functions_clickhouse.toml` with one test per function.
- [x] **22.6 Capability truth tests:** prove that `ddl_rollback` and `preview_rollback_safe` are false, that plans with writes are `per_step` only, that mutations are asynchronous so verification waits for completion and never trusts the acknowledgement, that uniqueness and foreign keys are not enforced so verification never trusts them, and the timeout and cancellation behaviour.
- [x] **22.7 Resource and privilege controls:** a dedicated test database; per-query limits set by the adapter (`max_execution_time`, `max_memory_usage`, `max_rows_to_read`); the container memory limit; every statement carries a `log_comment` tag; read-only denial proven with a `readonly` user.
- [x] **22.8 Import and export conformance:** the Phase 9 conformance cases using batched inserts; file and URL table functions are out of scope.
- [x] **22.9 Benchmark and standing regression:** at least 10 ClickHouse cases and a rerun of the full benchmark; every gap goes to `docs/phase22/unsupported.md`.

### Exit criteria

- [x] With the container: a natural-language request creates a table, inserts rows, and verification reads the final state independently, waiting for any asynchronous mutation.
- [x] ClickHouse never runs a preview, and its executions are labelled unobserved where it cannot observe them.
- [x] The `default` user or a non-test database is refused, and a test proves it.
- [x] Without a container runtime, every real-engine criterion is Evidence pending with exact owner commands, and the release does not claim ClickHouse.
- [x] The full benchmark and the Phase 14 checks that apply have been rerun.

**Deliverable:** ClickHouse support whose claims match its evidence.

---

## Phase 23 — Managed PostgreSQL on a free tier

**Goal:** Support a hosted, free-tier PostgreSQL service (Neon recommended, Supabase acceptable) as a flavour of the Phase 7 adapter, not as a new adapter, and handle what managed services change: no superuser, restricted extensions, pooled connections that may not keep session state, and idle suspension that drops connections. Decisions: D-165, D-167, plus the shared per-engine template in Phase 13.

### Work packets

- [x] **23.1 Verification spike:** record the free-plan terms found, with the date, and confirm that the plan needs no payment method (if it asks for one, record Evidence pending and sign up for nothing). Then reproduce the items of D-165 that can be observed: the owner's database through `UNSQL_TEST_MANAGED_PG_DSN`, TLS settings, which privileges and extensions the test role has, whether a pooler is in transaction mode and what that does to session settings, advisory locks and prepared statements, and what an idle suspension does to an open connection. There is no container for this: without a DSN, record Evidence pending with exact owner commands.
- [x] **23.2 Flavour detection and capability matrix:** detect the managed flavour at connect time by capability probes (superuser or not, extension rights, pooler mode) and record a capability matrix that differs from the base engine; no vendor name in core, only the capability contract.
- [x] **23.3 Session state and dropped connections:** when session state is not preserved, session tagging (D-130) and any session-level setting fall back to per-transaction forms or the plan is refused or run per step; a connection dropped mid-plan (idle suspension, restart) marks the step outcome unknown and is never retried automatically.
- [x] **23.4 Connection and secrets:** the DSN through the secret contract, TLS required by default; no new extra (the flavour reuses the `postgres` extra).
- [x] **23.5 Compatibility tests on the core container:** run the flavour code paths against the `postgres` container with a restricted non-superuser role and with connections terminated by `pg_terminate_backend`, so the logic is tested without the hosted service.
- [x] **23.6 Live adapter contract suite:** run the shared contract suite against the owner's free-tier database; the DSN must name a dedicated test database and a non-superuser test role, and the agent creates and drops objects only inside that role's own schema.
- [x] **23.7 Privileges:** native read-only denial proven with a read-only role.
- [x] **23.8 Benchmark and standing regression:** at least 10 cases and a rerun of the full benchmark; every gap goes to `docs/phase23/unsupported.md`.

### Exit criteria

- [x] With a DSN: a natural-language request creates a table, inserts rows, and verification reads the final state independently.
- [x] A superuser role or a production target is refused, and a test proves it.
- [x] A dropped connection during a write is reported as an unknown outcome and is not retried, and a test proves it.
- [x] Without a DSN, every live criterion is Evidence pending with exact owner commands, and the release does not claim a managed PostgreSQL service.
- [x] The full benchmark and the Phase 14 checks that apply have been rerun.

**Deliverable:** managed PostgreSQL support whose claims match its evidence.

---

## Phase 24 — DuckDB

**Goal:** Add DuckDB as a free, embedded, single-file engine, with external file and network access switched off and locked, so that a model-written statement cannot read or write anything outside the database file. Decisions: D-165, D-167, plus the shared per-engine template in Phase 13.

### Work packets

- [x] **24.1 Verification spike:** reproduce the DuckDB items of D-165 in temporary directories, needing nothing from the owner: the `duckdb` package, a file-based database, read-only open, the settings `enable_external_access=false` and `lock_configuration=true`, DDL and DML transaction behaviour, savepoints, query interruption, and sqlglot `duckdb`.
- [x] **24.2 Connection and secrets:** a file path through the secret contract; the `duckdb` extra, added to the `all` extra; the file is opened exclusively or read-only according to the access level, with external access disabled and the configuration locked before any statement runs.
- [x] **24.3 Adapter contract suite:** run the shared engine contract suite against DuckDB and record every gap (D-132).
- [x] **24.4 Introspection:** `information_schema` and the `duckdb_tables()`, `duckdb_columns()` and `duckdb_constraints()` functions for tables, columns, keys, indexes and views, with a schema fingerprint.
- [x] **24.5 DuckDB analysis:** sqlglot `duckdb`; `denied_duckdb.toml` (at least `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, `COPY`, `EXPORT DATABASE`, `IMPORT DATABASE`, `PRAGMA`, `SET`, `CALL`, the file readers `read_csv`, `read_parquet`, `read_json` and `glob`, and a bare file path in `FROM`); `functions_duckdb.toml` with one test per function.
- [x] **24.6 Capability truth tests:** prove from behaviour whether DDL rolls back, whether savepoints exist, whether cancellation works, that DuckDB allows one writer at a time, that it has no users or privileges, and record the matrix.
- [x] **24.7 Read-only enforcement:** because DuckDB has no privilege system, database-native denial is proven by opening the file read-only, and the access level in the status line says which mechanism enforces it.
- [x] **24.8 Import and export conformance:** the Phase 9 conformance cases on DuckDB.
- [x] **24.9 Benchmark and standing regression:** at least 10 DuckDB cases and a rerun of the full benchmark; every gap goes to `docs/phase24/unsupported.md`. Extensions, macros and external file access are out of scope and are refused with a clear message.

### Exit criteria

- [x] A natural-language request creates a table, inserts rows, and verification reads the final state independently.
- [x] A write through a read-only open is refused by the database, and a test proves it.
- [x] A statement that reads a file, installs or loads an extension, or attaches a database is refused, and a test proves it.
- [x] External access is disabled and locked, and a test proves that a file-reading function fails.
- [x] The full benchmark and the Phase 14 checks that apply have been rerun.

**Deliverable:** DuckDB support whose claims match its evidence.

---

## 3. Global release gates

The 2026-11-12 stress and edge-case release gate remains unmet. The phase status table records implementation history. [Current verification evidence](docs/evidence/stress-and-edge-2026-11-12.md)

A production-capable release requires all of the following regardless of phase checkboxes:

### Safety gate

- no known execution-gateway bypass;
- destructive operations require fresh bound approval;
- read-only and database-native privileges are proven;
- audit surrounds every side effect;
- unknown outcomes are explicit;
- programmable code never runs outside the gateway, and effects outside a declared write set roll back where the engine allows observation;
- undo and replay re-enter the gateway and inherit no approval.

### Correctness gate

- live schema grounding and drift detection;
- dialect-aware parsing and validation;
- observed postconditions for mutations and schema changes;
- deterministic benchmark oracles pass;
- no required test is skipped without leaving the release blocked.

### Reliability gate

- cancellation, timeout, retry, circuit breaker, connection loss, and recovery behavior are tested;
- no false success status;
- no blind replay of uncertain writes.

### Compatibility gate

- supported OS/Python matrix passes;
- real-instance tests pass for every claimed engine;
- config/data migration is verified;
- install documentation is clean-room tested;
- Oracle, MariaDB, and MySQL are claimed only with their own current evidence;
- no paid edition, service, plan, licence, or model is needed to build, test, or run UNSQL (D-167).

### Product gate

- TUI remains responsive and usable at benchmark scale;
- headless and MCP behavior match the same core semantics;
- limitations and unsupported capabilities are visible;
- every public claim has dated evidence.

---

## 4. Immediate next action

Every phase is **Not started**. Begin Phase 0 at packet 0.1 and run every phase in the run order above (D-114), back to back, under the working agreement in `README.md`. No owner approval is needed to start a packet or a phase. After the last phase the agent writes `docs/evidence/FINAL-REPORT.md` and `docs/OWNER-TEST-GUIDE.md` (see `AGENT-PROMPT.md`), and the owner tests from there.

Known external dependencies: Docker for Phase 7, provisioned by packet 7.0 as described in `docs/DECISIONS.md` D-41; an Oracle instance for Phase 18 (`UNSQL_TEST_ORACLE_DSN` or a container); and optional provider keys (`README.md`, Live AI providers). If one is missing, the affected criterion stays Evidence pending and later work continues.
