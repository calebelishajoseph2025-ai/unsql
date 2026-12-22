# Phase 14 Plan: Security, Reliability, Performance, and Operability Hardening

## Overview
Phase 14 establishes production-adjacent confidence with adversarial, measured, and fault-injected evidence across all 10 supported database engines (SQLite, PostgreSQL, MySQL, MariaDB, Oracle, SQL Server, Db2, ClickHouse, Managed PostgreSQL, DuckDB) and the Go terminal UI client per D-45, D-96, D-106, D-107, D-110, D-148, D-165, D-167, and `ROADMAP.md`.

## Work Packets

### 14.1 Comprehensive Security Review & Threat Hardening
- Threat model, attack surface analysis, and security invariants matrix across all 10 engines.
- Dependency and codebase vulnerability scans: `pip-audit`, `bandit`, and `govulncheck`.
- Extension of the parser-differential corpus to >= 500 statements (including standard SQL, dialect quirks, programmable objects, and deny-list edge cases).
- Verification of core security invariants:
  - Programmable-code containment and definer's rights isolation.
  - Execution gateway bypass prevention.
  - Single-use approval ticket replay rejection.
  - Audit log tampering detection and cryptographic hash-chain verification.
  - Path traversal neutralization in file exports, imports, and memory stores.
  - Credential masking and leakage prevention across logs, errors, and DSN diagnostics.
  - MCP client/server boundaries, tool permissions, and injection defenses.

### 14.2 Fault Injection & Defensive Failure Modes
- Injected failing audit sink: proves writes fail closed (abort) immediately if audit logging fails.
- Database faults: simulated connection drops, query timeouts, and deadlocks.
- Provider faults: upstream timeouts, HTTP 429 rate limits, HTTP 500 server errors, and malformed streams.
- Cancellation races: mid-transaction interruption and unobserved outcome classification.
- Simulated disk full: fail-closed behavior on storage failure.

### 14.3 Crash Recovery & Reconciliation
- Startup reconciliation of interrupted sessions: scanning audit logs for incomplete turns and recording `recovery.reconciled` events in a fresh session without modifying old logs.
- Unknown-outcome classification and operator guidance without automatic blind replays.

### 14.4 Concurrency, Session Isolation & Contention
- Multi-session concurrency: concurrent execution threads with isolated state and catalogs.
- Concurrent approvals: unique challenge IDs, single-use ticket consumption without race conditions.
- Audit stream ordering and serialization across concurrent threads.
- Safe dynamic configuration and policy reloads.

### 14.5 Performance Budgets & Load Bounds
- Large-schema introspection (100+ tables) within bounded latency and memory.
- Large query result set truncation, cell byte limits, and streaming pagination.
- Plan execution budgets and token tracking.
- Memory consumption and audit write throughput.

### 14.6 Observability & Diagnostics (`unsql doctor`)
- In-process operational metrics (counters, latencies, error classifications) distinct from user audit logs.
- Diagnostic CLI command `unsql doctor` inspecting database drivers, engine connectivity, system paths, and permissions with zero secret exposure.

### 14.7 Data Retention, Privacy & Telemetry Governance
- Configurable audit retention policy (default: unlimited).
- Sanitized audit purging utility appending tombstones to `audit/_deleted.jsonl`.
- Verification of zero network egress for telemetry (strict telemetry opt-out / disabled by default).

### 14.8 Extended Benchmark Corpus (>= 14 Families, >= 100 Cases)
- Extend `ScenarioFamily` with 4 additional families to reach 14 families per D-148:
  - `TEMPORAL_VALID_TIME_TRAVEL`
  - `GRAPH_RECURSIVE_TRAVERSAL`
  - `FEDERATED_SCHEMA_CROSS_JOIN`
  - `PARTITION_MAINTENANCE_PRUNING`
- Author benchmark cases `BM-103` through `BM-110` bringing the total corpus to >= 110 cases.
- Execute standing regressions across all benchmark oracles and safety stress suites.

## Exit Criteria
- [ ] No open severity-1 or severity-2 defects.
- [ ] Every defined fault has an executed test and observed expected outcome.
- [ ] Unknown outcomes are never reported as success or automatically replayed.
- [ ] Performance budgets are measured on documented reference environments.
- [ ] Independent security review package prepared; raw `bandit`, `pip-audit`, and `govulncheck` logs saved.
- [ ] Full regression and standing benchmark pass; corpus has >= 100 cases from >= 14 families; parser-differential corpus has >= 500 statements.
