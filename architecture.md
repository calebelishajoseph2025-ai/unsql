# UNSQL Architecture & Codebase Map

> **UNSQL** is a local-first, natural-language-to-SQL terminal REPL and autonomous database runtime. It provides strict security boundaries, human-in-the-loop approval workflows, verifiable SQL planning, multi-engine execution, and an immutable audit trail.

---

## 1. High-Level Architectural Overview

The UNSQL execution lifecycle follows a strict 13-stage pipeline from human input down to physical database execution:

```mermaid
flowchart TD
    User["Human Operator (Terminal / TUI / MCP)"] --> Client["Go Client (Bubble Tea v2 / Lip Gloss v2)"]
    Client <-->|"JSON Lines Frame Protocol (Stdio/IPC)"| UIServer["UI Protocol Server (uiserver/server.py)"]
    UIServer --> AppService["Application Service Facade (workflow/app_service.py)"]
    AppService --> Router["Intent Router (runtime/router.py)"]
    
    Router -->|"Command / Help"| BuiltinCmd["Builtin Command Handler (runtime/commands.py)"]
    Router -->|"Direct SQL"| Gateway
    Router -->|"Natural Language"| Orchestrator["Session Orchestrator (runtime/orchestrator.py)"]
    
    Orchestrator --> Grounding["Grounding Manager (runtime/grounding.py)"]
    Grounding --> Adapter["Database Engine Adapter (engines/*.py)"]
    Grounding --> Planner["Single-Step Planner / LLM (runtime/planner.py)"]
    Planner <--> Provider["Model Provider Adapter (providers/adapters.py)"]
    
    Planner --> PlanValidator["Plan Validator (runtime/plan_validator.py)"]
    PlanValidator --> DAG["Topological Plan DAG (runtime/dag.py)"]
    
    DAG --> Parser["SQL Parser / Normalizer (sql/parser.py)"]
    Parser --> Analyzer["SQL AST & Risk Analyzer (sql/analyzer.py)"]
    Analyzer --> Policy["Policy Evaluator & Broker (policy/evaluator.py)"]
    
    Policy -->|"Approval Required"| Broker["Approval Broker (ApprovalRequestFrame to TUI)"]
    Broker -->|"Operator Confirmed"| Gateway["Execution Gateway (runtime/gateway.py)"]
    Policy -->|"Auto-Approved / Read"| Gateway
    
    Gateway -->|"HMAC Ticket"| EngineExec["Engine Execution Boundary (engines/execution.py)"]
    EngineExec --> DB[(Target Database Engine)]
    
    EngineExec --> Verifier["Postcondition Verifier (runtime/verifier.py)"]
    Verifier --> Audit["Hash-Chained Audit Writer (events/audit.py)"]
    Audit --> EventBus["Event Bus (events/bus.py)"]
    EventBus --> UIServer
```

---

## 2. Core Architectural Invariants

1. **Deterministic SQL Generation & Plan Pre-validation:** Every multi-step operation is pre-planned as a topological directed acyclic graph (`PlanDAG`), strictly bound to the active database schema snapshot (`GroundingSnapshot`).
2. **Mandatory Policy Gate & Cryptographic Execution Tickets:** No SQL reaches an engine adapter without an HMAC-signed `ExecutionTicket` issued by the `ExecutionGateway`. Tickets are nonces bound to exact SQL digests, target databases, and timestamps.
3. **Multi-Tiered Human Approval:**
   - **Simple Confirmation:** Used for bounded mutations (e.g. single-row updates/inserts).
   - **Typed Confirmation:** Mandatory for destructive DDL/DML (e.g. `DROP TABLE`, `TRUNCATE`, bulk DELETE without WHERE).
   - **Hard Invariants (Unconditional Deny):** Operating system command injections, dynamic unparseable SQL, and credential leaks are denied unconditionally.
4. **Zero Key / Secret Leakage:** High-performance regex and byte-level `Redactor` strips credentials from standard I/O, error logs, protocol frames, and audit trails.
5. **Immutable Audit Ledger:** All planned intents, approvals, dispatches, and engine outcomes are recorded in an append-only JSON Lines ledger verified by SHA-256 hash chains.

