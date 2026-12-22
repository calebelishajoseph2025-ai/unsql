# UNSQL — Product and Architecture Contract

This document is the implementation constitution for UNSQL. Read it before changing architecture or writing a phase plan. `ROADMAP.md` controls build order; this document controls required behavior and invariants.

This is a greenfield contract. No prior implementation exists; this document and `ROADMAP.md` are the sole sources of truth.

---

## 1. Product definition

UNSQL is a terminal-first natural-language control layer for relational databases. It helps a human or an external agent understand a database, plan operations, generate dialect-aware SQL, execute approved actions, and verify results.

The model is a proposal engine, not an authority. Only deterministic application code may decide whether a statement is valid, permitted, and executable.

### 1.1 Users

- engineers and DBAs who want faster database work without surrendering control;
- analysts and operators who understand the domain better than SQL syntax;
- teams that require inspectable permissions and audit evidence;
- external agents that need a constrained database tool instead of raw credentials.

### 1.2 Core value

UNSQL competes on trustworthy execution, not merely SQL generation:

- live schema grounding;
- deterministic statement analysis and policy enforcement;
- explicit approvals and database-native privilege boundaries;
- dialect correctness with honest capability reporting;
- verifiable execution and append-only audit;
- one UI-independent core usable by TUI, scripts, tests, and MCP.

---

## 2. Non-negotiable invariants

These invariants apply to every interface and phase.

1. **The model never executes.** Model output is untrusted data.
2. **There is one execution gateway.** All database actions from natural language, repair, import, TUI, MCP, hooks, or plugins cross the same parser, validator, policy, approval, execution, verification, and audit boundary.
3. **Safety exists before AI writes execute.** No phase may run AI-generated mutations before deterministic policy and audit are wired.
4. **Fail closed.** Unknown statement kinds, unparseable SQL, unresolved targets, missing policy context, invalid structured output, and unavailable approval all block execution.
5. **Live grounding.** Database-affecting planning uses a current schema snapshot. Execution detects relevant schema drift and revalidates before touching the database.
6. **Policy is deterministic.** A model may explain risk but cannot lower a risk class, grant permission, or override a deny.
7. **Destructive operations always require fresh explicit approval.** They cannot be permanently or session-wide auto-approved.
8. **Database privileges are the final boundary.** Client policy supplements least-privilege credentials; it never claims to replace them.
9. **Capabilities are explicit.** Unsupported transactions, DDL rollback, savepoints, dry runs, cancellation, RLS visibility, and other engine features are reported, never assumed.
10. **Audit precedes side effects.** An intent/decision event is durably recorded before execution, and the outcome is recorded afterward. Credentials and sensitive values are redacted.
11. **Verification uses observed state.** Success means postconditions or database state were checked, not that an API returned without throwing.
12. **Retries remain gated.** Repaired or regenerated SQL starts again at parsing and policy; it inherits no approval unless the approved action fingerprint is unchanged and policy explicitly permits reuse.
13. **Cancellation is bounded and honest.** UNSQL distinguishes “cancel requested,” “driver cancellation confirmed,” and “operation outcome unknown.”
14. **No hidden fallback.** UNSQL never silently switches provider, connection, database, model, transaction mode, or permission mode.
15. **No secrets in prompts or logs by default.** Credentials, connection secrets, and configured sensitive columns are excluded or redacted.
16. **Analysis of procedural code is advisory and deny-only.** Triggers, procedures, functions, packages, and blocks are analyzed to add findings that deny or escalate, never to prove safety. Containment comes from engine privileges, transactions, observation of effects, and approval.
17. **Compensating actions are new actions.** Undo, repair, replay, and resume re-enter the gateway and inherit no approval.

A feature that violates an invariant is incomplete even if its happy-path tests pass.

---

## 3. Scope and release slices

### 3.1 First production-capable slice

- SQLite and PostgreSQL;
- headless application service and full-screen TUI;
- reads, scoped writes, schema changes, and destructive changes with appropriate approval;
- single-step and multi-step plans;
- deterministic statement analysis, policy, audit, verification, and bounded repair;
- CSV/XLSX import and safe CSV/JSON export;
- provider-neutral bring-your-own-key integration;
- MCP server mode over the same application service;
- advanced SQL (windows, recursive CTEs, upserts, materialized views) and programmable objects on SQLite and PostgreSQL: triggers, PL/pgSQL functions and procedures, anonymous blocks, and cursors inside bodies, under §7.3;
- Oracle with PL/SQL, claimed only when its phase gate has current evidence;
- MariaDB, MySQL, SQL Server, IBM Db2, ClickHouse, a free-tier managed PostgreSQL service and DuckDB, each claimed only when its own phase gate has current evidence;
- plan files, an undo journal for bounded writes, deterministic turn reports, and a restrict-only managed policy file (§12.4).

