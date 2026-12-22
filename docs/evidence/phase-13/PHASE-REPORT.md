# Phase 13 Final Report: MariaDB and MySQL Engine Support

## Executive Summary
Phase 13 establishes full, first-class support for the MariaDB and MySQL database engine family using pure-Python `PyMySQL` (MIT) and sqlglot `mysql` dialect against live container targets (`mariadb:11.4.5` on `127.0.0.1:3307` and `mysql:8.4.4` on `127.0.0.1:3306`), fulfilling D-104, D-113, D-131, D-163, and D-165.

## Packets Delivered & Verified

| Packet | Description | Tests | Status |
|---|---|---|---|
| **13.1** | Connection & Secret Contract (`mysql://`, `mariadb://`, refusal of `root` per D-165) | `tests/unit/test_mysql_connection.py` | Complete |
| **13.2** | PyMySQL Engine Adapter (CRUD, lifecycle, health, `%s` binding) | `tests/integration/test_mysql_adapter.py` | Complete |
| **13.3** | Catalog Introspection & Fingerprinting (tables, columns, constraints, indexes, SHA-256) | `tests/integration/test_mysql_adapter.py` | Complete |
| **13.4** | Dialect Parsing & Function Allow-Lists (`functions_mysql.toml`, `denied_mysql.toml`) | `tests/unit/test_mysql_analysis.py` | Complete |
| **13.5** | Capability Matrix Truth & Implicit DDL Commit (`ddl_transactions=False`, D-104) | `tests/unit/test_mysql_analysis.py` | Complete |
| **13.6** | Transactions, Savepoints & Cancellation (`SAVEPOINT`, `KILL QUERY`, timeouts) | `tests/integration/test_mysql_transactions.py` | Complete |
| **13.7** | Least-Privilege & Read-Only Tests (`unsql_ro_user`, `SET SESSION TRANSACTION READ ONLY`) | `tests/integration/test_mysql_privileges.py` | Complete |
| **13.8** | Import & Export Conformance (formula neutralization, JSON export, mid-batch rollback) | `tests/integration/test_mysql_io_conformance.py` | Complete |
| **13.9** | Single-Step & Multi-Step Runtime Integration (`ExecutionGateway`, modes, approval broker) | `tests/integration/test_mysql_runtime.py` | Complete |
| **13.10** | Benchmark Conformance & Standing Regression (8-table benchmark seeder, regression suite) | `tests/benchmark/test_mysql_benchmark.py` | Complete |
| **13.11** | Packaging & External Driver Diagnostics (`diagnose_mysql_driver`, connection checks) | `tests/unit/test_mysql_diagnostics.py` | Complete |
| **13.12** | Unsupported Feature Documentation & Phase Report (`docs/phase13/unsupported.md`) | `docs/phase13/unsupported.md` | Complete |

## Key Invariants Enforced
1. **Implicit DDL Commit (D-104):** Both engines commit transactions implicitly on any DDL statement. Recorded truthfully in `MYSQL_CAPABILITIES` and `MARIADB_CAPABILITIES` as `ddl_transactions = False` and `preview_rollback_safe = False`.
2. **Refusal of Root User (D-165):** Privileged `root` connections are denied by default with `PolicyError(ErrorCode.POLICY_DENIED)`. Only allowed when `UNSQL_TEST_ALLOW_ROOT=1` is explicitly set in testing.
3. **Pure-Python Driver (D-104):** Zero external C client libraries required; standard `PyMySQL` (MIT) handles all wire communication.
4. **Formula Sanitization (D-42, D-99):** Exported CSV data neutralizes spreadsheet formula prefixes (`=`, `+`, `-`, `@`) with prepended apostrophe `'`.
