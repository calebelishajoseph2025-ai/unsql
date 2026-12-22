# Phase 21 Final Report: IBM Db2 Engine Support

## Executive Summary
Phase 21 establishes full, first-class support for IBM Db2 (LUW Community Edition 11.5.9.0, D-165, D-167) using `ibm_db` (v3.2.6) and `ibm_db_dbi` driver bound to the official 64-bit IBM CLI driver with a deny-by-default static analyzer (`src/unsql/sql/db2_analyzer.py`) against live container target `unsql-test-db2` on `127.0.0.1:50000`, fulfilling D-104, D-113, D-131, D-163, D-165, and D-167.

## Packets Delivered & Verified

| Packet | Description | Tests | Status |
|---|---|---|---|
| **21.1** | Verification Spike & Container Setup (`icr.io/db2_community/db2:11.5.9.0`, ibm_db, transactional DDL proof) | Spike verification | Complete |
| **21.2** | Connection & Secret Contract (`db2://`, `ibm_db://`, refusal of `db2inst1` per D-165) | `tests/unit/test_db2_connection.py` | Complete |
| **21.3** | Engine Adapter (CRUD, lifecycle, health, `?` and `:named` binding, savepoints, timeout, cancellation) | `tests/integration/test_db2_adapter.py` | Complete |
| **21.4** | Catalog Introspection & Fingerprinting (`SYSCAT.TABLES`, `SYSCAT.COLUMNS`, constraints, indexes, views, SHA-256) | `tests/integration/test_db2_adapter.py` | Complete |
| **21.5** | Db2 Deny-by-Default Analysis & Whitelists (`functions_db2.toml`, `denied_db2.toml`, procedural refusal) | `tests/unit/test_db2_analysis.py` | Complete |
| **21.6** | Capability Matrix Truth (`ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`) | `tests/unit/test_db2_analysis.py` | Complete |
| **21.7** | Least-Privilege & Session Tagging (`SYSPROC.WLM_SET_CLIENT_INFO`, `unsql_ro`, `unsql_rw`) | `tests/integration/test_db2_privileges.py` | Complete |
| **21.8** | Import & Export Conformance (formula neutralization, JSON export, mid-batch rollback) | `tests/integration/test_db2_io_conformance.py` | Complete |
| **21.9** | Benchmark Conformance & Standing Regression (8-table benchmark seeder, BM-063..BM-072, unsupported docs) | `tests/benchmark/test_db2_benchmark.py` | Complete |

## Key Invariants Enforced
1. **Deny-by-Default Static Analyzer (D-165):** Because sqlglot lacks a native Db2 dialect, Db2 queries are analyzed with a strict whitelist analyzer (`src/unsql/sql/db2_analyzer.py`) that admits ONLY positively recognized statement forms (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE TABLE/VIEW/INDEX`, `ALTER TABLE`, `DROP TABLE/VIEW/INDEX`, `SAVEPOINT`, `ROLLBACK TO SAVEPOINT`, `RELEASE SAVEPOINT`). Administrative utilities (`ADMIN_CMD`, `LOAD`, `IMPORT`, `EXPORT`, `RUNSTATS`, `REORG`, etc.) and procedural SQL PL objects (`CREATE PROCEDURE/TRIGGER/FUNCTION`, `CALL`, `BEGIN ATOMIC`) fail closed immediately with `ErrorCode.POLICY_DENIED`.
2. **Transactional DDL Support (D-165):** IBM Db2 LUW natively supports transactional DDL. `CREATE TABLE`, `ALTER TABLE`, and `DROP TABLE` statements roll back cleanly within transactions without committing. Recorded truthfully in `DB2_CAPABILITIES` as `ddl_transactions = True` and `preview_rollback_safe = True`.
3. **Refusal of Privileged 'db2inst1' Role (D-165):** Privileged `db2inst1` logins fail closed by default with `PolicyError(ErrorCode.POLICY_DENIED)`. Only permitted when `UNSQL_TEST_ALLOW_DB2INST1=1` is explicitly set in testing.
4. **Session Tagging & Audit Tracing (D-130):** Every connection tags application name `unsql` and sets connection ID via `SYSPROC.WLM_SET_CLIENT_INFO`. Verified that audit tags never contain passwords, raw SQL, or customer table data.
5. **Driver & Engine Free Software Discipline (D-167):** Uses IBM Db2 LUW Community Edition 11.5.9.0 container and official `ibm_db` driver with zero paid license keys.
6. **Procedural Object Containment (D-165):** User-defined stored procedures, triggers, and cursors are refused with clear explanatory errors, keeping execution strictly set-based and observable (`docs/phase21/unsupported.md`).