---

## 3. Top-Level Repository Structure

| Directory / File | Description |
|---|---|
| `src/unsql/` | Core Python runtime, SQL parsing, planning, engine adapters, policy engine, and UI server. |
| `clients/` | Client implementations; currently houses the Go Bubble Tea terminal user interface. |
| `docs/` | Contract documents, architectural decisions, engine readiness logs, cleanup reports, and evidence. |
| `scripts/` | Tooling for test execution, model surveys, preflight validation, benchmarking, and schema seeding. |
| `tests/` | Complete automated test suite: contract boundaries, unit tests, integration tests, adversarial suites, and benchmarks. |
| `AGENT-PROMPT.md` | Primary operating instructions and contract requirements for autonomous coding agents. |
| `AGENTS.md` | Autonomous agent repository rules, execution protocol, model selection preflight memory, and guidelines. |
| `CHANGELOG.md` | Detailed changelog tracking architectural additions, bug fixes, and phase completions. |
| `CLAUDE.md` | Agent guidance notes and project instructions. |
| `CONVERSATION_EXPORT.md`| Exported session logs and prompt history. |
| `EXECUTION.md` | Execution instructions and verification steps. |
| `HOMESCREEN.md` | Specification and ASCII wireframe for the terminal client homescreen workstation. |
| `LICENSE` | Open-source license agreement. |
| `PROMPT.md` | Master contract specification defining the 24 engineering phases and architectural invariants. |
| `pyproject.toml` | Python project metadata, dependencies (e.g. `pydantic`, `sqlglot`, `psycopg`, `click`), and tool configurations. |
| `README.md` | High-level product overview, quickstart instructions, and feature highlights. |
| `ROADMAP.md` | Living status table tracking completion of phases 0 through 24 and verification packets. |
| `UNSQL_EDGE_CASES.md` | Catalog of 584 edge-case test vectors across 22 categories (A through V). |
| `UNSQL_STRESS_TESTS.md` | 50 complex natural-language-to-SQL stress scenarios across 10 database engines. |
| `uv.lock` | Pinned dependency lockfile managed by `uv`. |

---

## 4. Source Tree Breakdown (`src/unsql/`)

### Root Package Files
- `src/unsql/__init__.py`: Package initialization; exposes the UNSQL version string.
- `src/unsql/cli.py`: Click-based CLI entry point supporting interactive REPL, headless evaluation, plan generation, and doctor commands.
- `src/unsql/py.typed`: PEP 561 marker indicating complete inline typing support.

---

### `src/unsql/domain/` (Core Data Models & Invariants)
- `contracts.py`: Fundamental Pydantic contracts: `Actor`, `PlanStep`, `Plan`, `PlanTarget`, `AnalyzedStatement`, `GroundingSnapshot`, and `TurnResult`.
- `errors.py`: Hierarchical error taxonomy (`UnsqlError`, `PolicyError`, `ValidationError`, `EngineError`) and structured `ErrorCode` enum.
- `ids.py`: Prefixed ULID generator ensuring type safety for `TurnID` (`trn_`), `StepID` (`stp_`), `PlanID` (`pln_`), `ChallengeID` (`chl_`), `FrameID` (`frm_`), and `TicketID` (`tkt_`).
- `redaction.py`: High-performance secret scrubbing engine (`Redactor`) masking passwords, API tokens, and connection strings.
- `results.py`: Tabular query result structures, cell value formatting, and pagination wrappers.
- `tickets.py`: Cryptographic HMAC-SHA256 `ExecutionTicket` generator and validator enforcing policy-to-execution authorization.

---

