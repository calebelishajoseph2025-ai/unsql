# Phase 23 — Managed PostgreSQL on a Free Tier: Implementation Plan

## Governance & Decisions
- **Decisions:** D-165 (Managed PostgreSQL as a flavour of the Phase 7 adapter, DSN via secret contract, TLS required, no superuser, connection loss marks outcome unknown and never retried), D-167 (free-tier only, no payment method required, zero cost), D-113, D-130 (session tagging), D-132, D-162 (continuous run).
- **Driver:** Reuses Phase 7 `psycopg[binary]>=3.1.0` (no new extra needed; reuses `postgres` extra).
- **Target:** Hosted free-tier PostgreSQL (Neon via `UNSQL_TEST_MANAGED_PG_DSN` in `tests/docker/.env`).
- **Core Architecture:** Flavour extension to `PostgresEngineAdapter` (not a separate engine family in sqlglot; uses postgres dialect) detecting managed capabilities dynamically at connection time.

---

### Packet 23.1: Verification Spike
- **Objective:** Probe live Neon endpoint, record free-tier terms (as of 2026-11-09: 0.5 GB storage, 1 project, shared compute, auto-suspend after 5 min idle, zero credit card required). Probe TLS `sslmode=require`, test role `unsql_test_user` (non-superuser), extensions allowed/forbidden, pooler mode (transaction vs session), session state behavior, and dropped connection behavior.
- **In scope:** Probing script `scripts/managed_pg_spike.py`, verifying live connectivity, TLS parameters, role attributes (`rolsuper=False`), testing session setting preservation across queries, and recording evidence.
- **Out of scope:** Modifying core adapters.
- **Contracts touched:** None (spike script).
- **Security invariants:** No credentials or DSNs logged/committed; passwords masked.
- **Acceptance tests:** Live spike executes cleanly, outputs JSON report masking credentials.
- **Evidence:** `docs/evidence/phase-23/23.1-managed-pg-spike.md`.

---

### Packet 23.2: Flavour Detection & Capability Matrix
- **Objective:** Implement connect-time capability probes in `src/unsql/engines/postgres.py` (or subclass `ManagedPostgresEngineAdapter`) detecting whether the instance is a managed non-superuser service with transaction-mode pooling or idle suspension. Record `MANAGED_POSTGRES_CAPABILITIES` reflecting capability truth: `superuser=False`, `ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`, `session_state_persistent=False` (when pooled).
- **In scope:** Capability probe queries, `detect_postgres_flavour()`, `EngineCapabilities` extension or specialized flag, unit tests.
- **Out of scope:** Vendor-specific hardcoding in core (vendor name not used for capability logic).
- **Contracts touched:** `src/unsql/engines/capabilities.py`, `src/unsql/engines/postgres.py`.
- **Security invariants:** Fail-closed if superuser detected on managed target or production target declared.
- **Acceptance tests:** `tests/unit/test_managed_pg_capabilities.py`.
- **Evidence:** `docs/evidence/phase-23/23.2-flavour-capabilities.md`.

---

### Packet 23.3: Session State & Dropped Connections
- **Objective:** When pooled or session state is non-persistent, fall back from session-level `SET` to per-transaction `SET LOCAL` or prepend to transaction blocks. When a connection drops mid-write (idle suspension, pooler termination, `pg_terminate_backend`), mark step outcome as `unknown` and fail closed without automatic retry.
- **In scope:** Adapter transaction execution loop, dropped connection interception (SQLSTATE `57P01`, `57P02`, `57P03`, `OperationalError`), `ExecutionResult.cancellation_state = "unknown"`, retry prevention.
- **Out of scope:** Auto-reconnecting and re-executing uncommitted mutations.
- **Contracts touched:** `src/unsql/engines/postgres.py`, `src/unsql/runtime/gateway.py`.
- **Security invariants:** Never retry a dropped connection during a write.
- **Acceptance tests:** `tests/unit/test_managed_pg_dropped_connection.py`.
- **Evidence:** `docs/evidence/phase-23/23.3-session-dropped-connections.md`.