### 3.2 Optional expansion slices, not required for the first production-capable release

- engines beyond the ten supported ones;
- MCP client mode;
- memory and extensibility;
- team and enterprise features.

### 3.3 Non-goals

- autonomous production administration without approvals or least privilege;
- replacing native backup, migration, access-control, or disaster-recovery systems;
- guaranteeing rollback semantics an engine does not provide;
- supporting arbitrary model output formats by executing best-effort SQL extraction;
- optimizing the architecture around one provider or benchmark prompt.

---

## 4. Layered architecture and dependency rules

### 4.1 Layers

1. **Domain contracts** — immutable IDs, schemas, plans, statements, policies, events, results, and typed errors.
2. **Infrastructure adapters** — databases, providers, audit sinks, filesystem, terminal, and MCP transports.
3. **Deterministic safety services** — SQL parsing, resource extraction, validation, risk, policy, approvals, redaction, export/import path rules.
4. **Application runtime** — turn state machine, orchestration, cancellation, repair, and postcondition verification.
5. **Interfaces** — TUI, headless API, MCP, and future extensions.

### 4.2 Dependency direction

- Domain contracts depend on no adapter or UI.
- Safety services depend on domain contracts, not providers or UI.
- Runtime depends on contracts and service interfaces, not concrete TUI widgets.
- Interfaces call the runtime; they do not execute through engine adapters directly.
- Provider and engine implementations are replaceable adapters.

### 4.3 One execution API

The application exposes one policy-enforced execution service. A lower-level adapter method may exist for internal tests and bootstrapping, but production interfaces cannot receive or construct it directly. Dependency injection must make bypass difficult by construction, not merely discouraged by comments.

---

## 5. Canonical domain contracts

Contracts are versioned and serializable. Exact field names may evolve through entries in `docs/DECISIONS.md`, but the semantics below are required.

### 5.1 Connection context

Contains a connection ID, engine, server/database/schema identity, role identity, read-only state, policy-set ID, engine-capability snapshot, and secret references. It never contains plaintext credentials in events or model prompts.

### 5.2 Schema snapshot

Contains normalized tables, views, columns, types, nullability, defaults, primary/unique/check constraints, foreign keys, indexes, and engine-specific opaque metadata where necessary. It also contains triggers, routines (functions, procedures, packages), sequences, user types, and materialized views, each with a source hash rather than source text. It has a capture time and stable fingerprint.

### 5.3 Plan

A plan contains:

- plan ID and schema fingerprint;
- assumptions and clarification requirements;
- ordered logical steps with stable step IDs;
- explicit dependencies between steps;
- operation category and intended resources;
- natural-language purpose;
- preconditions and observable success conditions;
- whether a step consumes prior step results;
- atomicity requirement and failure policy;
- grouping metadata for UI presentation.

Plans describe logical operations, not permission decisions. A model’s proposed risk is advisory only.

### 5.4 Statement proposal

Each proposal contains the owning step ID, SQL text, parameter values separately, expected statement kind, intended resources, explanation, and expected result shape. SQL values should be parameterized whenever the engine supports it.

### 5.5 Analyzed statement

Produced only by deterministic code. It contains parsed statement kind, resolved resources, normalized fingerprint, read/write effects, scope evidence, risk class, validation findings, and parser confidence. For programmable code it also contains the language, source hash, analysis confidence (`full`, `outline`, `opaque`), outline findings, effect observability, and whether a rolled-back preview is safe. “Unknown” and `opaque` are blocking.

### 5.6 Policy decision

Contains allow/deny/ask, matched rule and scope, reason, required approval type, statement fingerprint, target resources, and decision time. It is reproducible from policy inputs.

### 5.7 Execution result

Contains database-confirmed status, returned rows or affected count, warnings, timing, transaction outcome, cancellation state, and driver metadata. “Outcome unknown” is distinct from failure.

### 5.8 Audit event

Every event has a version, event ID, correlation ID, session/turn/plan/step IDs as applicable, actor, timestamp, event type, redacted payload, a mandatory integrity link to the previous event within the same log (sequence number, previous-event hash, and event hash), and outcome.