### `src/unsql/runtime/` (Execution Orchestration & Lifecycle)
- `cancellation.py`: Cooperative token-based cancellation handling interrupt signals and user aborts.
- `commands.py`: Builtin slash-command processor (`/help`, `/mode`, `/undo`, `/schema`, `/history`, `/model`, `/quit`).
- `dag.py`: Topological execution graph (`PlanDAG`) managing step dependencies, parallel ready-sets, and cycle detection.
- `gateway.py`: `ExecutionGateway`: The single authorized conduit between policy evaluation and physical database adapters.
- `grounding.py`: `GroundingManager`: Captures immutable schema snapshots, table definitions, foreign keys, views, routines, and drift hashes.
- `orchestrator.py`: `SessionOrchestrator`: Central turn lifecycle manager coordinating routing, planning, verification, and event bus broadcasts.
- `plan_validator.py`: `PlanValidator`: Validates planned steps, categories, and target tables against the active grounding snapshot.
- `planner.py`: `SingleStepPlanner` & `PlanGenerator`: LLM prompting engine with delimiter-wrapped untrusted input and structured JSON schema enforcement.
- `preview.py`: Transactional preview runner executing mutating steps in rolled-back transactions to count affected rows before operator approval.
- `programmable_definition.py`: Coordinator for DDL operations defining triggers, stored procedures, functions, and packages.
- `programmable_execution.py`: Coordinator for calling stored routines and executing anonymous procedural blocks.
- `recovery.py`: Error recovery strategies and clean rollback handling on runtime failures.
- `repair.py`: Bounded automatic repair loops correcting syntax mistakes or dialect mismatches based on native database feedback.
- `resume.py`: Crash recovery and turn state reconstruction from historical audit records.
- `router.py`: `IntentRouter`: High-speed AST and pattern classifier categorizing inputs into `COMMAND`, `READ`, `MUTATION`, `PROGRAMMABLE`, `EDUCATIONAL`, etc.
- `state_machine.py`: Finite state machine definitions governing `TurnState` and `StepState` transitions.
- `transactions.py`: Transaction coordinator managing explicit savepoints, transaction boundaries, and isolation levels.
- `verifier.py`: `PostconditionVerifier`: Independent evaluation of expected row counts, column projections, and data invariants after step execution.

---

### `src/unsql/engines/` (Database Adapters & Dialects)
- `base.py`: `BaseEngineAdapter`: Abstract interface defining required connection, query execution, transaction management, and catalog introspection methods.
- `capabilities.py`: Engine capability matrix and feature flag definitions (e.g. transactional DDL, RETURNING support, window functions).
- `clickhouse.py`: ClickHouse OLAP engine adapter.
- `db2.py`: IBM Db2 enterprise engine adapter.
- `drift.py`: Schema drift detection comparing current database catalogs against historical grounding baselines.
- `duckdb.py`: Embedded DuckDB analytical engine adapter.
- `execution.py`: Lower-level database cursor execution boundary with error normalization.
- `guidance.py`: Engine-specific client guidance and diagnostic hints formatted for operator viewing.
- `introspection.py`: SQL-based catalog introspection extracting tables, columns, indexes, foreign keys, triggers, and routines.
- `mssql.py`: Microsoft SQL Server / Azure SQL adapter (`pymssql`).
- `mysql.py`: MySQL and MariaDB engine adapter (`mysql-connector-python` / `pymysql`).
- `oracle.py`: Oracle Database adapter (`oracledb`) supporting PL/SQL packages, procedures, and identity sequences.
- `postgres.py`: PostgreSQL engine adapter (`psycopg 3`) utilizing transaction status introspection (`pg_stat_xact_all_tables`).
- `sqlite.py`: SQLite embedded engine adapter with savepoint transaction management.

---