---

### Packet 23.4: Connection & Secrets
- **Objective:** Support `UNSQL_TEST_MANAGED_PG_DSN` resolution, require TLS (`sslmode=require` by default, refusing unencrypted connections for managed targets), refuse superuser role and non-test databases.
- **In scope:** `parse_managed_pg_dsn()`, validation logic, password redaction in repr, refusal of superuser.
- **Out of scope:** Custom non-Postgres protocols.
- **Contracts touched:** `src/unsql/engines/postgres.py`.
- **Security invariants:** Refuse superuser (`rolsuper`), refuse `sslmode=disable`.
- **Acceptance tests:** `tests/unit/test_managed_pg_connection.py`.
- **Evidence:** `docs/evidence/phase-23/23.4-connection-secrets.md`.

---

### Packet 23.5: Compatibility Tests on Core Container
- **Objective:** Run flavour code paths against local `unsql-test-postgres` container (`postgres:17-alpine`) configured with a restricted non-superuser role and simulate connection termination via `SELECT pg_terminate_backend(pid)`.
- **In scope:** `tests/docker/compose.yaml` (using existing `core` profile or creating restricted role), testing flavour logic entirely offline without hosted dependency.
- **Out of scope:** External network calls.
- **Contracts touched:** Test harness.
- **Security invariants:** Disposable container on 127.0.0.1.
- **Acceptance tests:** `tests/integration/test_managed_pg_simulation.py`.
- **Evidence:** `docs/evidence/phase-23/23.5-container-compatibility.md`.

---

### Packet 23.6: Live Adapter Contract Suite
- **Objective:** Run engine adapter contract suite against live Neon endpoint (`UNSQL_TEST_MANAGED_PG_DSN`), creating and dropping objects strictly inside the test user's authorized schema (`unsql_test_user`).
- **In scope:** CRUD, DDL transactions, rollback, savepoints, schema introspection, deterministic fingerprinting.
- **Out of scope:** Dropping system schemas or creating cluster-wide roles.
- **Contracts touched:** `src/unsql/engines/postgres.py`.
- **Security invariants:** Operations confined to test schema; no cluster-wide changes.
- **Acceptance tests:** `tests/integration/test_managed_pg_live_adapter.py`.
- **Evidence:** `docs/evidence/phase-23/23.6-live-adapter.md`.

---

### Packet 23.7: Privileges & Read-Only Conformance
- **Objective:** Verify database-native read-only enforcement via read-only transactions (`SET TRANSACTION READ ONLY` or read-only role), proving native PostgreSQL `42501` / `25006` errors on write attempts.
- **In scope:** Read-only mode verification, privilege error mapping.
- **Out of scope:** Role administration.
- **Contracts touched:** `src/unsql/engines/postgres.py`.
- **Security invariants:** Read-only connections refuse mutating statements at the database engine level.
- **Acceptance tests:** `tests/integration/test_managed_pg_privileges.py`.
- **Evidence:** `docs/evidence/phase-23/23.7-privileges.md`.

---

### Packet 23.8: Benchmark Conformance & Unsupported Report
- **Objective:** Add 10 benchmark cases tailored to managed PostgreSQL (`BM-083` through `BM-092`), seed and verify canonical schema, run benchmark suite and full standing regression across SQLite, Oracle, ClickHouse, etc. Document all architectural boundaries in `docs/phase23/unsupported.md`.
- **In scope:** Benchmark cases, seed script compatibility, standing regression run, documentation report.
- **Out of scope:** Regressions on other engines.
- **Contracts touched:** `tests/benchmark/cases/`, `tests/benchmark/oracles.py`.
- **Security invariants:** Deterministic benchmark verification.
- **Acceptance tests:** `tests/benchmark/test_managed_pg_benchmark.py`.
- **Evidence:** `docs/evidence/phase-23/23.8-benchmark-regression.md`, `docs/phase23/unsupported.md`, `docs/evidence/phase-23/PHASE-REPORT.md`.
