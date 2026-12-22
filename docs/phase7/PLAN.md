# Phase 7 Implementation Plan: PostgreSQL and Cross-Engine Contract Proof

## Overview
**Phase:** 7 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Goal:** Prove the abstraction against a server engine before building broad interfaces and features.

---

## Invariant Allocations
- `INV-08` (Database privileges are the final boundary): Primary focus in Packet 7.5. Read-only and non-superuser credentials block mutation independently of client-side policy.
- `INV-02` (One execution gateway): All PostgreSQL executions route through `ExecutionGateway`.
- `INV-05` (Live grounding): Fresh PostgreSQL schema introspection with catalog queries and fingerprint baseline.
- `INV-09` (Explicit capabilities): PostgreSQL capability truth: `transactional_ddl=True`, `savepoints=True`, `cancellation=True`, `preview_rollback_safe=True`.

---

## Work Packets in Dependency Order

### 1. Packet 7.0: Test Infrastructure (COMPLETE)
- Docker compose `core` profile (`postgres`, `mariadb`, `mysql`), `scripts/dbs.py`, unit tests, `docs/infra/CONTAINERS.md`.
- Evidence: `docs/evidence/phase-07/7.0-test-infrastructure.md`.

### 2. Packet 7.1: PostgreSQL Adapter
- **Objective:** Complete the Phase-2 contract (`PostgresEngineAdapter` implementing `EngineAdapter` ABC) against live PostgreSQL container (or `UNSQL_TEST_PG_DSN`), including session tagging (`SET application_name = ...` per D-130), connection lifecycle, parameter binding, and trigger introspection.
- **Files touched:**
  - `src/unsql/engines/postgres.py`
  - `tests/unit/test_postgres_adapter.py`
  - `tests/integration/test_postgres_live_adapter.py`
- **Invariants touched:** `INV-02`, `INV-09`, `INV-10`.

### 3. Packet 7.2: PostgreSQL Dialect Analysis
- **Objective:** Configure SQL parser and static analyzer for PostgreSQL dialect (`sqlglot` dialect `postgres`): identifier quoting (`"tbl"`), generated values/defaults, DDL, `RETURNING` clauses, `EXPLAIN` preflight, PostgreSQL error parsing/mapping, and driver cancellation mapping.
- **Files touched:**
  - `src/unsql/sql/analyzer.py`
  - `src/unsql/engines/postgres.py`
  - `tests/unit/test_postgres_dialect_analysis.py`
- **Invariants touched:** `INV-04`, `INV-06`, `INV-13`.

### 4. Packet 7.3: Capability Truth
- **Objective:** Comprehensive testing of PostgreSQL capabilities: transactional DDL rollback (tables created inside transaction are rolled back on error), savepoint coordination, advisory locks/row locks, query cancellation via cancel token / connection cancel, search_path isolation, and RLS visibility checks.
- **Files touched:**
  - `tests/integration/test_postgres_capabilities.py`
- **Invariants touched:** `INV-09`, `INV-13`.

### 5. Packet 7.4: Contract Suite Extraction
- **Objective:** Parameterized cross-engine contract test suite executing identical contract behaviors against both SQLite and PostgreSQL, verifying engine-specific capability truth without false lowest-common-denominator compromises.
- **Files touched:**
  - `tests/integration/test_cross_engine_contracts.py`
- **Invariants touched:** `INV-02`, `INV-05`, `INV-09`.

### 6. Packet 7.5: Least-Privilege Roles (INV-08)
- **Objective:** Setup test fixtures for read-only (`unsql_readonly`) and controlled-write (`unsql_test_user`) database roles. Prove that native PostgreSQL engine permission checks block unauthorized mutations even if client-side policy is deliberately bypassed (negative control).
- **Files touched:**
  - `src/unsql/engines/postgres.py`
  - `tests/integration/test_postgres_least_privilege.py`
- **Invariants touched:** `INV-08`.

### 7. Packet 7.6: Native Client Guidance
- **Objective:** Generate deterministic, shell-safe `psql` connection commands and invocation snippets with secret-safe defaults (never exposing raw password on command line, using `PGPASSWORD` or `~/.pgpass` guidance per D-161).
- **Files touched:**
  - `src/unsql/engines/guidance.py`
  - `tests/unit/test_postgres_client_guidance.py`
- **Invariants touched:** `INV-15`.

---

## Exit Criteria
1. Full single-step and multi-step headless suites pass against real PostgreSQL.
2. Cross-engine tests contain no false lowest-common-denominator assertions.
3. Transaction, cancellation, RLS, and DDL behavior match observed capabilities.
4. Read-only database credentials block mutation even if client policy is misconfigured in a negative fixture.
5. SQLite behavior remains green.