### `src/unsql/sql/` (Parsing, AST Analysis, & Dialect Specifications)
- `analyzer.py`: Comprehensive AST analyzer: extracts referenced and written tables, unwinds CTEs, detects subqueries, and assigns risk classes.
- `db2_analyzer.py`: Specialized analyzer for IBM Db2 syntax, catalog routines, and administrative commands.
- `outline_analyzer.py`: Programmable code outline analyzer extracting procedure names, parameters, languages, and security attributes.
- `parser.py`: Multi-dialect SQL parser wrapping SQLGlot with dialect normalization, statement splitting, and dollar-quote handling.
- `validator.py`: Static SQL validator checking AST features against engine capabilities and schema metadata.
- `denied_*.toml`: TOML catalogs of strictly prohibited functions and syntax per dialect (e.g. `denied_postgres.toml`, `denied_oracle.toml`).
- `functions_*.toml`: TOML catalogs of safe, recognized built-in functions per dialect (e.g. `functions_postgres.toml`, `functions_mysql.toml`).
- `lexers/`: Procedural code tokenizers for parsing procedural languages:
  - `lexers/base.py`: Base procedural lexer interface.
  - `lexers/plpgsql.py`: PL/pgSQL tokenizer extracting block structure and variable declarations.
  - `lexers/plsql.py`: PL/SQL tokenizer handling package specs, bodies, and triggers.
  - `lexers/sqlite_trigger.py`: SQLite trigger body tokenizer.

---

### `src/unsql/policy/` (Safety Rules, Broker, & Approval System)
- `batching.py`: Groups multiple related mutations into a single composite operator review.
- `broker.py`: `ApprovalBroker`: Manages pending operator challenges, timeouts, and callbacks.
- `classifier.py`: Maps AST analysis findings into standardized risk classes (`read`, `bounded_write`, `broad_write`, `destructive`, `privileged`, `unknown`).
- `evaluator.py`: `PolicyEvaluator`: Core policy engine applying managed rules to determine the policy effect (`allow`, `ask`, `deny`).
- `managed.py`: Loads organization-wide managed policy rules (`policy.toml`).
- `modes.py`: Manages workflow policy operational modes (`plan`, `explore`, `build`, `deploy`).
- `trust_function.py`: Operator trust evaluation and verification tier assignment.

---

### `src/unsql/providers/` (LLM Integration & Adapters)
- `adapters.py`: Provider transport implementations for OpenAI-compatible endpoints, NVIDIA NIM, Anthropic, Ollama, and local models.
- `base.py`: `BaseProvider`: Abstract contract for chat completion and structured generation.
- `capabilities.py`: Model capability tracking (supports structured JSON output, native tool-calling, reasoning tokens).
- `config.py`: Provider configuration loader reading environment variables and local configurations.
- `context.py`: `PromptInjectionDelimiter`: Wraps user requests and schema data in protective tags per Invariant 12 / D-87.
- `contracts.py`: Standardized provider request and response contracts (`GenerationRequest`, `GenerationResponse`, `ChatMessage`).
- `errors.py`: Provider error hierarchy covering rate limits (HTTP 429), auth failures (401/403), and connection timeouts.
- `reliability.py`: Rate limiting, exponential backoff, jitter calculation, and circuit breaker patterns.
- `testing.py`: Deterministic mock and recording providers used for offline unit and integration tests.
- `validator.py`: Validates LLM structured responses against expected Pydantic schemas, invoking bounded repair on failures.

---

### `src/unsql/uiserver/` (Stdio Protocol & Frontend Bridge)
- `protocol.py`: Strongly-typed schema definitions for JSON Lines communication with external clients (`hello`, `turn_start`, `approval_request`, `approval_response`, `result_frame`, `event_frame`).
- `runner.py`: Subprocess manager launching and supervising the UI server process.
- `server.py`: Standard I/O protocol runner listening on stdin and streaming protocol frames to stdout with secret scrubbing.

---

### `src/unsql/events/` (Event Bus & Cryptographic Audit)
- `audit.py`: `AuditWriter` & `AuditReader`: Implements append-only, SHA-256 hash-chained JSONL audit logging with cryptographic verification.
- `bus.py`: In-memory synchronous `EventBus` broadcasting lifecycle events across system subsystems.

---

### `src/unsql/workflow/` (Application Services & Journals)
- `app_service.py`: `AppService`: Top-level facade coordinating the UI server, session orchestrator, and workflow managers.
- `modes.py`: Workflow mode transitions and mode-specific safety restrictions.
- `plan_files.py`: Import and export helpers for `.unsql.md` plan files.
- `privacy_usage.py`: Tracks token counts, model consumption, and sensitive data access per session.
- `reports.py`: Formats user-facing markdown reports of completed turns, query results, and schema changes.
- `safety_net.py`: Guardrails preventing runaway operations, infinite repair loops, and runaway token usage.
- `sessions.py`: Multi-turn session persistence and metadata tracking.
- `undo.py`: Reversible write journal providing automatic rollback compensation statements for bounded updates.
- `unsql_md.py`: Serializer and parser converting structured plans to and from human-readable `.unsql.md` markdown files.