---

## 6. Canonical turn state machine

A turn is a state machine, not a loose chain of helper calls. There is one turn machine per turn and one step machine per plan step.

Turn machine:

```text
RECEIVED
  -> ROUTED
  -> GROUNDED
  -> PLANNED
  -> PLAN_VALIDATED
  -> STEPS_IN_PROGRESS (while one or more step machines are live)
  -> TURN_SUCCEEDED | TURN_PARTIAL | TURN_FAILED | CANCELLED | OUTCOME_UNKNOWN
```

Step machine (one instance per plan step, created in STEP_READY once every step it depends on has reached STEP_SUCCEEDED):

```text
STEP_READY
  -> SQL_PROPOSED
  -> SQL_ANALYZED
  -> POLICY_DECIDED
  -> AWAITING_APPROVAL (when required)
  -> EXECUTING
  -> VERIFYING
  -> STEP_SUCCEEDED | REPAIRING | STEP_FAILED | CANCELLED | OUTCOME_UNKNOWN
```

Creating the next step instance replaces "next STEP_READY": a finished step has no outgoing transitions. The turn leaves STEPS_IN_PROGRESS only when no step instance is non-terminal and no further step can become ready. The turn's final state aggregates the step outcomes: OUTCOME_UNKNOWN if any step is OUTCOME_UNKNOWN (this always wins); otherwise CANCELLED if the turn was cancelled, even when some steps had already succeeded, in which case the per-step results still show which steps ran and which succeeded; otherwise TURN_SUCCEEDED only if every step is STEP_SUCCEEDED and verified; TURN_PARTIAL if some steps succeeded and some did not; otherwise TURN_FAILED.

Every transition emits an event. Invalid transitions are rejected.

### 6.1 Routing

Route deterministic slash commands and explicit file operations without a planning model. Educational questions may use a conversational provider but must not touch the database unless the user asks about live schema. Ambiguous database-affecting requests return clarification rather than executing an inferred mutation.

### 6.2 Grounding

Capture live schema and engine capabilities before planning. Before execution, compare the current fingerprint or relevant object versions. If relevant drift occurred, invalidate the affected proposals, analyses, policy decisions, and approvals, and return the affected step to STEP_READY to regenerate its SQL. Each regeneration is audited and counts against the step's retry budget. UNSQL does not re-plan automatically: if regeneration shows that the plan itself is stale, the step ends in STEP_FAILED with reason `schema_drift` and the user is asked to start a new plan.

### 6.3 Planning

Use a strict, versioned structured response. Validate IDs, dependencies, cycles, missing preconditions, unsupported capabilities, and plan size before SQL generation. Large plans may be grouped and generated incrementally, but the user-visible commitments and dependencies must remain complete.

### 6.4 Generation

Generate SQL per ready step, not one opaque script for the whole turn. Invalid structured output gets a bounded format-repair attempt. If it remains invalid, stop. Never execute SQL recovered by an uncontrolled “find anything that looks like SQL” fallback.

### 6.5 Analysis and policy

Parse using dialect-aware deterministic tooling. Split statements only through the parser. Extract real targets, detect dynamic SQL and transaction-control statements, classify scope, validate against live schema, then resolve policy.

If the policy decision is deny, the step ends in STEP_FAILED with reason `policy_denied`. The decision, including the winning rule and any competing deny, is always recorded. A denial is not repairable: it is never sent to the repair path, and it is never retried in order to probe the policy.

### 6.6 Execution

Execute one approved unit at a time. Bind parameters separately. Use engine capability data to choose an honest strategy:

- atomic plan transaction when requested and supported;
- savepoint per step when supported and semantically valid;
- explicit per-step commits when rollback is unavailable;
- preflight plus compensating guidance when an operation cannot be transactional.

UNSQL must show the strategy before approval for non-rollbackable changes.

### 6.7 Verification

Every plan step defines observable success conditions. Reads verify result shape; writes re-query affected state where feasible; schema changes re-introspect affected objects; deletes check dependents and absence. Verification queries are generated or selected before execution, analyzed as reads, and audited.

### 6.8 Repair

Repair receives the failing analyzed statement, exact redacted error, current schema, successful prior outputs, and remaining intent. Retry budget is per step and per turn. Each candidate re-enters the full analysis and policy path. Repairs cannot broaden scope silently.

---

## 7. SQL analysis and risk model

### 7.1 Minimum risk classes

