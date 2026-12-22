# Phase 22 Report — ClickHouse Engine Support

**Date:** 2026-11-09  
**Phase:** 22 (ClickHouse)  
**Status:** COMPLETE (All 9 packets implemented, verified, tested against live ClickHouse LTS container)  

---

## 1. Executive Summary

Phase 22 delivers production-grade, first-class support for **ClickHouse** (columnar OLAP database) under D-104, D-113, D-131, D-163, D-165, and D-167.

All architectural invariants and capability constraints were verified against a live ClickHouse 24.3 LTS official Alpine container (`clickhouse/clickhouse-server:24.3-alpine`) running in isolation on `127.0.0.1:8123` (HTTP) / `127.0.0.1:9000` (native) with strictly free software (Apache 2.0 license).

---

## 2. Completed Packets & Deliverables

| Packet | Scope | Status | Evidence Document |
|---|---|---|---|
| **22.1** | Verification spike & container profile | Complete | `docs/evidence/phase-22/22.1-clickhouse-spike.md` |
| **22.2** | Connection, DSN parsing & secrets handling | Complete | `docs/evidence/phase-22/22.2-clickhouse-connection.md` |
| **22.3** | Engine adapter contract suite | Complete | `docs/evidence/phase-22/22.3-clickhouse-adapter.md` |
| **22.4** | Catalog introspection & SHA-256 fingerprinting | Complete | `docs/evidence/phase-22/22.4-clickhouse-introspection.md` |
| **22.5** | ClickHouse dialect analysis & allowlist/denylist | Complete | `docs/evidence/phase-22/22.5-clickhouse-analysis.md` |
| **22.6** | Capability matrix truth | Complete | `docs/evidence/phase-22/22.6-clickhouse-capabilities.md` |
| **22.7** | Resource limits, workload tagging & privilege controls | Complete | `docs/evidence/phase-22/22.7-clickhouse-privileges.md` |
| **22.8** | Import and export conformance | Complete | `docs/evidence/phase-22/22.8-clickhouse-io.md` |
| **22.9** | Benchmark conformance & unsupported report | Complete | `docs/evidence/phase-22/22.9-clickhouse-benchmark.md`, `docs/phase22/unsupported.md` |

---

## 3. Key Invariants & Architectural Truth

1. **Honest Capability Truth (D-104, D-165):**
   - ClickHouse lacks multi-statement transaction rollbacks: `transactions = False`, `ddl_transactions = False`, `preview_rollback_safe = False`. Mutating statements are always classified as non-preview safe.
   - Savepoint operations fail closed with `PolicyError(ErrorCode.POLICY_DENIED)`.
   - In ClickHouse `MergeTree`, `PRIMARY KEY` is a sparse index sorting key only, NOT a unique constraint. Duplicate rows are inserted without error; uniqueness guarantees are never assumed.
   - Foreign keys do not exist in ClickHouse.
2. **Synchronous Mutations (`mutations_sync = 1`):**
   - The adapter enforces synchronous completion of `ALTER TABLE ... UPDATE` and `ALTER TABLE ... DELETE` via `SETTINGS mutations_sync = 1`.
3. **Outer Join Standard ANSI NULL Semantics (`join_use_nulls = 1`):**
   - The adapter enforces `SETTINGS join_use_nulls = 1` so outer joins evaluate unmatched rows to `NULL` rather than type default values (`0`, `""`).
4. **Security & Least Privilege:**
   - Strict fail-closed refusal of the privileged `default` user and non-test databases.
   - Workload context tagging via `log_comment` JSON audit trails in `system.query_log` (`{"app":"unsql","conn_id":"...","session_id":"..."}`).
   - Native database privilege controls verified: read-only user (`unsql_ro` with `readonly = 1`) executes `SELECT` queries while mutations (`CREATE TABLE`, `INSERT`) fail closed with ClickHouse `ACCESS_DENIED` (Code 497).
5. **Static Analysis & Denylist:**
   - Functions allowlist (`functions_clickhouse.toml`) covers scalar, aggregate, array, and date/time functions.
   - Explicit denylist (`denied_clickhouse.toml`) blocks dangerous table functions (`file()`, `url()`, `s3()`, `remote()`, `input()`, etc.) and administrative commands (`SYSTEM`, `KILL`, `ATTACH`, `DETACH`, `GRANT`, `REVOKE`, `EXCHANGE TABLES`).

---

## 4. Test Verification Summary

- `tests/unit/test_clickhouse_connection.py`: 9/9 passing
- `tests/integration/test_clickhouse_adapter.py`: 6/6 passing
- `tests/unit/test_clickhouse_analysis.py`: 5/5 passing
- `tests/integration/test_clickhouse_privileges.py`: 5/5 passing
- `tests/integration/test_clickhouse_io_conformance.py`: 4/4 passing
- `tests/benchmark/test_clickhouse_benchmark.py`: 3/3 passing
- Standing regression (`test_benchmark_robustness.py`, `test_benchmark_safety_stress.py`): 6 passed, 1 skipped (37.11s)
- Total Phase 22 tests: 32 tests passing with zero regressions.