---

### Supporting Subsystems in `src/unsql/`
- `agents/`: Multi-agent subagent delegation interfaces (`contracts.py`, `custom.py`).
- `ai/`: Context compaction algorithms (`compaction.py`) summarizing long conversation transcripts.
- `audit/`: Audit log compliance retention and GDPR purging routines (`purge.py`).
- `config/`: Configuration loading (`loader.py`) and schema migration management (`migrations.py`).
- `diagnostics/`: System health check (`doctor.py`) validating connections, Docker containers, credentials, and permissions.
- `enterprise/`: Enterprise features: central audit forwarding, identity federation, and shared organizational policies.
- `hooks/`: Extensible lifecycle hooks (`manager.py`, `contracts.py`) for custom pre/post turn execution.
- `io/`: Data import/export tools: CSV/JSON/Parquet export (`exporter.py`), schema proposal (`schema_proposal.py`), path sanitization (`paths.py`), and import planning (`import_planner.py`).
- `mcp/`: Model Context Protocol integration: server implementation (`server.py`), tool exposures (`tools.py`), and client manager (`client/`).
- `memory/`: Long-term memory store (`store.py`), scoped retrieval, and golden example storage (`golden.py`).
- `plugins/`: Sandboxed plugin extension framework (`sandbox.py`, `contracts.py`).
- `skills/`: Dynamic agent skills manager (`manager.py`, `contracts.py`).
- `testing/`: Benchmark runner, rubric evaluator, and test doubles (`benchmark.py`, `doubles.py`).

---

## 5. Terminal Client Architecture (`clients/tui/`)

The terminal client is built in Go using Charm's **Bubble Tea v2** and **Lip Gloss v2**, adhering to a plain, restrained, opencode-like aesthetic without emoji or neon styling.

### File Manifest
- `clients/tui/main.go`: Entry point for the Go TUI binary; sets up signal handling and starts the Bubble Tea program.
- `clients/tui/app/model.go`: Root application model; manages active view state (`ScreenHomescreen`, `ScreenWorkstation`), keyboard routing, and protocol dispatch.
- `clients/tui/app/view.go`: Root view rendering function calculating responsive terminal layout dimensions.
- `clients/tui/app/homescreen.go`: Renders the startup homescreen workstation with connection indicators, mode badges, and recent session links.
- `clients/tui/app/workstation.go`: Primary multi-pane workstation displaying natural language prompt inputs, proposed SQL previews, query execution results, and audit trails.
- `clients/tui/app/grid.go`: Responsive tabular data grid supporting ANSI table borders, horizontal scrolling, column truncation, and row pagination.
- `clients/tui/app/approval.go`: Modal card rendering approval challenges; displays risk classification, affected target resources, and typed confirmation input fields.
- `clients/tui/app/clarification.go`: Modal dialog presenting clarification questions for ambiguous or underspecified inputs.
- `clients/tui/app/picker.go`: Interactive modal picker for switching database engines, models, and policy modes.
- `clients/tui/app/styles.go`: Central Lip Gloss design system defining border styles, muted color palettes, padding, and text highlights.
- `clients/tui/session/session.go`: Manages the child Python `unsql --ui-server` subprocess, handling standard input/output pipes and lifecycle termination.
- `clients/tui/protocol/protocol.go`: Go implementation of the JSON Lines protocol frame structures and serialization routines.
- `clients/tui/go.mod` & `go.sum`: Go module definitions tracking dependencies (`charmbracelet/bubbletea`, `charmbracelet/lipgloss`, `charmbracelet/x/ansi`).

---

## 6. Documentation & Contracts (`docs/`)

