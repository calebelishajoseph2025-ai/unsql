# Phase 7 Deliverable Report: PostgreSQL and Cross-Engine Contract Proof

## Status: Complete
**Date:** 2026-11-07  
**Phase:** 7 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Tag:** `phase-07`

---

## Executive Summary
Phase 7 validates and proves the UNSQL runtime and database abstraction against a live server engine (`PostgreSQL 16.8`) and establishes the cross-engine contract test harness without lowest-common-denominator compromises.

All 7 work packets (Packet 7.0 through 7.6) have been implemented, tested, and committed with zero mocking of database behaviors:
- Container test harness with `scripts/dbs.py` managing `postgres:16.8-alpine`, `mariadb:11.4.5`, and `mysql:8.4.4` (all bound strictly to `127.0.0.1` and labelled `com.unsql.test=true`).
- Complete `PostgresEngineAdapter` utilizing `psycopg3` driver with session tagging (`application_name='unsql'`), bootstrap statements, execution tickets, and schema/trigger introspection.
- PostgreSQL dialect analysis with static analysis, identifier quoting, `RETURNING` mutations, row locking, `EXPLAIN` preflight, and driver cancellation into `ENGINE_CANCELLED`.
- Full capability truth: transactional DDL rollback, savepoints, statement timeouts, lock contention (`55P03` -> `ENGINE_LOCK_TIMEOUT`), search_path isolation, and RLS detection.
- Cross-engine contract test suite executing identical contract behaviors against SQLite and PostgreSQL with engine-specific expected capability divergence.
- Least-privilege roles (`unsql_test_readonly` and `unsql_test_writer`) verifying that database privileges are the final boundary (`INV-08`), proving that client-side gateway bypasses cannot execute mutations.
- Shell-safe, secret-safe PostgreSQL client guidance (`psql`, `pg_dump`, `pg_restore`, `.pgpass`) enforcing `INV-15`.

The entire test suite now spans 523 tests (522 passed, 1 skipped for unset live provider keys) passing cleanly across both supported Python versions (3.13 and 3.14). 15 of 17 security invariants are now fully Covered (all invariants owned through Phase 7).

---

## Invariant Traceability Status

| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |
|---|---|---:|---:|---:|---|
| `INV-01` | The model never executes. | 3 | 1 | 1 | **Covered** |
| `INV-02` | There is one execution gateway. | 3 | 10 | 3 | **Covered** |
| `INV-03` | Safety exists before AI writes execute. | 3 | 2 | 1 | **Covered** |
| `INV-04` | Fail closed. | 3 | 20 | 10 | **Covered** |
| `INV-05` | Live grounding. | 3 | 9 | 11 | **Covered** |
| `INV-06` | Policy is deterministic. | 3 | 15 | 9 | **Covered** |
| `INV-07` | Destructive operations always require fresh explicit approval. | 3 | 14 | 14 | **Covered** |
| `INV-08` | Database privileges are the final boundary. | 7 | 2 | 2 | **Covered** |
| `INV-09` | Capabilities are explicit. | 2 | 2 | 3 | **Covered** |
| `INV-10` | Audit precedes side effects. | 1 | 1 | 2 | **Covered** |
| `INV-11` | Verification uses observed state. | 3 | 2 | 3 | **Covered** |
| `INV-12` | Retries remain gated. | 6 | 3 | 2 | **Covered** |
| `INV-13` | Cancellation is bounded and honest. | 2 | 4 | 5 | **Covered** |
| `INV-14` | No hidden fallback. | 4 | 2 | 1 | **Covered** |
| `INV-15` | No secrets in prompts or logs by default. | 1 | 9 | 5 | **Covered** |
| `INV-16` | Analysis of procedural code is advisory and deny-only. | 17 | 0 | 0 | Pending |
| `INV-17` | Compensating actions are new actions. | 19 | 0 | 0 | Pending |

*Total Invariants Covered: 15 of 17 (100% of invariants owned through Phase 7).*

---

## Work Packets Delivered

1. **Packet 7.0 — Test Infrastructure (`tests/docker/`, `scripts/dbs.py`, `docs/infra/CONTAINERS.md`):**
   - Established multi-engine Docker Compose test configuration (`tests/docker/compose.yaml`) with `core` profile (`postgres:16.8-alpine`, `mariadb:11.4.5`, `mysql:8.4.4`).
   - Implemented `scripts/dbs.py` (`up`, `down`, `status`, `clean`), enforcing `127.0.0.1` binding and touching exclusively `com.unsql.test=true` resources.
   - Evidence: `docs/evidence/phase-07/7.0-test-infrastructure.md`.