| Risk class | Typical examples | Default |
|---|---|---|
| Read | `SELECT`, safe metadata inspection, supported `EXPLAIN` | Allow |
| Bounded write | parameterized `INSERT`; `UPDATE`/`DELETE` constrained by verified key predicates | Ask or allow by explicit policy |
| Broad write | unverified predicate, range-wide mutation, merge/upsert with broad effects | Ask |
| Structural | `CREATE`, non-destructive `ALTER`, index changes | Ask |
| Destructive structural | `DROP`, `TRUNCATE`, destructive `ALTER`, database/schema removal | Always ask fresh |
| Privileged | grants, roles, ownership, server/session configuration | Always ask fresh; deny unless explicitly enabled |
| Programmable definition | create or replace a trigger, function, procedure, package, or type | Ask; never auto-approved or batched; source and diff shown |
| Programmable execution | `CALL`, `DO`, `EXEC`, anonymous blocks, calling an unpinned user-defined function | Always ask fresh; typed confirmation when effects cannot be observed or rolled back |
| Dynamic or unknown | dynamic SQL, unsupported or untrusted languages, denied packages and functions, unsupported syntax, parser uncertainty | Deny |

Statement keywords alone are insufficient. CTEs containing writes, multi-statements, comments, nested commands, engine-specific administrative syntax, triggers, procedures, and dynamic SQL must be handled or blocked. A write whose target has triggers that may write elsewhere is not bounded.

The dynamic-or-unknown class is always denied and cannot be changed to ask by any policy rule or mode. Supporting such a statement later means adding a new, deterministic analysis class; the two programmable classes above are such classes, and everything outside them stays unknown.

### 7.2 Scope evidence

A write is “bounded” only when deterministic analysis proves the predicate constrains a primary/unique key or policy-approved finite key set. A model assertion that a write is scoped is not evidence. Estimated row count may raise risk but cannot lower it.

### 7.3 Programmable code

- Analysis confidence is `full`, `outline`, or `opaque`; `opaque` is denied. Outline analysis uses own lexers, never regular expressions over SQL text, and never lowers a class (invariant 16).
- Programmable execution declares the tables it expects to change. Where the engine allows observation, actual changes are measured inside the transaction and any change outside the declared set rolls back before commit.
- A preview run executes code inside a transaction that is always rolled back, only where the engine capability says that is honest, and its approval is never reused for the real run.
- Transaction control, dynamic SQL, untrusted languages, and network or file packages inside bodies are denied unless a decision in `docs/DECISIONS.md` defines a narrower opt-in available only from user-global configuration.
- No rule, grant, or mode can turn a programmable class into an automatic allow: execution is always approved fresh, and definitions are always asked, never batched, never covered by TrustedSession.
- Programmable classes are denied for MCP actors in the first release.
- Triggers, cascades, and other implicit effects of ordinary statements are findings shown at approval.
- Engine support is a matrix in `docs/DECISIONS.md`; an engine or language outside it is unsupported and said to be.

---

## 8. Policy and approval

### 8.1 Rule dimensions

Rules may match actor, interface, engine, connection, database, schema, object, statement kind, risk class, environment tag, and time-limited session context.

### 8.2 Precedence

1. hard invariants and database capability restrictions;
2. managed policy file (restrict-only: deny and ask rules and a minimum mode, set by an administrator);
3. explicit deny rules;
4. session restrictions;
5. connection/role rules;
6. project rules (only from a project configuration the user has explicitly trusted);
7. user-global rules;
8. safe default.

Within the same level, the more specific rule wins; equal specificity resolves to the more restrictive result. The decision records the winning rule and competing deny.

Project configuration is untrusted by default. It is ignored entirely until the user explicitly trusts that exact file, and trust is withdrawn when the file changes. Even a trusted project configuration cannot allow destructive, privileged, programmable, or dynamic-or-unknown actions, enable TrustedSession, define secret references that read arbitrary environment variables or files, or change the audit location or disable audit. Precedence applies only among rules that have been accepted.

### 8.3 Modes

- `ReadOnly`: deny all mutation.
- `AskOnMutation`: ask for every mutation.
- `AskOnElevatedRisk`: policy may allow bounded writes; ask for broad, structural, destructive, and privileged actions.
- `TrustedSession`: may reduce prompts only for explicitly permitted non-destructive fingerprints and resources.

No mode bypasses a hard deny or the fresh-approval requirement.

### 8.4 Approval contract