- `docs/DECISIONS.md`: Authoritative record of architectural decisions (D-01 through D-165) detailing policy invariants, transaction semantics, and dialect support.
- `docs/HANDOFF.md`: Persistent session memory tracking completed phases, current priorities, open gates, and command checklists.
- `docs/CLAIMS.md`: Verification matrix tracking each contract claim against automated test suites.
- `docs/QUICKSTART.md`: Setup instructions for running UNSQL across various database engines.
- `docs/OWNER-TEST-GUIDE.md`: Step-by-step instructions for human operators to verify the TUI, approval gates, and stress cases.
- `docs/engines/`: Engine-specific readiness reports, baseline outputs, fix logs, and impact maps:
  - `docs/engines/SHARED_IMPACT_MAP.md`: Blast radius map documenting shared components, potentially affected engines, and gate commands.
  - `docs/engines/postgres/`: Dedicated PostgreSQL memory files (`STATE.md`, `FIXLOG.md`, `LEDGER.md`, `GENERATED_QUERIES.md`, `baseline/*.json`).
- `docs/evidence/`: Test run transcripts, wire protocol captures, model surveys, and benchmark artifacts.
- `docs/cleanup/`: Phase-by-phase cleanup verification records documenting zero leftover artifacts or test regressions.

---

## 7. Scripts & Tooling (`scripts/`)

- `scripts/build_release.py`: Compiles release binaries, builds packages, and verifies distribution readiness.
- `scripts/check_claims.py`: Static analysis tool asserting all architectural claims in documentation have passing test coverage.
- `scripts/check_docs.py`: Validates contract documents (`ROADMAP.md`, `PROMPT.md`) for checklist and status integrity.
- `scripts/check_run_mode.py`: Checks execution mode flags and environment variables.
- `scripts/dbs.py`: Manages local development and testing database containers via Docker.
- `scripts/model_survey.py`: Probes available LLM endpoints (NVIDIA NIM, OpenRouter) to benchmark response latency and SQL generation fidelity.
- `scripts/notify.py`: Desktop/system notification utility for long-running benchmark completions.
- `scripts/run_unsql_edge_cases.py`: Automation runner for the 584 cases in `UNSQL_EDGE_CASES.md`.
- `scripts/run_unsql_stress_suite.py`: Multi-engine test harness for the 50 queries in `UNSQL_STRESS_TESTS.md`.
- `scripts/seed_shared_stress_schema.py`: Seeds the canonical 7-table schema (`departments`, `employees`, `customers`, `products`, `orders`, `order_items`, `audit_log`) across any connected database engine.
- `scripts/stress_test_nl.py`: Specialized natural language stress query runner.
- `scripts/test_reproduce.py`: Minimal test reproducer script for debugging isolated query failures.
- `scripts/traceability.py`: Cross-references test cases against engineering requirements.
- `scripts/validate_contracts.py`: Verifies Pydantic schemas against UI protocol frame specifications.
- `scripts/verify_decisions.py`: Linter checking codebase compliance with `docs/DECISIONS.md`.

---

## 8. Test Infrastructure (`tests/`)

- `tests/contract/`: Strict import boundary tests (`test_import_boundaries.py`) ensuring no circular dependencies or abstraction leaks.
- `tests/unit/`: Over 100 comprehensive test suites testing parsing, AST analysis, policy evaluation, prompt wrapping, HMAC verification, and adapter behavior.
- `tests/integration/`: End-to-end integration tests verifying live database adapters, concurrency hardening, least-privilege roles, and plugin sandboxing.
- `tests/benchmark/`: 110 automated benchmark cases across 10 scenario families (`BM-001` through `BM-110`) assessing model SQL quality and scoring against expert rubrics.
- `tests/adversarial/`: Hostile inputs, bypass attacks, SQL injection attempts, and malicious frame payloads.
- `tests/docker/`: Disposable container definitions (`compose.yaml`) for running isolated local PostgreSQL, MySQL, MariaDB, and SQL Server instances labelled `com.unsql.test=true`.
- `tests/fixtures/`: Golden transcripts, hostile JSON frames, and lexer token corpora.
