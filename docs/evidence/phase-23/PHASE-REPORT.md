# Phase 23 Report: Managed PostgreSQL on a Free Tier

## Executive Summary
Phase 23 implemented and validated the **Managed PostgreSQL** engine adapter flavour for hosted cloud PostgreSQL services operating on a free tier (D-165, D-167), targeting Neon Serverless PostgreSQL (`ep-crimson-leaf-bd21fryz.c-8.us-east-2.aws.neon.tech/unsql_test`) via `UNSQL_TEST_MANAGED_PG_DSN`.

All 8 work packets (23.1 through 23.8) are complete and verified against both local container simulations and live hosted cloud infrastructure.

---

## Packet Summary

| Packet | Description | Status | Evidence |
|---|---|---|---|
| **23.1** | Verification spike against live Neon endpoint | Complete | `docs/evidence/phase-23/23.1-managed-pg-spike.md` |
| **23.2** | Flavour detection & capability contract | Complete | `docs/evidence/phase-23/23.2-flavour-capabilities.md` |
| **23.3** | Session state, connection drops & outcome unknown | Complete | `docs/evidence/phase-23/23.3-session-dropped-connections.md` |
| **23.4** | Connection config, TLS & secrets resolution | Complete | `docs/evidence/phase-23/23.4-connection-secrets.md` |
| **23.5** | Container flavour simulation & mid-write drops | Complete | `docs/evidence/phase-23/23.5-container-compatibility.md` |
| **23.6** | Live adapter contract suite on Neon | Complete | `docs/evidence/phase-23/23.6-live-adapter.md` |
| **23.7** | Privilege boundary probe & read-only enforcement | Complete | `docs/evidence/phase-23/23.7-privileges.md` |
| **23.8** | Benchmark dataset seeding, cases & regression | Complete | `docs/evidence/phase-23/23.8-benchmark-regression.md` |

---

## Key Invariants & Architectural Safeguards
1. **Flavour Architecture:** Managed PostgreSQL is built as a flavour of the Phase 7 `PostgresEngineAdapter` (`ManagedPostgresEngineAdapter`) rather than a disconnected dialect. It reuses the battle-tested `psycopg[binary]>=3.1.0` driver and query pipelines.
2. **Mandatory Non-Superuser Accounts:** Rejects superuser usernames (`postgres`, `root`, `superuser`) and validates at connection time that `usesuper = false`. Rejects connections to default/production databases (`postgres`, `template1`, `prod`, `production`).
3. **Strict TLS Enforcement:** Enforces `sslmode=require` (or `verify-ca`/`verify-full`) and verifies `conn.pgconn.ssl_in_use == True`. Rejects plaintext or disable modes.
4. **Dropped Connection & Mid-Write Handling:** If a connection is terminated by the host or serverless scale-to-zero compute during a write transaction (`admin_shutdown` / `57P01`/`57P02`/`57P03`), the adapter returns `transaction_outcome="outcome_unknown"` and `cancellation_state="outcome_unknown"`, discards the dead socket, and **never retries automatically**.
5. **Session State Isolation:** Accommodates PgBouncer transaction-mode connection poolers by marking `session_state_persistent=False` and `server_side_cursors=False`, using per-transaction `SET LOCAL` statements upon `begin()`.
6. **Benchmark Validation:** Successfully seeded the 8-table canonical benchmark schema, verified baseline seed invariants with 0 failures, and passed all 10 benchmark cases (`BM-083` through `BM-092`).