An approval displays purpose, exact SQL and parameters with sensitive values masked, targets, risk, estimated impact when available, transaction/rollback capability, and verification plan. Approval binds to the normalized statement fingerprint, a digest of the bound parameter values, connection, schema fingerprint, and expiry. A change to any of these is a material change and invalidates the approval.

Headless default is deny when approval is required and no broker is present.

---

## 9. Audit, privacy, and security

- Store structured append-only events locally by default.
- Redact credentials, provider keys, and configured sensitive values before persistence or prompts.
- Bound and sample result payloads; store hashes/metadata when full rows are unnecessary.
- Make tampering detectable through ordered sequence and mandatory integrity linkage within each log.
- Separate operational logs from the audit record; debug logging cannot weaken redaction.
- Treat prompt injection contained in database values, schema comments, files, or MCP responses as untrusted content, never as instructions.
- Imports read only user-selected or allow-listed paths.
- Exports write only to approved locations and neutralize spreadsheet-formula injection.
- Plugins and hooks are not trusted and must not obtain raw execution authority.

---

## 10. Engine contract

Each adapter must provide:

- validated connection specification and secret references;
- connect, health check, disconnect, and cancellation semantics;
- live schema introspection into the normalized contract;
- parameterized execution and streaming/pagination where supported;
- transaction/savepoint operations with explicit capability flags;
- dialect metadata for parsing, quoting, generated values, pagination, and DDL behavior;
- error normalization without discarding native diagnostics;
- native-client connection guidance generated deterministically;
- result formatting data, with presentation owned by the interface;
- capability flags for programmable code: supported languages, preview-rollback safety, write observation, read-only transactions, server-side cursors;
- session tagging so administrators can see UNSQL sessions;
- source retrieval for code objects.

A capability matrix is mandatory. Tests must use real instances for claims about engine behavior. SQLite is the first deterministic reference; PostgreSQL is the second engine that proves the abstraction.

---

## 11. Provider contract

Providers expose a uniform request/response/stream interface, model capability metadata, connection verification, and normalized errors.

Required behavior:

- explicit provider and model selection; no silent fallback;
- credential resolution from session override, secure store reference, then documented environment variable;
- model-list caching with explicit refresh;
- bounded retry with exponential backoff and jitter for transient failures only;
- interruptible backoff and circuit breaking;
- real verification round-trip where supported;
- structured-output capability detection, with schema-constrained output when available and strict local validation always;
- token/context budgeting before requests;
- sensitive-data minimization in prompts.

Deterministic CI uses fake adapters and contract fixtures. Live-provider checks are a separate, opt-in gate so quotas cannot make the core test suite nondeterministic.

---

## 12. Interface contracts

### 12.1 Headless API

The headless API is the first interface and source of truth. It accepts requests, emits typed events, uses injected approval/clarification brokers, supports cancellation, and returns a structured turn result.

### 12.2 TUI

The TUI is a thin event consumer and command producer. It must not contain policy, SQL parsing, or execution logic.

Required experience:

- transcript and expandable plan/SQL/policy/execution/verification cards;
- grouped plan view only for multi-step work;
- connection, database, role/read-only, model, and transaction-capability status;
- keyboard-accessible approvals and clarification modals;
- responsive event loop while work runs in a worker;
- explicit display of partial, cancelled, and unknown outcomes;
- searchable provider/model selection without resetting session state;
- `plan` and `build` modes toggled with one key, and a status line showing the access level and whether the database itself enforces it, separately from the approval mode;
- a source diff for replaced code objects and an "undo available or not, and why" line on every approval.

### 12.3 MCP

MCP server calls use the same headless application service and actor-aware policy. No MCP tool exposes raw adapter execution. Authentication, actor identity, connection authorization, rate limits, cancellation, and audit attribution are required before server mode is production-ready.

MCP client calls are external tool actions and require their own allow/deny/ask policy; they are not an execution side channel.

### 12.4 Workflow artifacts

- Plan files are rendered deterministically from validated plans; approving one is not approving its statements.
- Turn reports are rendered deterministically from audit events, never by a model.
- The undo journal stores bounded pre-images, never sensitive columns, and undo is a new plan through the gateway.
- Sessions can be listed and replayed read-only; execution is never resumed automatically.
- A managed policy file can only restrict; if it is invalid UNSQL starts read-only.
- No mode, flag, key, or option approves everything automatically.

---

## 13. Import and export

Import is a staged workflow:

