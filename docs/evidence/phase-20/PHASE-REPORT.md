# Phase 20 Final Report: Microsoft SQL Server Engine Support

## Executive Summary
Phase 20 establishes full, first-class support for Microsoft SQL Server (2022 Developer Edition, D-165, D-167) using `pyodbc` (v5.5.0, MIT) bound to the official 64-bit `ODBC Driver 18 for SQL Server` and sqlglot `tsql` dialect against live container target `unsql-test-mssql` on `127.0.0.1:1433`, fulfilling D-104, D-113, D-131, D-163, D-165, and D-167.

## Packets Delivered & Verified

| Packet | Description | Tests | Status |
|---|---|---|---|
| **20.1** | Verification Spike & Container Setup (`mcr.microsoft.com/mssql/server:2022-latest`, pyodbc, transactional DDL proof) | Spike verification | Complete |
| **20.2** | Connection & Secret Contract (`mssql://`, `odbc://`, refusal of `sa` per D-165) | `tests/unit/test_mssql_connection.py` | Complete |
| **20.3** | Engine Adapter (CRUD, lifecycle, health, `?` and `:named` binding, timeout, cancellation) | `tests/integration/test_mssql_adapter.py` | Complete |
| **20.4** | Catalog Introspection & Fingerprinting (`sys.tables`, `sys.columns`, constraints, indexes, SHA-256) | `tests/integration/test_mssql_adapter.py` | Complete |
| **20.5** | T-SQL Analysis & Function Allow/Deny Lists (`functions_tsql.toml`, `denied_tsql.toml`, GO rejection) | `tests/unit/test_mssql_analysis.py` | Complete |
| **20.6** | Capability Matrix Truth (`ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`) | `tests/unit/test_mssql_analysis.py` | Complete |
| **20.7** | Least-Privilege & Session Tagging (`APP=unsql`, `sp_set_session_context`, `unsql_ro`, `unsql_rw`) | `tests/integration/test_mssql_privileges.py` | Complete |
| **20.8** | Import & Export Conformance (formula neutralization, JSON export, mid-batch rollback) | `tests/integration/test_mssql_io_conformance.py` | Complete |
| **20.9** | Benchmark Conformance & Standing Regression (8-table benchmark seeder, BM-053..BM-062, unsupported docs) | `tests/benchmark/test_mssql_benchmark.py` | Complete |

## Key Invariants Enforced
1. **Transactional DDL Support (D-165):** Microsoft SQL Server natively supports transactional DDL. `CREATE TABLE`, `ALTER TABLE`, and `DROP TABLE` statements roll back cleanly within transactions without committing. Recorded truthfully in `MSSQL_CAPABILITIES` as `ddl_transactions = True` and `preview_rollback_safe = True`.
2. **Refusal of Privileged 'sa' Role (D-165):** Privileged `sa` logins fail closed by default with `PolicyError(ErrorCode.POLICY_DENIED)`. Only permitted when `UNSQL_TEST_ALLOW_SA=1` is explicitly set in testing.
3. **Session Tagging & Audit Tracing (D-130):** Every connection passes application name `APP=unsql` and sets connection ID via `sp_set_session_context`. Verified that audit tags never contain passwords, raw SQL, or customer table data.
4. **Driver & Engine Free Software Discipline (D-167):** Uses Microsoft SQL Server 2022 Developer Edition and native ODBC Driver 18 with pyodbc.
5. **Procedural Object Containment (D-165):** User-defined stored procedures, triggers, and cursors are refused with clear explanatory errors, keeping execution strictly set-based and observable (`docs/phase20/unsupported.md`).