2. **Packet 7.1 — PostgreSQL Adapter (`src/unsql/engines/postgres.py`):**
   - Implemented `PostgresEngineAdapter` satisfying the `EngineAdapter` contract with `psycopg3` driver support.
   - Enforced session tagging with `application_name='unsql'` (D-130), bootstrap initialization statements (D-77), named parameter rewriting, schema and trigger catalog introspection, and normalized error mapping.
   - Evidence: `docs/evidence/phase-07/7.1-postgres-adapter.md`.

3. **Packet 7.2 — PostgreSQL Dialect Analysis (`src/unsql/sql/analyzer.py`, `src/unsql/engines/postgres.py`):**
   - Configured `sqlglot` PostgreSQL dialect support for quoted identifiers, generated values, DDL, `RETURNING` mutations, row locking (`FOR UPDATE` / `FOR SHARE`), and `EXPLAIN` preflight validation.
   - Refused mutating `EXPLAIN ANALYZE` preflight queries, and implemented thread-safe asynchronous cancellation via `raw_connection.cancel()` mapping to `ENGINE_CANCELLED`.
   - Evidence: `docs/evidence/phase-07/7.2-postgres-dialect-analysis.md`.

4. **Packet 7.3 — Capability Truth (`tests/integration/test_postgres_capabilities.py`):**
   - Verified transactional DDL rollback (tables created inside transaction disappear on rollback), nested savepoint isolation, statement timeout cancellation, lock timeout contention (`55P03` -> `ENGINE_LOCK_TIMEOUT`), schema `search_path` isolation, and Row-Level Security (RLS) catalog visibility.
   - Evidence: `docs/evidence/phase-07/7.3-capability-truth.md`.

5. **Packet 7.4 — Contract Suite Extraction (`tests/integration/test_cross_engine_contracts.py`):**
   - Parameterized cross-engine contract test suite executing identical contract behaviors against SQLite and PostgreSQL.
   - Proved lifecycle management, execution ticket validation (INV-02, D-70), parameterized CRUD transactions, rollback safety, savepoint isolation, and cryptographic schema fingerprint sensitivity (INV-05, D-75).
   - Verified engine-specific capability truth without lowest-common-denominator compromises (INV-09, D-95).
   - Evidence: `docs/evidence/phase-07/7.4-contract-suite.md`.

6. **Packet 7.5 — Least-Privilege Roles & Native Database Boundary (`tests/integration/test_postgres_least_privilege.py`):**
   - Configured `unsql_test_readonly` and `unsql_test_writer` role fixtures.
   - Proved that database privileges are the final boundary (`INV-08`): direct negative control fixture proved that client-side misconfiguration (`read_only=False`) and ticket check bypass cannot mutate data, with PostgreSQL natively blocking writes with SQLSTATE `42501` (`insufficient_privilege`).
   - Proved controlled-write role permits authorized DML but natively rejects `DELETE` and `DROP TABLE`.
   - Evidence: `docs/evidence/phase-07/7.5-least-privilege-roles.md`.

7. **Packet 7.6 — Native Client Guidance (`src/unsql/engines/guidance.py`):**
   - Implemented deterministic, shell-safe PostgreSQL native client guidance (INV-15, D-161): URI/DSN parsing, password protection from command lines, secret redaction defaults (`PGPASSWORD=[REDACTED]`), read-only flags, and search_path schema setting.
   - Implemented `generate_pgpass_entry()`, `generate_pg_dump_guidance()`, and `generate_pg_restore_guidance()`.
   - Evidence: `docs/evidence/phase-07/7.6-native-client-guidance.md`.

---

## Verification of Exit Criteria

| Exit Criterion | Verified By | Result |
|---|---|---|
| 1. Full single-step and multi-step headless suites pass against real PostgreSQL | `test_exit_criterion_1_full_single_and_multistep_against_real_postgres` | **PASS** |
| 2. Cross-engine tests contain no false lowest-common-denominator assertions | `test_exit_criterion_2_cross_engine_no_lowest_common_denominator` | **PASS** |
| 3. Transaction, cancellation, RLS, and DDL behavior match observed capabilities | `test_exit_criterion_3_capability_truth_transactional_ddl_and_timeout` | **PASS** |
| 4. Read-only database credentials block mutation even if client policy is misconfigured in a negative fixture | `test_exit_criterion_4_readonly_db_credentials_block_mutation` | **PASS** |
| 5. SQLite behavior remains green | `test_exit_criterion_5_sqlite_behavior_remains_green` | **PASS** |

All exit criteria integration tests verified against live containerized PostgreSQL 16.8 (`postgres:16.8-alpine` at `127.0.0.1:5432`) and SQLite in-memory/file databases with zero mocking of database behaviors.