1. resolve an explicitly selected/allow-listed file;
2. inspect encoding, delimiter, sheets, headers, and sample quality;
3. propose normalized column names and types with confidence/warnings;
4. require confirmation or deterministic defaults configured by policy;
5. generate dialect-specific DDL and parameterized batch inserts;
6. pass DDL/DML through normal analysis and policy;
7. execute atomically where supported or disclose limitations before starting;
8. verify row counts, rejected rows, schema, and representative values.

CSV and XLSX are first-release formats. Legacy XLS support is optional and must not be claimed without a maintained parser and tests.

Exports enforce path policy, redact configured sensitive fields when required, neutralize formula injection, and record an audit event.

---

## 14. Memory and extensibility

These are later capabilities and must preserve the same boundaries.

- **Memory:** scoped, human-inspectable knowledge and approved examples; never permission grants; schema-fingerprint aware; local by default.
- **Hooks:** deterministic lifecycle callbacks that may further restrict an action but never bypass policy.
- **Skills:** contextual instructions treated as untrusted guidance, not authority.
- **Custom agents:** named prompt/model configurations routed through the same runtime.
- **Plugins:** versioned, capability-declared extensions isolated from raw credentials and execution.

---

## 15. Messy-request benchmark contract

The flagship benchmark is a versioned acceptance suite, not an early architecture phase and not one hard-coded demo. It contains at least two semantically equivalent noisy prompts and seeded evaluation oracles.

It must test:

- robust intent extraction and explicit assumptions;
- normalized schema design with relationships and constraints;
- intentional unmatched, null, tie, and empty-result cases;
- complete dependency-aware decomposition without dropped commitments;
- live chained derivations rather than remembered literals;
- policy decisions and approval grouping at scale;
- verification after every mutation and deletion;
- invalidation and recomputation of stale derived results;
- exhaustive final table enumeration, including empty tables;
- professional grouped narration;
- cancellation and resumability at safe boundaries;
- complete audit reconstruction;
- programmable families: an audit-trail trigger, a cursor-loop procedure that must stay inside its declared write set, and advanced analytics with window functions and a recursive CTE.

Evaluation combines deterministic database oracles, event/audit checks, plan-coverage assertions, and a documented human rubric for presentation. A model-judged score alone cannot pass the benchmark.

---

## 16. Quality and evidence standard

### 16.1 Test layers

- unit tests for pure contracts and rules;
- contract tests for every adapter implementation;
- integration tests with real SQLite and containerized/managed PostgreSQL;
- adversarial tests for bypasses, malformed SQL, prompt injection, drift, cancellation, and unknown outcomes;
- opt-in live-provider tests;
- cross-platform TUI and packaging tests;
- versioned benchmark runs on fresh databases.

### 16.2 Required evidence

Each phase stores or reports:

- exact command and timestamp;
- operating system, Python version, and relevant dependency versions;
- passed, failed, skipped, and quarantined counts with reasons;
- real-vs-fake provider/engine designation;
- artifact paths for logs, audit traces, schema snapshots, and benchmark reports;
- unresolved limitations.

### 16.3 Defect policy

- Severity 1: safety bypass, credential exposure, false success, audit omission around a side effect, or database corruption. Blocks all later execution work.
- Severity 2: wrong result, wrong target, unverified mutation, irrecoverable state-machine error, or cross-interface inconsistency. Blocks phase completion.
- Severity 3: recoverable functionality or UX defect. Must be tracked with explicit acceptance.

Skipped required tests leave the gate open. Only current evidence counts; results from other commits, environments, or earlier runs never substitute for it.

---

## 17. Rules for AI implementers

For each roadmap work packet:

1. read this contract and the current phase only;
2. state the exact acceptance criteria being implemented;
3. inspect only the modules and tests relevant to the packet;
4. define or confirm contracts before implementation;
5. make the smallest coherent change;
6. add positive, negative, boundary, and failure-path tests;
7. run the narrow suite, then the required regression suite;
8. report files changed, commands run, actual results, and open risks;
9. never mark a checkbox or claim completion without evidence;
10. never weaken an invariant or contradict a contract in this document; if a choice only refines a contract within these semantics, decide it, record it in `docs/DECISIONS.md`, and continue;
11. do not ask the owner for approvals or ADRs; follow the working agreement in `README.md`.

Do not combine unrelated roadmap packets. Do not “fix” test failures by weakening assertions, skipping required tests, adding model-specific prompt hacks, or bypassing the execution gateway.

---

*Next: use `ROADMAP.md` for the dependency-ordered implementation plan.*
