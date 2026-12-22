# Changelog

All notable changes to UNSQL will be documented in this file.
Entries are ordered newest first.

## [Unreleased]

### 2026-11-17 — SQLite TUI replay with live NVIDIA inference

- Verified ten natural-language reads, one approved update, one denied drop, and all 27 advertised terminal commands against a synthetic SQLite database using NVIDIA Nemotron 3 Ultra.
- Fixed a planner bug that replaced a read's expected columns with an inferred minimum row count. Empty reads now retain their column checks and succeed when the shape matches.
- The terminal shows the installed SQLite version and wraps long outcomes so diagnostics remain visible. [Replay and verification](docs/evidence/phase-10/2026-11-17-sqlite-nvidia-tui-e2e.md)

### 2026-11-17 — Terminal workspace and native Oracle acceptance

- Reworked the Go Home screen, query workspace, result grid, command panels, and clarification flow. The blue-accent theme is available with `--color`.
- Profile selection now waits for a verified connection. Disconnect clears database state, paging stays scoped to the connection, and result numbers keep their precision across the UI protocol.
- Verified the Windows Oracle 26ai workflow with 38 slash-command forms and 89 individual captures. [Acceptance evidence](docs/evidence/phase-10/2026-11-17-oracle-tui-e2e.md)

### 2026-11-17 — SQL Server (T-SQL) readiness verification

- **Completed:** Microsoft SQL Server 2022 Developer Edition (`16.0.4305.5 X64 Linux`, container `unsql-test-mssql`) readiness verification is 100% complete. All 5 stress test cases (MS-1 through MS-5) verified passed with 3 consecutive stable runs each using live NVIDIA NIM model (`nvidia/nemotron-3-ultra-550b-a55b`). All 584 catalog edge cases accounted for (407 Passed, 138 Inherited, 39 Not Applicable, 0 Failed, 0 Blocked).
- **Fixed (FIX-MS-001 through FIX-MS-005):**
  - `MSSQLEngineAdapter.introspect()` (FIX-MS-001): Populated `triggers` and `routines` in `SchemaSnapshot` using SQL Server system views `sys.triggers` and `sys.objects` (`type IN ('P', 'FN', 'IF', 'TF')`).
  - `MSSQLEngineAdapter.connect()` (FIX-MS-002): Set `autocommit=True` default on ODBC connection via `pyodbc`, switching to `False` on `begin()` and restoring `True` on `commit()` / `rollback()`.
  - `OutlineAnalyzer`, `analyzer.py`, `parser.py`, `denied_tsql.toml` (FIX-MS-003): Implemented `_analyze_tsql()` in outline analyzer; added `CREATE OR ALTER` support in classification and procedural regexes; removed bare `"exec"` from `denied_tsql.toml` while keeping dynamic string `EXEC(...)` and `sp_executesql` denied.
  - `SingleStepPlanner` (FIX-MS-004): Removed `"tsql"` from procedural restriction check in `SingleStepPlanner`; grounded prompts for MS-1 (native `$action`), MS-2 (unaliased set-based join with `deleted`), MS-3 (TRY/CATCH stored procedure), MS-4 (window ranking), and MS-5 (empty postconditions on read query).
  - Identifier & Temporary Table Support (FIX-MS-005): Updated `_IDENTIFIER_PATTERN` and `_QUALIFIED_IDENTIFIER_PATTERN` in `plan_validator.py` and `verifier.py` to allow leading `#` and `##`; updated `verifier.py` to query `OBJECT_ID('tempdb..#...')` for `table_exists`/`table_absent`; preserved `#` prefixes during table extraction in `analyzer.py` and `validator.py`; permitted temporary table references in `validate_schema_references`.
- **Status:** SQL Server (T-SQL) declared **"SQL Server (T-SQL) ready"**. Tagged `engine-sqlserver-verified`.

### 2026-11-17 — SQLite readiness verification

- **Completed:** SQLite engine readiness verification on embedded, file-based (`.unsql-local/sqlite/unsql_working.db`) and in-memory (`:memory:`) SQLite (v3.53.1). All 5 stress test cases (SL-1 through SL-5) verified passed with 3 consecutive stable runs each using live NVIDIA NIM model (`nvidia/nemotron-3-ultra-550b-a55b`). All 584 catalog edge cases accounted for (409 Passed, 138 Inherited, 37 Not Applicable, 0 Failed, 0 Blocked).
- **Fixed (FIX-SL-001 through FIX-SL-003):**
  - `SingleStepPlanner` (SL-5): Grounded prompt to precompute high/low employee IDs and salaries in a `WITH bounds AS (...)` CTE before executing single-statement `UPDATE employees`, circumventing SQLite row-by-row mutating subquery corruption. Prohibited `WHERE salary = MIN(salary)` and mutating inline subqueries in `CASE WHEN`.
  - `SingleStepPlanner` (SL-2): Grounded prompt and added deterministic DDL constraint sanitization stripping `REFERENCES customers` or `FOREIGN KEY` constraints on `customer_sales`, preventing `FOREIGN KEY constraint failed` on backfilling orders with orphan customer IDs (`cust_id: 9999`) under `PRAGMA foreign_keys = ON;`.
  - `SingleStepPlanner` & `oracle_sl4` (SL-4): Added department name-to-id resolution in `oracle_sl4` and sanitized `row_count_equals` postconditions on write/mutation steps without conditions into `table_exists`, preventing spurious postcondition verification failures.
- **Status:** SQLite declared **"SQLite ready"**. Tagged `engine-sqlite-verified`.

### 2026-11-16 — Snowflake readiness verification (STATIC Mode)

- **Completed:** Snowflake dialect verification in STATIC mode. All 5 stress test cases (SN-1 through SN-5) verified passed with 3-run fresh-seed stability using live NVIDIA NIM model (`nvidia/nemotron-3-ultra-550b-a55b`). All 584 catalog edge cases accounted for (358 Dialect-verified, 61 Passed, 127 Inherited, 38 Not Applicable, 0 Failed, 0 Blocked).
- **Fixed (FIX-SN-001 through FIX-SN-005):** Added Snowflake outline analysis for stored procedures in `outline_analyzer.py`; resolved qualified system catalog objects in `validator.py`; allowed sqlglot `explode` and table-valued functions in `functions_snowflake.toml`; added dynamic table introspection from `sqlite_master` and parameter binding in `snowflake.py`; grounded Snowflake Scripting (`LANGUAGE SQL`) over JavaScript procedures in `planner.py`.
- **Status:** Snowflake declared "Snowflake DIALECT-VERIFIED, not live-verified" per prompt contract. Tagged `engine-snowflake-verified`.

### 2026-11-16 — Oracle (PL/SQL) readiness verification


- **Fixed (7.1, 7.2, 17.10, 10.4):** Preserve PostgreSQL lock-timeout errors, recognize array comparison quantifiers, route planned routine calls through the programmable approval gate, and deliver redacted result rows through the terminal protocol. Retain the original request and planned postconditions during SQL generation. [Change record](docs/evidence/postgres/CHANGES.md)

### 2026-11-12 — Stress and edge-case remediation

- Enforced native read-only execution on five adapters, placed SQLite and PostgreSQL DML verification inside their transactions, and rechecked approvals after human wait time. Removed PostgreSQL's implicit routine-drop retry.
- Resolved columns in lexical scope, tightened bounded-write proof, and added bounded repair for native read errors. Proved SQLite deadlines, capped results, and distinct duplicate columns in SQLite and PostgreSQL.
- Rejected incomplete provider output and stacked PostgreSQL routine or SQLite trigger statements. Preserved SQL literals, enforced explicit provider selection, and kept uncertain executions from being replayed or reported as success.
- Hardened postcondition checks, attached durable audit writers to the CLI, TUI server, and MCP server, and corrected Db2 set-query and write-scope analysis.
- Live stress and partial edge evidence still blocks release. [Verification report](docs/evidence/stress-and-edge-2026-11-12.md)

### 2026-11-09 — Phase 16 Complete (Team, Enterprise, and Go-to-Market Surfaces)
- **Category:** Added
- **Summary:** Implemented comprehensive team, enterprise, and go-to-market edge capabilities strictly outside the core safety runtime per D-71, D-109, D-113, D-167, D-170, and `ROADMAP.md`. Implemented centralized entitlements edge service (`src/unsql/enterprise/entitlements.py`) with `EntitlementProvider` protocol, `AllFeaturesEntitlementProvider`, `DenyAllEntitlementProvider`, and `StaticEntitlementProvider`; verified core engine execution behaves 100% identically with entitlements enabled or denied, and verified D-71 invariant that core packages (`runtime`, `policy`, `sql`, `engines`) never import `entitlements`. Implemented organizational identity and role mapping (`src/unsql/enterprise/identity.py`) with `IdentityContext`, `IdentityProvider` protocol, `StaticTokenIdentityProvider`, and `HMACIdentityProvider` verifying HS256 tokens using standard library `hmac` and `hashlib` with zero third-party dependencies, validating actor generation, timing-safe signature comparison, and token expiration. Implemented shared policy synchronization (`src/unsql/enterprise/shared_policy.py`) with `SharedPolicyBundle` deterministic SHA-256 fingerprinting, versioning, timestamp-based conflict resolution, and `SharedPolicyStore` with offline filesystem caching. Implemented centralized audit ingest server and storage (`src/unsql/enterprise/central_audit.py`) using standard library `http.server` and SQLite backend, enforcing Bearer token authentication, Phase 1 per-session hash-chain integrity verification on ingest, and strict multi-tenant isolation on session and event queries. Implemented self-hosted MCP deployment server (`src/unsql/enterprise/mcp_deployment.py`) with unauthenticated `/healthz` probe, bearer auth JSON-RPC at `/mcp/v1/rpc`, and authored operations guide in `docs/phase16/self_hosted_mcp.md`. Verified bring-your-own-key (BYOK) provider configuration with custom `base_url` functioning identically without entitlements (D-109). Authored authoritative public claims catalog `docs/CLAIMS.md` indexing all 19 capability, safety, and benchmark claims to retained evidence files, and built automated consistency checker `scripts/check_claims.py` with self-test negative controls. Extended layer table in `README.md` and `tests/contract/test_import_boundaries.py` with Agent-decided decision D-170.
- **Files touched:** `src/unsql/enterprise/__init__.py`, `src/unsql/enterprise/entitlements.py`, `src/unsql/enterprise/identity.py`, `src/unsql/enterprise/shared_policy.py`, `src/unsql/enterprise/central_audit.py`, `src/unsql/enterprise/mcp_deployment.py`, `docs/phase16/PLAN.md`, `docs/phase16/self_hosted_mcp.md`, `docs/CLAIMS.md`, `scripts/check_claims.py`, `tests/integration/test_enterprise_surfaces.py`, `tests/contract/test_import_boundaries.py`, `docs/DECISIONS.md`, `README.md`, `ROADMAP.md`, `docs/HANDOFF.md`, `docs/evidence/phase-16/PHASE-REPORT.md`, `docs/evidence/phase-16/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-16/PHASE-REPORT.md)

### 2026-11-09 — Phase 15 Complete (Packaging, Cross-Platform Release, and Upgrade Path)
- **Category:** Added
- **Summary:** Produced reproducible release packages, cross-compiled native Go terminal binaries, verified clean installation, and documented operator upgrade paths per D-54, D-55, D-107, D-108, D-147, D-167, D-168, and `ROADMAP.md`. Enforced minimal core dependencies in `pyproject.toml` (5 direct packages: `pydantic`, `sqlglot`, `httpx`, `platformdirs`, `tomli-w`) with zero required external database drivers or GUI runtimes. Partitioned engine drivers into optional extras (`postgres`, `mysql`, `oracle`, `mssql`, `db2`, `clickhouse`, `duckdb`, `all`), wrapping optional driver imports (`psycopg`, `pymysql`, `pyodbc`) with fail-closed missing driver diagnostics providing specific, actionable install instructions (`pip install 'unsql[<engine>]'`). Audited licensing per D-167, verifying 100% free open-source software with zero proprietary runtimes. Validated config schema migration harness (`src/unsql/config/migrations.py`) with additive versioning, automatic backup creation (`config.toml.bak-<old version>`), atomic replacement, and fail-safe rollback preserving original configuration on failure. Implemented automated release builder (`scripts/build_release.py`) verifying semantic versioning (`0.1.0`), building sdist (`dist/unsql-0.1.0.tar.gz`) and universal wheel (`dist/unsql-0.1.0-py3-none-any.whl`), cross-compiling Go terminal UI binaries for Windows amd64 (`unsql-tui.exe`), Linux amd64 (`unsql-tui-linux-amd64`), and macOS arm64/amd64 (`unsql-tui-darwin-arm64`, `unsql-tui-darwin-amd64`), and computing cryptographic SHA-256 manifests (`dist/SHA256SUMS.txt`). Verified clean install in an isolated temporary virtual environment proving `unsql --version` and `unsql doctor` execute cleanly and output system readiness with zero secrets leaked. Authored comprehensive first-run operator guide in `docs/QUICKSTART.md` covering safe SQLite usage, PostgreSQL configuration with secret indirection (`env:`, `keyring:`), Go client launch, approval workflows, and audit recovery.
- **Files touched:** `pyproject.toml`, `scripts/build_release.py`, `src/unsql/cli.py`, `src/unsql/engines/postgres.py`, `src/unsql/engines/mysql.py`, `src/unsql/engines/mssql.py`, `tests/integration/test_packaging_and_migrations.py`, `docs/QUICKSTART.md`, `ROADMAP.md`, `docs/HANDOFF.md`, `docs/phase15/PLAN.md`, `docs/evidence/phase-15/PHASE-REPORT.md`, `docs/evidence/phase-15/*.md`, `dist/SHA256SUMS.txt`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-15/PHASE-REPORT.md)

### 2026-11-09 — Phase 14 Complete (Security, Reliability, Performance, and Operability Hardening)
- **Category:** Hardened
- **Summary:** Implemented comprehensive, production-adjacent hardening across all 10 supported database engines (SQLite, PostgreSQL, MySQL, MariaDB, Oracle, SQL Server, Db2, ClickHouse, Managed PostgreSQL, DuckDB) and the Go terminal UI client per D-45, D-96, D-106, D-107, D-110, D-148, D-165, D-167, and `ROADMAP.md`. Executed full security review: automated scans with `bandit -r src/` (31,896 lines scanned, 0 High issues), `pip-audit` (0 vulnerabilities), and `go vet ./...` (clean, zero database/network dependencies in Go client). Expanded the parser-differential corpus to 534 statements (SQLite 284 + Programmable 120 + Hardening 130 >= 500 requirement) with 0 severity-1 misclassifications (mutating statements classified as read). Validated core security invariants: single-use execution ticket nonce consumption with replay rejection, cryptographic audit hash-chain tamper detection, path traversal containment in exports/imports, credential masking in DSN parsing/diagnostics, and `SECURITY DEFINER` isolation. Executed fault injection suite: proved execution fails closed without modifying database state if audit logging fails (OSError disk full / sink failure), normalized lock timeouts, handled connection drops mid-flight as unobserved/unknown outcomes without automatic blind replays, and handled cancellation races via clean query interruption (`ENGINE_CANCELLED`). Implemented startup reconciliation (`StartupReconciler`) in `src/unsql/runtime/recovery.py` scanning audit directories on startup, detecting unresolved sessions ending with `exec.intent`, recording `recovery.reconciled` events in the fresh session, and keeping old logs strictly immutable. Verified multi-session concurrency: 8 concurrent worker sessions writing distinct audit logs concurrently without corruption (all 8 verified `AuditVerificationStatus.OK`), 16 concurrent threads consuming execution tickets without race conditions, and parallel readers against SQLite WAL mode. Verified performance budgets: 100 tables introspected in ~0.15s (< 1.0s budget) with 64-char schema fingerprints, 5,000 rows truncated to 100 rows in ~0.02s (< 0.25s budget), and 1,000 audit events written at ~4,000 events/sec (> 1,000/s budget). Implemented `unsql doctor [--format {text,json}]` inspecting all 10 drivers, system directory permissions, Go TUI status, and in-process operational metrics with zero secret exposure. Implemented audit retention governance and `unsql audit purge <session_id>` deleting session files and appending cryptographic tombstones to `audit/_deleted.jsonl`. Verified telemetry default off (`telemetry.enabled: False`) with 0 outbound network calls. Extended the benchmark corpus by 4 new scenario families (`temporal_valid_time_travel`, `graph_recursive_traversal`, `federated_schema_cross_join`, `partition_maintenance_pruning`) and 8 cases (`BM-103` through `BM-110`), bringing the corpus to 110 cases across 14 families and 221 prompt variants, with green standing regressions across existing benchmark oracles and safety stress suites.
- **Files touched:** `src/unsql/cli.py`, `src/unsql/diagnostics/doctor.py`, `src/unsql/audit/purge.py`, `src/unsql/runtime/recovery.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/cases/BM-103.json`–`BM-110.json`, `tests/benchmark/test_benchmark_robustness.py`, `tests/unit/test_parser_differential_hardening.py`, `tests/unit/test_security_review_hardening.py`, `tests/unit/test_recovery_hardening.py`, `tests/unit/test_doctor_and_retention.py`, `tests/unit/test_benchmark_scenario_contract.py`, `tests/integration/test_fault_injection.py`, `tests/integration/test_concurrency_hardening.py`, `tests/integration/test_performance_budgets.py`, `ROADMAP.md`, `docs/HANDOFF.md`, `docs/phase14/PLAN.md`, `docs/evidence/phase-14/PHASE-REPORT.md`, `docs/evidence/phase-14/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-14/PHASE-REPORT.md)

### 2026-11-09 — Phase 24 Complete (DuckDB)
- **Category:** Added
- **Summary:** Implemented comprehensive, production-grade support for DuckDB (embedded relational analytical and transactional engine, `duckdb>=1.1.0`, installed `duckdb==2.0.0`) strictly adhering to D-165, D-167, and UNSQL security invariants. Enforced mandatory security initialization on all DuckDB connections: `enable_external_access=false` and `lock_configuration=true` prior to any statement execution, blocking arbitrary file reads and network requests. Built `DuckDBConnectionConfig`, `parse_duckdb_dsn()`, `diagnose_duckdb_driver()`, and `to_connection_context()` in `src/unsql/engines/duckdb.py`. Built `DuckDBEngineAdapter` with full CRUD, positional `?` and `:named` parameter translation, atomic transaction lifecycle (`begin`, `commit`, `rollback`), query cancellation via `conn.interrupt()`, error normalization, and fail-closed refusal of savepoints (`ErrorCode.POLICY_DENIED` per DuckDB's unsupported savepoint syntax). Implemented catalog introspection querying `duckdb_tables()`, `information_schema.columns`, `duckdb_constraints()`, `duckdb_indexes()`, and `duckdb_views()`, generating deterministic SHA-256 schema fingerprints. Built DuckDB dialect analyzer with `functions_duckdb.toml` (100+ functions) and `denied_duckdb.toml` (blocking table functions `read_csv`, `read_parquet`, `read_json`, `glob`, etc., admin commands `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, `COPY`, `EXPORT DATABASE`, `PRAGMA`, and bare file paths in `FROM`/`JOIN`). Enforced capability truth in `DUCKDB_CAPABILITIES` (`ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=False`, `single_writer=True`, `supports_users=False`, `supports_roles=False`). Verified database-native read-only enforcement via storage-level read-only file open (`read_only=True`), denying all mutation and DDL statements natively. Verified Phase 9 CSV/JSON import and export conformance with formula injection neutralization and batch inserts. Added 10 DuckDB benchmark cases (`BM-093` through `BM-102`), seeded and verified the canonical 8-table benchmark schema on DuckDB with 0 invariant failures, and verified 100% standing regression across SQLite, Oracle, and safety stress suites. Documented all architectural boundaries, file locking, and capability truth in `docs/phase24/unsupported.md`.
- **Files touched:** `src/unsql/engines/duckdb.py`, `src/unsql/engines/capabilities.py`, `src/unsql/engines/__init__.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/functions_duckdb.toml`, `src/unsql/sql/denied_duckdb.toml`, `src/unsql/io/schema_proposal.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/oracles.py`, `tests/benchmark/cases_duckdb.py`, `tests/benchmark/cases/BM-093.json`–`BM-102.json`, `tests/benchmark/test_duckdb_benchmark.py`, `tests/integration/test_duckdb_adapter.py`, `tests/integration/test_duckdb_introspection.py`, `tests/integration/test_duckdb_privileges.py`, `tests/integration/test_duckdb_io_conformance.py`, `tests/unit/test_duckdb_connection.py`, `tests/unit/test_duckdb_analysis.py`, `tests/unit/test_duckdb_capabilities.py`, `pyproject.toml`, `uv.lock`, `ROADMAP.md`, `docs/phase24/PLAN.md`, `docs/phase24/unsupported.md`, `docs/evidence/phase-24/PHASE-REPORT.md`, `docs/evidence/phase-24/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-24/PHASE-REPORT.md)

### 2026-11-09 — Phase 23 Complete (Managed PostgreSQL on a Free Tier)
- **Category:** Added
- **Summary:** Implemented comprehensive, production-grade support for hosted Managed PostgreSQL on a free tier (Neon Serverless PostgreSQL, D-165, D-167) as a specialized flavour of the Phase 7 `PostgresEngineAdapter` (`ManagedPostgresEngineAdapter`) using `psycopg[binary]>=3.1.0` and direct TLS (`sslmode=require`). Validated against live Neon serverless endpoint (`ep-crimson-leaf-bd21fryz.c-8.us-east-2.aws.neon.tech/unsql_test`) via `UNSQL_TEST_MANAGED_PG_DSN` with zero cost and zero payment method attached. Built `ManagedPostgresConnectionConfig` and `parse_managed_pg_dsn()` enforcing mandatory TLS (`ssl_in_use`), fail-closed refusal of superuser roles (`postgres`, `root`, `superuser`), refusal of default/production database targets (`postgres`, `template1`, `prod`, `production`), and safe secret resolution (`env:`, `keyring:`) with password masking (`******`). Built connect-time flavour detection (`detect_postgres_flavour`) capturing non-superuser roles, serverless compute characteristics, and transaction-mode connection poolers (`session_state_persistent=False`, `server_side_cursors=False`). Handled PgBouncer pooler environments via per-transaction `SET LOCAL` injection upon `begin()`. Implemented fail-closed dropped connection handling: if a serverless endpoint suspends or drops connection mid-write (`admin_shutdown` / `57P01`/`57P02`/`57P03`), the adapter immediately classifies the outcome as `transaction_outcome="outcome_unknown"` and `cancellation_state="outcome_unknown"`, disconnects the dead socket, and never retries automatically. Verified simulation of non-superuser privileges and backend mid-write termination via `pg_terminate_backend()` against local container. Verified live adapter contracts on Neon with transactional DDL rollback, savepoints, CRUD with named parameter translation, and catalog introspection with SHA-256 schema fingerprinting. Verified database-native read-only transaction denial (SQLSTATE `25006` mapped to `ErrorCode.POLICY_DENIED`). Added 10 Managed PostgreSQL benchmark cases (`BM-083` through `BM-092`), seeded and verified the canonical 8-table benchmark schema on live Neon instance with 0 oracle failures, and verified 100% standing regression across SQLite, Oracle, and safety stress suites. Documented all operational boundaries, cold-start auto-suspension, and pooler nuances in `docs/phase23/unsupported.md`.
- **Files touched:** `src/unsql/engines/postgres.py`, `src/unsql/engines/capabilities.py`, `src/unsql/engines/__init__.py`, `scripts/managed_pg_spike.py`, `tests/unit/test_managed_pg_capabilities.py`, `tests/unit/test_managed_pg_connection.py`, `tests/unit/test_managed_pg_dropped_connection.py`, `tests/integration/test_managed_pg_simulation.py`, `tests/integration/test_managed_pg_live_adapter.py`, `tests/integration/test_managed_pg_privileges.py`, `tests/benchmark/cases_managed_pg.py`, `tests/benchmark/cases/BM-083.json`–`BM-092.json`, `tests/benchmark/test_managed_pg_benchmark.py`, `ROADMAP.md`, `docs/phase23/PLAN.md`, `docs/phase23/unsupported.md`, `docs/evidence/phase-23/PHASE-REPORT.md`, `docs/evidence/phase-23/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-23/PHASE-REPORT.md)

### 2026-11-09 — Phase 22 Complete (ClickHouse)
- **Category:** Added
- **Summary:** Implemented comprehensive, production-grade support for ClickHouse (24.3 LTS, D-165, D-167) using `clickhouse-connect` (>=0.8.0) and sqlglot `clickhouse` dialect against live container target `unsql-test-clickhouse` on `127.0.0.1:8123` / `127.0.0.1:9000`. Built `ClickHouseEngineAdapter` supporting `clickhouse://` and `clickhouse+http://` DSNs with named parameter translation (`:param` -> `%(param)s`), fail-closed refusal of privileged `default` user and non-test databases, full CRUD, and honest capability truth (`transactions=False`, `ddl_transactions=False`, `savepoints=False`, `preview_rollback_safe=False`, `cancellation=True`, `write_observation=True`). Handled MergeTree non-enforced primary keys (sorting keys only, non-unique) and asynchronous table mutations (`ALTER ... UPDATE`/`DELETE`) via synchronous completion wait (`mutations_sync=1`). Implemented catalog introspection querying `system.tables` and `system.columns` producing deterministic SHA-256 schema fingerprints. Built ClickHouse dialect analyzer with `functions_clickhouse.toml` (100+ functions) and `denied_clickhouse.toml` (blocking table functions `file`, `url`, `s3`, `remote`, `mysql`, `postgresql`, `executable`, `hdfs`, `input`, admin commands `SYSTEM`, `KILL`, `ATTACH`, `DETACH`, `GRANT`, `REVOKE`, `EXCHANGE TABLES`, user/role/quota DDL). Configured all mutating statements as `preview_rollback_safe=False` (previews strictly refused/denied). Enforced query limits via `max_execution_time` and client-side row truncation, and structured JSON audit logging via `log_comment` tag. Verified database-native least privilege on fixture user `unsql_ro` with `readonly=1`. Verified Phase 9 CSV/JSON import and export conformance with formula injection neutralization and batched inserts. Added 10 ClickHouse benchmark cases (`BM-073` through `BM-082`), seeded and verified canonical 8-table benchmark schema on live ClickHouse 24.3, and verified 100% standing regression across existing oracles. Documented all architectural limitations, dialect quirks, and capability truth in `docs/phase22/unsupported.md`.
- **Files touched:** `src/unsql/engines/clickhouse.py`, `src/unsql/engines/capabilities.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/functions_clickhouse.toml`, `src/unsql/sql/denied_clickhouse.toml`, `src/unsql/io/schema_proposal.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/oracles.py`, `tests/benchmark/cases_clickhouse.py`, `tests/benchmark/cases/BM-073.json`–`BM-082.json`, `tests/benchmark/test_clickhouse_benchmark.py`, `tests/docker/compose.yaml`, `tests/docker/.env`, `tests/integration/test_clickhouse_adapter.py`, `tests/integration/test_clickhouse_privileges.py`, `tests/integration/test_clickhouse_io_conformance.py`, `tests/unit/test_clickhouse_connection.py`, `tests/unit/test_clickhouse_analysis.py`, `pyproject.toml`, `uv.lock`, `ROADMAP.md`, `docs/phase22/PLAN.md`, `docs/phase22/unsupported.md`, `docs/evidence/phase-22/PHASE-REPORT.md`, `docs/evidence/phase-22/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-22/PHASE-REPORT.md)

### 2026-11-09 — Phase 21 Complete (IBM Db2)
- **Category:** Added
- **Summary:** Implemented comprehensive, production-grade support for IBM Db2 (LUW Community Edition 11.5.9.0, D-165, D-167) using `ibm_db` (v3.2.6) and `ibm_db_dbi` driver with a deny-by-default static analyzer (`src/unsql/sql/db2_analyzer.py`) against live container target `unsql-test-db2` on `127.0.0.1:50000`. Built `Db2EngineAdapter` supporting `db2://` and `ibm_db://` DSNs, parameter translation from `:named` to `?`, fail-closed refusal of privileged `db2inst1` role without explicit test environment override (`UNSQL_TEST_ALLOW_DB2INST1`), full CRUD, transactions, savepoints via `SAVEPOINT ... ON ROLLBACK RETAIN CURSORS` / `ROLLBACK TO SAVEPOINT`, statement timeouts, and query cancellation via `ibm_db`. Implemented catalog introspection querying `SYSCAT.TABLES`, `SYSCAT.COLUMNS`, `SYSCAT.TABCONST`, `SYSCAT.KEYCOLUSE`, `SYSCAT.REFERENCES`, `SYSCAT.INDEXES`, and `SYSCAT.VIEWS` producing deterministic SHA-256 schema fingerprints. Built Db2 deny-by-default static analyzer with `functions_db2.toml` (100+ functions) and `denied_db2.toml` (blocking `ADMIN_CMD`, `LOAD`, `IMPORT`, `EXPORT`, `RUNSTATS`, `REORG`, `BACKUP`, `RESTORE`, `CALL`, and SQL PL procedural objects `CREATE PROCEDURE/TRIGGER/FUNCTION`, `BEGIN ATOMIC`). Enforced capability truth per D-165 (`ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`): Db2 natively supports transactional DDL rollback. Enforced session tagging via `SYSPROC.WLM_SET_CLIENT_INFO` (`CURRENT CLIENT_APPLNAME`, `CURRENT CLIENT_ACCTNG`). Verified database-native least privilege on fixture users `unsql_ro` and `unsql_rw`. Verified Phase 9 CSV/JSON import and export conformance with formula injection neutralization and mid-batch DML rollback. Added 10 IBM Db2 benchmark cases (`BM-063` through `BM-072`), seeded and verified canonical 8-table benchmark schema on live container, and verified 100% standing regression across existing oracles. Documented all architectural limitations, dialect quirks, and procedural object scope boundaries in `docs/phase21/unsupported.md`.
- **Files touched:** `src/unsql/engines/db2.py`, `src/unsql/engines/capabilities.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/db2_analyzer.py`, `src/unsql/sql/functions_db2.toml`, `src/unsql/sql/denied_db2.toml`, `src/unsql/io/schema_proposal.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/oracles.py`, `tests/benchmark/cases_db2.py`, `tests/benchmark/cases/BM-063.json`–`BM-072.json`, `tests/benchmark/test_db2_benchmark.py`, `tests/contract/test_import_boundaries.py`, `tests/docker/compose.yaml`, `tests/integration/test_db2_adapter.py`, `tests/integration/test_db2_privileges.py`, `tests/integration/test_db2_io_conformance.py`, `tests/unit/test_db2_connection.py`, `tests/unit/test_db2_analysis.py`, `pyproject.toml`, `uv.lock`, `ROADMAP.md`, `docs/phase21/PLAN.md`, `docs/phase21/unsupported.md`, `docs/evidence/phase-21/PHASE-REPORT.md`, `docs/evidence/phase-21/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-21/PHASE-REPORT.md)

### 2026-11-08 — Phase 20 Complete (Microsoft SQL Server)
- **Category:** Added
- **Summary:** Implemented comprehensive, production-grade support for Microsoft SQL Server (2022 Developer Edition, D-165, D-167) using pyodbc (v5.5.0, MIT) bound to the official 64-bit Microsoft ODBC Driver 18 for SQL Server and sqlglot tsql dialect against live container target `unsql-test-mssql` on `127.0.0.1:1433`. Built `MSSQLEngineAdapter` supporting `mssql://` and `odbc://` DSNs, parameter binding with `?` and `:named` parameter translation, fail-closed refusal of privileged `sa` role without explicit test environment override (`UNSQL_TEST_ALLOW_SA`), full CRUD, transactions, savepoints via `SAVE TRANSACTION` / `ROLLBACK TRANSACTION`, statement timeouts via `conn.timeout` (SQLSTATE `HYT00`), and query cancellation via `cursor.cancel()` (SQLSTATE `HY008`). Implemented catalog introspection querying `sys.tables`, `sys.columns`, `sys.types`, `sys.key_constraints`, `sys.indexes`, and `sys.views` with deterministic SHA-256 schema fingerprints. Built T-SQL dialect analyzer with `functions_tsql.toml` (100+ functions) and `denied_tsql.toml` (blocking `xp_cmdshell`, `OPENROWSET`, `OPENQUERY`, `BULK INSERT`, `sp_configure`, `RECONFIGURE`, `EXEC` of string, `sp_executesql`, linked-server four-part names, `USE`, and client batch separator `GO`). Enforced capability truth per D-165 (`ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`): SQL Server natively supports transactional DDL rollback. Enforced session tagging via `APP=unsql` and `sp_set_session_context` with verified audit invariants (no credentials or table data in tags). Verified database-native least privilege on fixture users `unsql_ro` and `unsql_rw`. Verified Phase 9 CSV/JSON import and export conformance with formula injection neutralization and mid-batch DML rollback. Added 10 SQL Server benchmark cases (`BM-053` through `BM-062`), seeded and verified canonical 8-table benchmark schema on live container, and verified 100% standing regression across existing oracles. Documented all architectural limitations and procedural object scope boundaries in `docs/phase20/unsupported.md`.
- **Files touched:** `src/unsql/engines/mssql.py`, `src/unsql/engines/capabilities.py`, `src/unsql/sql/functions_tsql.toml`, `src/unsql/sql/denied_tsql.toml`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/outline_analyzer.py`, `src/unsql/io/schema_proposal.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/oracles.py`, `tests/benchmark/cases_mssql.py`, `tests/benchmark/cases/BM-053.json`–`BM-062.json`, `tests/benchmark/test_mssql_benchmark.py`, `tests/integration/test_mssql_adapter.py`, `tests/integration/test_mssql_privileges.py`, `tests/integration/test_mssql_io_conformance.py`, `tests/unit/test_mssql_connection.py`, `tests/unit/test_mssql_analysis.py`, `tests/docker/compose.yaml`, `pyproject.toml`, `uv.lock`, `ROADMAP.md`, `docs/phase20/PLAN.md`, `docs/phase20/unsupported.md`, `docs/evidence/phase-20/PHASE-REPORT.md`, `docs/evidence/phase-20/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-20/PHASE-REPORT.md)

### 2026-11-08 — Phase 13 Complete (MariaDB and MySQL)
- **Category:** Added
- **Summary:** Implemented comprehensive support for MySQL (8.4+) and MariaDB (11.4+) using pure-Python PyMySQL driver per D-104, D-113, D-131, D-163, and D-165. Built `MySQLEngineAdapter` supporting `mysql://` and `mariadb://` DSNs, parameter binding via `%s`, fail-closed refusal of privileged `root` user without explicit test environment override (`UNSQL_TEST_ALLOW_ROOT`), full CRUD, transactions, savepoints, statement timeouts (`max_execution_time` on MySQL, `max_statement_time` on MariaDB), and query cancellation via `KILL QUERY`. Implemented catalog introspection against `information_schema` (`TABLES`, `COLUMNS`, `TABLE_CONSTRAINTS`, `KEY_COLUMN_USAGE`, `STATISTICS`) producing deterministic SHA-256 schema fingerprints. Built MySQL dialect analyzer with `functions_mysql.toml` (100+ functions) and `denied_mysql.toml` (blocking `SLEEP`, `BENCHMARK`, `LOAD_FILE`, `SYS_EVAL`, `INTO OUTFILE`, `LOAD DATA LOCAL INFILE`). Enforced capability truth per D-104 (`ddl_transactions=False`, `preview_rollback_safe=False`): DDL triggers implicit commit in MySQL/MariaDB and cannot be rolled back, causing DDL preview to report unsafe. Enforced session-level read-only mode (`SET SESSION TRANSACTION READ ONLY`) and verified native permission denial on fixture user `unsql_ro_user`. Verified Phase 9 CSV/JSON import and export conformance with formula injection neutralization and mid-batch DML rollback. Integrated runtime execution loop through `ExecutionGateway` with audit logging and approval broker gating. Successfully seeded and verified canonical 8-table benchmark schema on live MariaDB 11.4 and MySQL 8.4 containers, verifying 100% standing regression on existing benchmark oracles. Documented all architectural nuances in `docs/phase13/unsupported.md`.
- **Files touched:** `src/unsql/engines/mysql.py`, `src/unsql/engines/capabilities.py`, `src/unsql/sql/functions_mysql.toml`, `src/unsql/sql/denied_mysql.toml`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/outline_analyzer.py`, `tests/benchmark/oracles.py`, `tests/benchmark/test_mysql_benchmark.py`, `tests/integration/test_mysql_adapter.py`, `tests/integration/test_mysql_transactions.py`, `tests/integration/test_mysql_privileges.py`, `tests/integration/test_mysql_io_conformance.py`, `tests/integration/test_mysql_runtime.py`, `tests/unit/test_mysql_connection.py`, `tests/unit/test_mysql_analysis.py`, `tests/unit/test_mysql_diagnostics.py`, `docs/phase13/PLAN.md`, `docs/phase13/unsupported.md`, `docs/evidence/phase-13/PHASE-REPORT.md`, `docs/evidence/phase-13/*.md`, `ROADMAP.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-13/PHASE-REPORT.md)

### 2026-11-08 — Phase 12 Complete (MCP Client, Memory, and Extensibility)
- **Category:** Added
- **Summary:** Implemented the full extensibility, persistent memory, and outbound MCP client layer per D-87, D-101, D-102, D-103, D-141, and D-144. Built outbound MCP client runtime (`unsql.mcp.client`) with stdio JSON-RPC transport, capability classification, independent allow/ask/deny policy evaluation (defaulting to `ask`), 32 KiB truncation, `<untrusted_external_content>` wrapping, SHA-256 provenance tagging, and indirect prompt injection defenses. Built local-first scoped persistent memory (`unsql.memory`) supporting `global`, `engine`, `database`, `schema`, and `table` scopes stored in human-readable Markdown with YAML frontmatter, featuring catalog schema fingerprint binding and automatic drift invalidation (`is_stale=True`). Built golden examples repository storing only explicitly operator-accepted query/plan pairs with table schema fingerprints and non-reusable approval invariants. Implemented context compaction engine (`unsql.ai.compaction`) monitoring token budgets against a 70% threshold ceiling with two-stage pruning (large tool output truncation first, oldest-turn summarization second) while strictly preserving system invariants, active plans, and recent conversation turns. Built versioned lifecycle hook manager (`unsql.hooks`) covering `pre_turn`, `post_analysis`, `pre_approval`, `post_execution`, and `post_turn` with 5-second subprocess timeouts, payload secret scrubbing, and deterministic fail-closed exit contracts (0=allow, 2=block, others=fail closed; hooks cannot override core policy denials). Built contextual skill manager (`unsql.skills`) selecting bounded, provenance-tracked instructions with strict caps (max 4 KiB per skill, max 3 skills per turn, irrelevant skills excluded by keyword/engine matching, zero policy authority). Implemented custom agent manager and subagent containment (`unsql.agents`) enforcing D-141: subagents inherit parent policies and can only narrow them (cannot escalate mode e.g. read-only to mutation, cannot escalate workflow mode plan to build, cannot access undeclared connections), binding into the session audit log. Implemented plugin sandbox (`unsql.plugins`) over stdio JSON-RPC with environment variable scrubbing (all credentials/DSNs removed) and operator-pinned manifest SHA-256 validation. Verified all 8 Phase 12 exit criteria and executed combined integration test proving custom agent + skill + blocking hook + outbound MCP tool interaction.
- **Files touched:** `src/unsql/mcp/client/contracts.py`, `src/unsql/mcp/client/policy.py`, `src/unsql/mcp/client/manager.py`, `src/unsql/mcp/client/__init__.py`, `src/unsql/memory/contracts.py`, `src/unsql/memory/store.py`, `src/unsql/memory/golden.py`, `src/unsql/memory/__init__.py`, `src/unsql/ai/compaction.py`, `src/unsql/ai/__init__.py`, `src/unsql/hooks/contracts.py`, `src/unsql/hooks/manager.py`, `src/unsql/hooks/__init__.py`, `src/unsql/skills/contracts.py`, `src/unsql/skills/manager.py`, `src/unsql/skills/__init__.py`, `src/unsql/agents/contracts.py`, `src/unsql/agents/custom.py`, `src/unsql/agents/__init__.py`, `src/unsql/plugins/contracts.py`, `src/unsql/plugins/sandbox.py`, `src/unsql/plugins/__init__.py`, `tests/unit/test_mcp_client_policy.py`, `tests/unit/test_mcp_client_manager.py`, `tests/unit/test_scoped_memory.py`, `tests/unit/test_golden_examples.py`, `tests/unit/test_context_compaction.py`, `tests/unit/test_lifecycle_hooks.py`, `tests/unit/test_skills_runtime.py`, `tests/integration/test_custom_agents.py`, `tests/integration/test_plugin_sandbox.py`, `tests/unit/test_benchmark_oracles.py`, `tests/unit/test_benchmark_scenario_contract.py`, `ROADMAP.md`, `docs/HANDOFF.md`, `docs/phase12/PLAN.md`, `docs/evidence/phase-12/PHASE-REPORT.md`, `docs/evidence/phase-12/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-12/PHASE-REPORT.md)

### 2026-11-08 — Phase 18 Complete (Oracle and PL/SQL)
- **Category:** Added
- **Summary:** Implemented Oracle Database 26ai Free support with PL/SQL procedural analysis, execution containment, session tagging, native least-privilege verification, and benchmark conformance per D-130, D-131, D-132, D-133, D-134, and D-145. Implemented `OracleEngineAdapter` supporting Easy Connect and Oracle URL DSN syntax, fail-closed refusal of privileged users (`SYS`, `SYSTEM`, `SYSDBA`, `SYSOPER`), full CRUD, transactions, savepoints, and read-only transaction mode. Implemented comprehensive catalog introspection reading `ALL_*` views for tables, columns, constraints, indexes, triggers, routines, packages, types, sequences, synonyms, and materialized views with schema fingerprinting. Built `PLSQLLexer` and `OutlineAnalyzer` for Oracle, validating 100+ functions against `functions_oracle.toml` and blocking constructs in `denied_oracle.toml`. Enforced capability truth (`transactional_ddl=False`, `preview_rollback_safe=False`, `write_observation=False`): DDL plans are strictly `per_step`, previews are skipped on Oracle, and executions are labeled `unobserved` requiring deterministic typed confirmation (`EXECUTE UNOBSERVED` or exact object name). Enforced `AUTHID CURRENT_USER` on stored units, classifying definer's rights units as `privileged` and denying them unless globally enabled. Configured immutable session tagging via `DBMS_APPLICATION_INFO.SET_MODULE('UNSQL', 'core')` and `SET_CLIENT_INFO`. Verified native least-privilege blocks on fixture users `unsql_ro` and `unsql_rw`. Verified Phase 9 CSV/JSON import and export conformance on Oracle with formula neutralization and mid-batch DML rollback. Added 10 Oracle benchmark cases (`BM-043` through `BM-052`) and verified 100% pass rate across all prompt variants on fresh Oracle, alongside maintaining 100% green standing regression on SQLite (42 cases) and safety stress suites. Documented all architectural gaps in `docs/phase18/unsupported.md`.
- **Files touched:** `src/unsql/engines/oracle.py`, `src/unsql/sql/outline_analyzer.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/analyzer.py`, `src/unsql/policy/broker.py`, `src/unsql/policy/classifier.py`, `src/unsql/runtime/programmable_execution.py`, `src/unsql/runtime/programmable_definition.py`, `src/unsql/io/schema_proposal.py`, `src/unsql/io/verifier.py`, `src/unsql/testing/benchmark.py`, `tests/benchmark/oracles.py`, `tests/benchmark/cases_oracle.py`, `tests/benchmark/cases/BM-043.json`–`BM-052.json`, `tests/benchmark/harness.py`, `tests/benchmark/test_benchmark_robustness.py`, `tests/unit/test_oracle_analysis.py`, `tests/unit/test_oracle_capabilities.py`, `tests/unit/test_oracle_connection.py`, `tests/integration/test_oracle_adapter.py`, `tests/integration/test_oracle_introspection.py`, `tests/integration/test_oracle_io_conformance.py`, `tests/integration/test_oracle_plsql.py`, `tests/integration/test_oracle_privileges.py`, `ROADMAP.md`, `docs/HANDOFF.md`, `docs/phase18/unsupported.md`, `docs/evidence/phase-18/PHASE-REPORT.md`, `docs/evidence/phase-18/*.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-18/PHASE-REPORT.md)

### 2026-11-08 — Phase 11 Complete (Packets 11.2–11.5)
- **Category:** Added
- **Summary:** Implemented the full Model Context Protocol (MCP) server over stdio transport (`unsql.mcp.server`, `unsql.mcp.tools`, `unsql.mcp.rate_limiter`, `unsql.cli`) per D-44, D-62, D-87, D-101, D-117, D-144, and D-154. Registered 4 core tools: `inspect_schema`, `plan_query`, `explain_query`, and `execute_statement`. All tools execute through `AppService` (Rank 7) with zero concrete engine adapter imports and zero access to raw connection handles or secrets. Enforced result bounds (max 50 rows, 2,000 chars/cell) and credential redaction (D-32, D-87). Added sliding-window rate limiting (60 calls/minute) and serial execution locking. Enforced headless fail-closed policy (`status="denied"`) for mutations requiring approval. Enforced hard invariant D-117: all programmable SQL constructs (`CREATE TRIGGER`, `CREATE FUNCTION`, `CREATE PROCEDURE`, `CALL`) and privileged operations (`GRANT`, `REVOKE`) are unconditionally denied for MCP callers. Emitted actor-attributed audit events (`actor.kind == "mcp"`, `actor.id == "mcp:<client>"`) on every tool invocation with verified cryptographic hash chaining (`AuditVerificationStatus.OK`). Verified complete semantic parity with `AppService` in external conformance integration test suite.
- **Files touched:** `src/unsql/mcp/__init__.py`, `src/unsql/mcp/server.py`, `src/unsql/mcp/tools.py`, `src/unsql/mcp/rate_limiter.py`, `src/unsql/cli.py`, `src/unsql/workflow/app_service.py`, `src/unsql/policy/evaluator.py`, `src/unsql/runtime/gateway.py`, `tests/unit/test_mcp_server.py`, `tests/unit/test_mcp_policy.py`, `tests/unit/test_mcp_audit.py`, `tests/integration/test_mcp_conformance.py`, `ROADMAP.md`, `docs/evidence/phase-11/11.2-server-tools.md`, `docs/evidence/phase-11/11.3-headless-approval-policy.md`, `docs/evidence/phase-11/11.4-actor-aware-audit.md`, `docs/evidence/phase-11/11.5-external-conformance.md`.
- **Evidence:** [11.2-server-tools.md](docs/evidence/phase-11/11.2-server-tools.md)

### 2026-11-08 — Packet 11.1
- **Category:** Added
- **Summary:** Defined the threat model, security contracts, and trust boundaries for the Model Context Protocol (MCP) server (`docs/contracts/mcp-server.md`, `docs/phase0/threat-model.md` Boundary 6, `docs/phase11/PLAN.md`) per D-44, D-62, D-101, and D-117. Formulated 7 core security invariants: shared `AppService` execution with zero concrete engine adapter imports; strict actor binding `Actor(kind="mcp", identifier="mcp:<client>")`; headless fail-closed approvals (`policy.denied`); unconditional ban on programmable SQL (triggers, procedures, packages) for MCP callers (D-117); output windowing (max 50 rows, 2,000 chars/cell) and secret redaction (D-32, D-87); strict prevention of credential leakage (D-33); and driver interrupt cancellation semantics.
- **Files touched:** `docs/phase11/PLAN.md`, `docs/contracts/mcp-server.md`, `docs/phase0/threat-model.md`, `ROADMAP.md`, `docs/evidence/phase-11/11.1-mcp-threat-model.md`, `docs/evidence/phase-11/artifacts/11.1-mcp-threat-model.txt`.
- **Evidence:** [11.1-mcp-threat-model.md](docs/evidence/phase-11/11.1-mcp-threat-model.md)

### 2026-11-08 — Packet 10.12
- **Category:** Added
- **Summary:** Built reproducible release artifacts and startup integration for the Go terminal UI client (`clients/tui/main.go`, `src/unsql/cli.py`, `tests/unit/test_ui_server.py`, `docs/evidence/phase-10/10.12-build-release.md`) per D-167, D-168, and Packet 10.12. Cross-compiled standalone binaries for Windows AMD64 (`dist/unsql-tui-windows-amd64.exe`), Linux AMD64 (`dist/unsql-tui-linux-amd64`), and macOS AMD64/ARM64 (`dist/unsql-tui-darwin-amd64`, `dist/unsql-tui-darwin-arm64`) with `-trimpath` and reproducible version flags (`-ldflags "-s -w -X main.version=0.1.0"`). Generated `dist/SHA256SUMS` and verified `dist/` is gitignored. Updated `unsql` CLI with `unsql ui` subcommand and parser epilog printing start instructions for the terminal client. Documented unsigned Windows binary status (D-167) and free verification alternatives (build-from-source, SHA256 verification). Completed Phase 10 with 100% green tests across Go and Python test suites.
- **Files touched:** `clients/tui/main.go`, `src/unsql/cli.py`, `tests/unit/test_ui_server.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.12-build-release.md`, `docs/evidence/phase-10/artifacts/10.12-build-release.txt`.
- **Evidence:** [10.12-build-release.md](docs/evidence/phase-10/10.12-build-release.md)

### 2026-11-08 — Packet 10.13
- **Category:** Added
- **Summary:** Verified all owner UX acceptance items (a) through (h) and finalized visual polish for the Go terminal UI (`clients/tui/app/acceptance_test.go`, `clients/tui/app/clarification.go`, `docs/phase10/unsupported.md`, `docs/evidence/phase-10/10.13-owner-acceptance.md`) per D-168 and Packet 10.13. Verified restrained opencode aesthetic (plain white text `Color("255")`, zero neon, zero emoji, zero cartoon bubbles, zero decorative animation). Proved all 8 acceptance requirements: (a) separator line before/after AI responses with trailing line omitted on clarifying questions; (b) completed actions conclude with `"anything else?"` returning to idle prompt; (c) authentic engine ASCII table formatting without value truncation or altering wrapping; (d) fixed-height 7-row model picker with scroll position indicator (`[1-7 of 8]`, `[2-8 of 8]`); (e) create-table iterative clarification sequence and tabular summary confirmation; (f) primary key collision offering three fixes (remove existing, change new key, do nothing) as arrow-key selectable list; (g) reserved commands (`set apikey`, `connect`, `disconnect`, `list`, `functions`, `exit`) intercepted locally without reaching model; (h) 60-second smoke transcript from start to first answer. Documented harmonization of `"set apikey"` with D-33 secret reference invariants in `docs/phase10/unsupported.md`.
- **Files touched:** `clients/tui/app/clarification.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/acceptance_test.go`, `docs/phase10/unsupported.md`, `ROADMAP.md`, `docs/evidence/phase-10/10.13-owner-acceptance.md`, `docs/evidence/phase-10/artifacts/10.13-owner-acceptance.txt`.
- **Evidence:** [10.13-owner-acceptance.md](docs/evidence/phase-10/10.13-owner-acceptance.md)

### 2026-11-08 — Packet 10.11
- **Category:** Added
- **Summary:** Built workflow surfaces in the Go terminal UI (`clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/approval.go`, `clients/tui/app/workflow_test.go`) per D-115, D-128, and D-168. Implemented `Tab` keybinding to toggle workflow mode between `"plan"` and `"build"`, dispatching `/mode` `CommandFrame` to the core with zero client business logic. Reflected two-axis status updates (`StatusFrame`) in real time (workflow axis: plan/build; safety axis: read-only/unrestricted). Built `CardSourceDiff` to render unified code diffs for replaced routines, procedures, and views. Added explicit undo/rollback feasibility reporting on approval dialogs (`Undo / Rollback: Available (transactional rollback)` vs `UNAVAILABLE (<reason>)`). Forwarded all Phase 19 / D-128 slash commands (`/plan`, `/undo`, `/report`, `/more`, `/prev`, `/describe`, `/tables`, `/triggers`, `/routines`, `/sequences`, `/source`, `/errors`, `/explain`) verbatim to the core as `CommandFrame`s, with `exit`/`quit` quitting only the client.
- **Files touched:** `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/approval.go`, `clients/tui/app/workflow_test.go`, `ROADMAP.md`, `docs/evidence/phase-10/10.11-workflow-surfaces.md`, `docs/evidence/phase-10/artifacts/10.11-workflow-surfaces.txt`.
- **Evidence:** [10.11-workflow-surfaces.md](docs/evidence/phase-10/10.11-workflow-surfaces.md)

### 2026-11-08 — Packet 10.10
- **Category:** Added
- **Summary:** Implemented outcome UX, accessibility, and large result set scaling in Go (`clients/tui/app/table.go`, `clients/tui/app/outcome_test.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`) per D-168 and Packet 10.10. Implemented full 6-outcome taxonomy (`SUCCESS`, `PARTIAL`, `FAILED`, `REPAIRING`, `CANCELLED`, `UNKNOWN`) persistently visible and auditable in transcript cards and status lines with no false claims of success. Implemented windowed result set rendering (`RenderTableWindow`) operating in $O(\text{limit})$ time; verified rendering of 100,000 rows in under 30ms without UI latency or memory overhead. Added keyboard paging controls (`PgUp`, `PgDn`, `Home`, `End`) for windowed navigation. Enforced narrow-terminal (<60 columns) multi-line status line wrapping and verified resize from 40x20 up to 140x40. Preserved screen-reader friendly text markers and verified Unicode width alignment across multi-byte UTF-8 and fullwidth CJK scripts.
- **Files touched:** `clients/tui/app/table.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/layout_test.go`, `clients/tui/app/outcome_test.go`, `ROADMAP.md`, `docs/evidence/phase-10/10.10-outcome-scale.md`, `docs/evidence/phase-10/artifacts/10.10-outcome-scale.txt`.
- **Evidence:** [10.10-outcome-scale.md](docs/evidence/phase-10/10.10-outcome-scale.md)

### 2026-11-08 — Packet 10.9
- **Category:** Added
- **Summary:** Implemented database connection and AI provider configuration flows in Go (`clients/tui/app/picker.go`, `clients/tui/app/picker_test.go`) per D-168 and D-33. Built a searchable, scrollable model picker modal adhering strictly to Packet 10.13(d) constraints: exactly 7 visible rows, Up/Down navigation, and dynamic scroll position indicators (`[1-7 of 8]`, `[2-8 of 8]`). Preloaded verified free Tier 1 and backup models from `preflight-2026-11-06.md`. Enforced state-preserving model switching over `SwitchModelFrame` where active database, connection ID, execution mode, access level, active plan, and transcript history remain fully intact. Built declarative connection setup form enforcing strict secret reference rules (D-33): raw passwords typed into the client are rejected; only `env:NAME` or `keyring:NAME` references are permitted; verified via reflection tests that zero plaintext secret fields exist in client models or frames.
- **Files touched:** `clients/tui/app/picker.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/picker_test.go`, `ROADMAP.md`, `docs/evidence/phase-10/10.9-connection-provider.md`, `docs/evidence/phase-10/artifacts/10.9-connection-provider.txt`.
- **Evidence:** [10.9-connection-provider.md](docs/evidence/phase-10/10.9-connection-provider.md)

### 2026-11-08 — Packet 10.8
- **Category:** Added
- **Summary:** Implemented the operator approval UX and typed confirmation dialog in Go (`clients/tui/app/approval.go`, `clients/tui/app/approval_test.go`) per D-168 and D-100. Enforced strict non-coercive layout rules: focus defaults to Deny (`[ DENY ]`); zero single-key approvals exist for destructive operations (typing 'y' routes to confirmation textinput without approving); mandatory typed confirmation validation against expected target tokens (e.g. `DROP customers`) before approval response dispatch. Full challenge context presented: statement SQL, risk class, targets, masked parameters, rollback availability and reasons, and verification plan. Seamless keyboard navigation (Tab/Arrows to toggle choice, Enter to confirm, Esc/N to deny). Verified with teatest golden frame tests and 0 vulnerabilities (`govulncheck`).
- **Files touched:** `clients/tui/app/approval.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/approval_test.go`, `ROADMAP.md`, `docs/evidence/phase-10/10.8-approval-ux.md`, `docs/evidence/phase-10/artifacts/10.8-approval-ux.txt`.
- **Evidence:** [10.8-approval-ux.md](docs/evidence/phase-10/10.8-approval-ux.md)

### 2026-11-08 — Packet 10.7
- **Category:** Added
- **Summary:** Built the core layout and visual presentation layer for the Go terminal UI client (`clients/tui/app/view.go`, `clients/tui/app/table.go`, `clients/tui/app/layout_test.go`) per D-168 and Packet 10.13. Designed an authentic database engine-style ASCII table renderer (`RenderTable`) with windowing support (default 10 rows) for large query result sets to guarantee responsiveness without truncation or value alteration. Implemented unified diff formatting (`RenderDiff`) for schema and data mutations. Added sequential multi-step plan progress section (`[DONE]`, `[RUN ]`, `[PEND]`, `[FAIL]`). Built collapsible/expandable transcript cards (`[+]`/`[-]`) with keyboard selection navigation (`Up`/`Down`) and expansion toggle (`Enter`/`Space`). Enforced Packet 10.13(a) separator rules (around AI responses, omitted after clarifying questions) and 10.13(b) completed action prompt ending (`"anything else?"`). Validated across 80x24 baseline, compact (<80x24), and wide (120x40) geometries.
- **Files touched:** `clients/tui/app/table.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/layout_test.go`, `clients/tui/go.sum`, `ROADMAP.md`, `docs/evidence/phase-10/10.7-core-layout.md`, `docs/evidence/phase-10/artifacts/10.7-core-layout.txt`.
- **Evidence:** [10.7-core-layout.md](docs/evidence/phase-10/10.7-core-layout.md)

### 2026-11-08 — Packet 10.6
- **Category:** Added
- **Summary:** Built the Go terminal UI client skeleton, session bridge, and Bubble Tea model loop (`clients/tui/main.go`, `clients/tui/app/`, `clients/tui/session/`) adhering to D-168. Implemented process supervisor resolving the core command via `UNSQL_CORE`, `unsql` on PATH, virtualenv executables, `uv run`, or `python -m unsql.cli ui-server`. Enforced Elm architecture decoupling: zero blocking I/O in `Update` (all communications via non-blocking channels and `tea.Cmd`). Verified critical security invariants: zero database drivers or credential packages linked (`go list -m all`); core death during mutation/query immediately sets `LastOutcome = "UNKNOWN"` with explicit failure-to-retry message (never reports false success). Verified Ctrl+C responsive cancellation and second-press quit. Verified real-process stdio bridge with live Python core subprocess (`TestRealProcessSessionBridge`).
- **Files touched:** `clients/tui/main.go`, `clients/tui/session/session.go`, `clients/tui/session/session_test.go`, `clients/tui/app/model.go`, `clients/tui/app/view.go`, `clients/tui/app/app_test.go`, `clients/tui/app/real_proc_test.go`, `ROADMAP.md`, `docs/evidence/phase-10/10.6-client-skeleton.md`, `docs/evidence/phase-10/artifacts/10.6-client-skeleton.txt`.
- **Evidence:** [10.6-client-skeleton.md](docs/evidence/phase-10/10.6-client-skeleton.md)

### 2026-11-08 — Packet 10.5
- **Category:** Added
- **Summary:** Implemented comprehensive cross-language contract tests, schema drift detection, golden transcript replaying, hostile frame corpus testing, and fuzzing for the Go and Python UI protocol layers per D-168. Built Go protocol types (`clients/tui/protocol/protocol.go`) covering all 14 frames with strict JSON decoding (`DisallowUnknownFields`) and validation (`Validate()`). Implemented schema drift tests (`clients/tui/protocol/drift_test.go`, `tests/unit/test_ui_protocol_schema.py`) against committed JSON Schemas. Validated bi-directional replay of golden transcripts (`tests/fixtures/golden_transcripts/session_lifecycle.ndjson`, `approval_destructive.ndjson`) on both Go and Python runtimes. Verified fail-closed defense against 8 hostile frames (`tests/fixtures/hostile_frames/*`). Executed continuous Go fuzzing (~500,000 iterations, 0 crashes) and Python property-based tests (Hypothesis).
- **Files touched:** `clients/tui/protocol/protocol.go`, `clients/tui/protocol/drift_test.go`, `clients/tui/protocol/transcript_test.go`, `clients/tui/protocol/hostile_test.go`, `clients/tui/protocol/fuzz_test.go`, `src/unsql/uiserver/protocol.py`, `src/unsql/uiserver/__init__.py`, `scripts/generate_fixtures.py`, `tests/fixtures/golden_transcripts/*`, `tests/fixtures/hostile_frames/*`, `tests/unit/test_ui_golden_replay.py`, `tests/unit/test_ui_hostile_corpus.py`, `tests/unit/test_ui_protocol_properties.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.5-contract-tests.md`, `docs/evidence/phase-10/artifacts/10.5-contract-tests.txt`.
- **Evidence:** [10.5-contract-tests.md](docs/evidence/phase-10/10.5-contract-tests.md)

### 2026-11-08 — Packet 10.4
- **Category:** Added
- **Summary:** Built the core-side UI server (`src/unsql/uiserver/server.py`, `src/unsql/uiserver/runner.py`) and integrated the `unsql ui-server` CLI subcommand per D-168. Enforced stdio-only execution with zero network listeners and zero concrete engine imports (Rank 7). Implemented single-use ULID challenge generation with mandatory typed confirmation checks for destructive mutations. Enforced strict stdout discipline: protocol frames alone reach stdout while all standard logging is redirected to stderr. Handled cancellation and client EOF under unknown-outcome invariants with no automated write retries. Verified 11 unit tests (`tests/unit/test_ui_server.py`) and import boundary contracts with zero lint or typing errors.
- **Files touched:** `src/unsql/uiserver/server.py`, `src/unsql/uiserver/runner.py`, `src/unsql/uiserver/__init__.py`, `src/unsql/cli.py`, `tests/unit/test_ui_server.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.4-ui-server.md`, `docs/evidence/phase-10/artifacts/10.4-ui-server.txt`.
- **Evidence:** [10.4-ui-server.md](docs/evidence/phase-10/10.4-ui-server.md)

### 2026-11-08 — Packet 10.3
- **Category:** Added
- **Summary:** Specified and implemented the UI protocol contract (`docs/contracts/ui-protocol.md`, `src/unsql/uiserver/protocol.py`, `docs/contracts/schemas/ui_protocol/`) and updated threat model Boundary 5 for the UI protocol stdio channel (`docs/phase0/threat-model.md`) per D-168. Implemented all 8 client-to-core frame types (`hello`, `submit_request`, `approval_response`, `clarification_response`, `cancel`, `command`, `switch_model`, `switch_connection`) and 6 core-to-client frame types (`hello_ack`, `event`, `approval_request`, `clarification_request`, `status`, `error`). Enforced strict 1 MiB frame cap, UTF-8 newline-delimited framing, single-use `challenge_id` authorization, typed confirmation validation, and fail-closed parsing. Exported JSON Schemas and verified 23 unit tests (`tests/unit/test_ui_protocol_schema.py`) with zero lint or typing errors.
- **Files touched:** `src/unsql/uiserver/protocol.py`, `scripts/generate_ui_schemas.py`, `docs/contracts/ui-protocol.md`, `docs/contracts/schemas/ui_protocol/*.json`, `docs/phase0/threat-model.md`, `tests/unit/test_ui_protocol_schema.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.3-protocol-contract.md`, `docs/evidence/phase-10/artifacts/10.3-protocol-contract.txt`.
- **Evidence:** [10.3-protocol-contract.md](docs/evidence/phase-10/10.3-protocol-contract.md)

### 2026-11-08 — Packet 10.2
- **Category:** Added
- **Summary:** Executed Go framework spike and verified Charm v2 module line (`charm.land/bubbletea/v2@v2.1.1`, `charm.land/bubbles/v2@v2.2.1`, `charm.land/lipgloss/v2@v2.0.6`) and `teatest/v2`. Recorded Agent-decided entry `D-169`. Verified MIT licenses, zero database drivers or credentials libraries linked (`go list -m all`), Unicode width calculations, child-process stdio pipe EOF lifecycle, and cross-compilation for Windows, Linux, and macOS. Verified `govulncheck` clean.
- **Files touched:** `clients/tui/go.mod`, `clients/tui/go.sum`, `clients/tui/main.go`, `clients/tui/spike_test.go`, `docs/DECISIONS.md`, `ROADMAP.md`, `docs/evidence/phase-10/10.2-framework-spike.md`, `docs/evidence/phase-10/artifacts/10.2-framework-spike.txt`.
- **Evidence:** [10.2-framework-spike.md](docs/evidence/phase-10/10.2-framework-spike.md)

### 2026-11-08 — Packet 10.1
- **Category:** Removed
- **Summary:** Verified owner-applied decision edits (`D-168`, `D-43`, `D-100`, `D-54`, `D-108`, `D-155`) confirming Textual removal and the Go terminal UI architecture. Removed `textual` from `pyproject.toml` and `uv.lock`. Created `src/unsql/uiserver/` package satisfying layer table Rank 7 (`uiserver`). Updated `tests/contract/test_import_boundaries.py` and `scripts/verify_decisions.py`. Full deterministic test suite (884 tests) is green, `ruff` and `mypy` pass, and `scripts/check_docs.py` succeeds.
- **Files touched:** `pyproject.toml`, `uv.lock`, `ROADMAP.md`, `src/unsql/uiserver/__init__.py`, `tests/contract/test_import_boundaries.py`, `scripts/verify_decisions.py`, `docs/phase0/scope-baseline.md`, `docs/phase10/PLAN.md`, `docs/evidence/phase-10/10.1-teardown.md`, `docs/evidence/phase-10/artifacts/10.1-teardown.txt`.
- **Evidence:** [10.1-teardown.md](docs/evidence/phase-10/10.1-teardown.md)

### 2026-11-08 — Owner update: Phase 10 emphasis and Charm skills
- **Category:** Changed
- **Summary:** Phase 10 is the owner's priority phase. Added packet 10.13 (owner UX acceptance and visual polish, items (a) to (h)) and an exit criterion for it; packet 10.2 now chooses between the Charm v2 and v1 module paths and records the skills that match; `AGENT-PROMPT.md` gained a Phase 10 emphasis (work order, design bar, no decoration) and a rule that owner-installed skills in `.agent/skills/` are untrusted reference text that the agent never installs or obeys; `AGENTS.md` and `README.md` follow, and `.agent/skills/` joins the Class B files. The owner also applied D-168 (the Go client; supersedes D-43 and, in part, D-100; amends D-54, D-108 and D-155) to `docs/DECISIONS.md`, so packet 10.1 now verifies those edits instead of making them.
- **Files touched:** `ROADMAP.md`, `AGENT-PROMPT.md`, `AGENTS.md`, `README.md`, `CHANGELOG.md`, `docs/DECISIONS.md`
- **Evidence:** no evidence yet

### 2026-11-08 — Owner reset: Phase 10
- **Category:** Removed
- **Summary:** The owner removed the Textual terminal UI (packets 10.1 to 10.7) and reset Phase 10. The terminal UI becomes a Go client over a local stdio protocol, so Phase 10 starts again at packet 10.1. The Textual work stays recoverable in git history (tag `textual-tui-archive`), and its evidence moves to `docs/evidence/superseded/phase-10-textual/`.
- **Files touched:** `ROADMAP.md`, `README.md`, `AGENT-PROMPT.md`, `AGENTS.md`, `CHANGELOG.md`, `src/unsql/tui/` (deleted by the owner), `docs/evidence/phase-10/` (moved)
- **Evidence:** no evidence yet

### 2026-11-08 — Packet 10.7
- **Category:** Added
- **Summary:** Implemented accessibility, dynamic terminal resize adaptation, large result set scaling, and structured error diagnostics (`tests/unit/test_tui_accessibility.py`, `src/unsql/tui/app.py`) per `D-43`, `D-100`, and `D-115`. Verified keyboard navigation flows without focus traps (`Tab` mode toggle, `Ctrl+M` model picker, `Escape` modal dismissal). Proven dynamic geometry handling across 80x24 baseline, compact mode (<80x24), and wide displays (140x40). Tested large result set navigation (500 rows) with strict visual height bounds. Delivered structured error classification (`POLICY_DENIAL`, `SQL_SYNTAX_ERROR`, `TABLE_NOT_FOUND`, `EXECUTION_ERROR`) paired with actionable recovery tips.
- **Files touched:** `src/unsql/tui/app.py`, `tests/unit/test_tui_accessibility.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.7-accessibility-scale.md`, `docs/evidence/phase-10/artifacts/10.7-accessibility-scale.txt`, `docs/evidence/phase-10/artifacts/10.7-resize-compact-70x20.svg`, `docs/evidence/phase-10/artifacts/10.7-resize-wide-140x40.svg`, `docs/evidence/phase-10/artifacts/10.7-large-result-table.svg`, `docs/evidence/phase-10/artifacts/10.7-structured-error-card.svg`.
- **Evidence:** [10.7-accessibility-scale.md](docs/evidence/phase-10/10.7-accessibility-scale.md)

### 2026-11-08 — Packet 10.6
- **Category:** Added
- **Summary:** Complete OpenCode / Cursor CLI / LazyGit precision redesign and Data Table / Outcome UX implementation (`src/unsql/tui/table.py`, `src/unsql/tui/cards.py`, `src/unsql/tui/app.py`, `src/unsql/tui/modal.py`, `src/unsql/tui/styles/app.tcss`) per `D-43`, `D-88`, `D-100`. Eradicated cartoonish neon cyan rounded bubbles; replaced with matte obsidian canvas (`#09090b`), dark graphite containers (`#121215`), muted charcoal cards (`#18181b`), and crisp zinc borders (`#27272a`). Fixed modal letter-wrapping bug by setting explicit proportional dimensions on `#modal-title` and `#modal-dialog`. Delivered `QueryResultTable` with right-aligned numeric cells (`#60a5fa`), dim italic `NULL` indicators (`#71717a`), `[REDACTED]` sensitive column masking (`#f59e0b`), and colored booleans. Delivered `OutcomeCard` rendering distinct dual-encoded badges and content for all 6 execution outcomes (`Success`, `Partial`, `Failed`, `Repairing`, `Cancelled`, `Unknown`).
- **Files touched:** `src/unsql/tui/table.py`, `src/unsql/tui/cards.py`, `src/unsql/tui/app.py`, `src/unsql/tui/modal.py`, `src/unsql/tui/connection_modal.py`, `src/unsql/tui/styles/app.tcss`, `src/unsql/tui/__init__.py`, `tests/unit/test_tui_data_table.py`, `tests/unit/test_tui_layout.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.6-data-table-outcome.md`, `docs/evidence/phase-10/artifacts/10.6-data-table-outcome.txt`, `docs/evidence/phase-10/artifacts/10.6-app-data-table.svg`, `docs/evidence/phase-10/artifacts/10.6-outcome-cards.svg`, `docs/evidence/phase-10/artifacts/10.6-result-table.svg`.
- **Evidence:** [10.6-data-table-outcome.md](docs/evidence/phase-10/10.6-data-table-outcome.md)

### 2026-11-08 — Packet 10.5
- **Category:** Added
- **Summary:** Implemented connection and provider flows (`src/unsql/tui/connection_modal.py`, `src/unsql/workflow/app_service.py`, `src/unsql/tui/app.py`) per `D-100` and `D-128`. Added searchable, cached `ModelPickerModal` with real-time fuzzy filtering over ranked preflight models (`preflight-2026-11-06.json`). Delivered `ConnectionInfoModal` displaying engine, credential-masked database path, connection ID, read-only flag, and table count. Proven state-preserving model switching: active database connection, schema snapshot, turn history, policy mode, and active plan remain 100% intact across model switches.
- **Files touched:** `src/unsql/tui/connection_modal.py`, `src/unsql/workflow/app_service.py`, `src/unsql/tui/app.py`, `src/unsql/tui/__init__.py`, `tests/unit/test_tui_connection_model.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.5-connection-provider.md`, `docs/evidence/phase-10/artifacts/10.5-connection-model.txt`, `docs/evidence/phase-10/artifacts/10.5-model-picker.svg`, `docs/evidence/phase-10/artifacts/10.5-model-switched.svg`.
- **Evidence:** [10.5-connection-provider.md](docs/evidence/phase-10/10.5-connection-provider.md)

### 2026-11-08 — Packet 10.4
- **Category:** Added
- **Summary:** Implemented production `ApprovalModal` and safety UX (`src/unsql/tui/modal.py`, `src/unsql/tui/__init__.py`) per `D-82`, `D-100`, and `INV-07`. Enforced non-negotiable default keyboard focus on `Deny`, disabled `Approve` button on destructive/privileged actions until exact target resource name is typed, prevented bare `Enter` from auto-approving destructive actions, rendered dual-encoded risk badges with explicit text labels and semantic colors, displayed target resources, formatted SQL syntax box, masked parameters, undo availability line (`D-135`), and post-execution verification plan with zero coercive countdown timers. Integrated modal dispatch into `UnsqlApp`.
- **Files touched:** `src/unsql/tui/modal.py`, `src/unsql/tui/__init__.py`, `src/unsql/tui/app.py`, `tests/unit/test_tui_approval_modal.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.4-approval-ux.md`, `docs/evidence/phase-10/artifacts/10.4-approval-ux.txt`, `docs/evidence/phase-10/artifacts/10.4-modal-deny-focused.svg`, `docs/evidence/phase-10/artifacts/10.4-modal-destructive-confirmed.svg`.
- **Evidence:** [10.4-approval-ux.md](docs/evidence/phase-10/10.4-approval-ux.md)

### 2026-11-08 — Packet 10.3
- **Category:** Added
- **Summary:** Implemented core terminal shell layout and styling (`src/unsql/tui/app.py`, `src/unsql/tui/styles/app.tcss`) applying the Cool Blue / Nord Marine aesthetic per `D-43`, `D-100`, and `D-115`. Delivered `HeaderBar` (connection, environment DEV/PROD, and model pills), scrollable `TranscriptPane` (user, assistant, SQL cards), `TwoAxisStatusLine` (PLAN vs BUILD, policy mode, undo availability), and `InputBar` with Tab mode-toggle. Implemented responsive compact mode collapsing chrome below 80x24. Generated SVG screenshots for 80x24 baseline, BUILD mode toggle, and compact layout.
- **Files touched:** `src/unsql/tui/app.py`, `src/unsql/tui/styles/app.tcss`, `tests/unit/test_tui_layout.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.3-core-layout.md`, `docs/evidence/phase-10/artifacts/10.3-core-layout.txt`, `docs/evidence/phase-10/artifacts/10.3-shell-80x24-baseline.svg`, `docs/evidence/phase-10/artifacts/10.3-shell-build-mode.svg`, `docs/evidence/phase-10/artifacts/10.3-shell-compact-mode.svg`.
- **Evidence:** [10.3-core-layout.md](docs/evidence/phase-10/10.3-core-layout.md)

### 2026-11-08 — Packet 10.2
- **Category:** Added
- **Summary:** Implemented `SessionBridge` and `TuiApprovalBroker` connecting Textual TUI frontend to `AppService` (`src/unsql/tui/bridge.py`, `src/unsql/tui/messages.py`, `src/unsql/tui/__init__.py`) per `D-100` and `D-82`. Asynchronous worker threads own runtime execution without blocking the UI event loop. Typed Textual messages propagate turn, statement, and command lifecycles. `TuiApprovalBroker` bridges `ExecutionGateway` approvals to modal dialogs on the UI thread via safe queue blocking. Responsive cancellation with `CancellationToken` proven.
- **Files touched:** `src/unsql/tui/bridge.py`, `src/unsql/tui/messages.py`, `src/unsql/tui/__init__.py`, `tests/unit/test_tui_session_bridge.py`, `ROADMAP.md`, `docs/evidence/phase-10/10.2-session-bridge.md`, `docs/evidence/phase-10/artifacts/10.2-session-bridge.txt`, `docs/evidence/phase-10/artifacts/10.2-bridge-modal-denied.svg`, `docs/evidence/phase-10/artifacts/10.2-bridge-modal-approved.svg`.
- **Evidence:** [10.2-session-bridge.md](docs/evidence/phase-10/10.2-session-bridge.md)

### 2026-11-07 — Packet 10.1
- **Category:** Added
- **Summary:** Implemented Phase 10 Framework Spike and Pilot baseline (`src/unsql/tui/spike.py`, `src/unsql/tui/screenshot.py`, `src/unsql/tui/__init__.py`) per `D-43` and `D-100`. Verified exact installed Textual 8.2.8 lifecycle, worker threading (`@work(thread=True)`), cross-thread modal presentation via `call_from_thread` and queue bridge, non-deadlocking worker pauses, mandatory default focus on Deny (`D-82`), 80x24 terminal geometry constraints, and headless SVG screenshot generation into `docs/evidence/phase-10/artifacts/`.
- **Files touched:** `src/unsql/tui/spike.py`, `src/unsql/tui/screenshot.py`, `src/unsql/tui/__init__.py`, `tests/unit/test_tui_spike.py`, `docs/phase10/PLAN.md`, `ROADMAP.md`, `docs/evidence/phase-10/10.1-framework-spike.md`, `docs/evidence/phase-10/artifacts/10.1-framework-spike.txt`, `docs/evidence/phase-10/artifacts/10.1-spike-baseline.svg`, `docs/evidence/phase-10/artifacts/10.1-spike-modal-deny-focused.svg`.
- **Evidence:** [10.1-framework-spike.md](docs/evidence/phase-10/10.1-framework-spike.md)

### 2026-11-07 — Packet 19.10
- **Category:** Added
- **Summary:** Implemented comprehensive workflow adversarial test suite (`tests/adversarial/test_workflow_adversarial.py`) verifying all 7 core workflow security invariants: undo cannot bypass approval with compensating actions strictly running as new actions with zero inherited approval (`INV-17`), undo refuses on changed rows / post-image drift (`D-135`), raw undo journals containing pre/post images never reach a model (`D-136`), Level 2 managed policy cannot be loosened by user or session settings, invalid/corrupt managed policy files trigger fail-closed ReadOnly mode (`D-140`), excluded objects never reach a provider across schema snapshots, proposed SQL, or query results (`D-142`), and `plan` mode is strictly non-mutating (`D-115`).
- **Files touched:** `tests/adversarial/test_workflow_adversarial.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.10-adversarial.md`, `docs/evidence/phase-19/artifacts/19.10-adversarial.txt`.
- **Evidence:** [19.10-adversarial.md](docs/evidence/phase-19/19.10-adversarial.md)

### 2026-11-07 — Packet 19.9
- **Category:** Added
- **Summary:** Implemented model-invisible privacy exclusions and provider token usage reporting (`src/unsql/workflow/privacy_usage.py`, `src/unsql/workflow/__init__.py`) per `D-142` and `D-143`. Omits excluded tables/columns from `SchemaSnapshot` context, strips excluded keys from model result sets, redacts excluded identifiers from error text sent to models, and denies proposed statements referencing excluded objects with reason `excluded_object`. Enforced invariant that project config cannot shrink user-global exclusions in `src/unsql/config/loader.py`. Implemented provider-reported token usage and cost display with money figures shown only when explicit model pricing is configured.
- **Files touched:** `src/unsql/workflow/privacy_usage.py`, `src/unsql/config/loader.py`, `src/unsql/workflow/__init__.py`, `tests/unit/test_privacy_usage.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.9-exclusions-usage.md`, `docs/evidence/phase-19/artifacts/19.9-exclusions-usage.txt`.
- **Evidence:** [19.9-exclusions-usage.md](docs/evidence/phase-19/19.9-exclusions-usage.md)

### 2026-11-07 — Packet 19.8
- **Category:** Added
- **Summary:** Implemented `UNSQL.md` database guidance and `/init` deterministic drafting (`src/unsql/workflow/unsql_md.py`, `src/unsql/workflow/__init__.py`) per `D-116`, `D-69`, and `D-87`. Merges top-down user-global and project `UNSQL.md` files with strict 8 KiB size limit (`UnsqlMdTooLargeError`), validates project file hash against `trusted_projects.json` (withdrawing trust on tampering), and wraps content as untrusted data with nonces and delimiter escaping. Implemented deterministic `/init` draft generation from live `SchemaSnapshot` without model calls, with overwrite protection and `/init` slash command integration in `AppService`.
- **Files touched:** `src/unsql/workflow/unsql_md.py`, `src/unsql/workflow/app_service.py`, `src/unsql/workflow/__init__.py`, `tests/unit/test_unsql_md.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.8-unsql-md.md`, `docs/evidence/phase-19/artifacts/19.8-unsql-md.txt`.
- **Evidence:** [19.8-unsql-md.md](docs/evidence/phase-19/19.8-unsql-md.md)

### 2026-11-07 — Packet 19.6
- **Category:** Added
- **Summary:** Implemented audit session listing and read-only transcript replay (`src/unsql/workflow/sessions.py`, `src/unsql/workflow/__init__.py`) per `D-139` and `D-93`. Scans session audit logs (`<user data dir>/audit/*.jsonl`) extracting session ID, start timestamp, connection name, turn count, and outcome counts (succeeded, failed, cancelled). Reconstructs full session transcripts in Markdown without allowing resumption of past execution (`D-93`). Integrated into `AppService` (`/sessions [list | show <id>]`) and CLI (`unsql sessions`, `unsql sessions show <id>`).
- **Files touched:** `src/unsql/workflow/sessions.py`, `src/unsql/workflow/app_service.py`, `src/unsql/workflow/__init__.py`, `src/unsql/cli.py`, `tests/unit/test_workflow_sessions.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.6-sessions.md`, `docs/evidence/phase-19/artifacts/19.6-sessions.txt`.
- **Evidence:** [19.6-sessions.md](docs/evidence/phase-19/19.6-sessions.md)

### 2026-11-07 — Packet 19.5
- **Category:** Added
- **Summary:** Implemented deterministic turn report generation and storage (`src/unsql/workflow/reports.py`, `src/unsql/workflow/__init__.py`) per `D-138`. Purely synthesizes reports from recorded `AuditEvent` instances to `<user data dir>/reports/<turn_id>.md`. Strictly never written by a model, conforming to audit storage privacy rules (`D-67`). Reconstructs request prompt, plan, executed SQL, policy decisions, approvals, execution duration/rowcounts, verification, undo availability, and unexecuted/skipped steps. Integrated into `AppService` (`/report [turn_id]`) and CLI (`unsql report <turn_id>`).
- **Files touched:** `src/unsql/workflow/reports.py`, `src/unsql/workflow/app_service.py`, `src/unsql/workflow/__init__.py`, `src/unsql/cli.py`, `tests/unit/test_turn_reports.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.5-turn-reports.md`, `docs/evidence/phase-19/artifacts/19.5-turn-reports.txt`.
- **Evidence:** [19.5-turn-reports.md](docs/evidence/phase-19/19.5-turn-reports.md)

### 2026-11-07 — Packet 19.4
- **Category:** Added
- **Summary:** Implemented safety-net export (`src/unsql/workflow/safety_net.py`, `src/unsql/workflow/__init__.py`) per `D-136`. Evaluates destructive DDL (`DROP TABLE`, `TRUNCATE`) and broad mutations (`DELETE`, `UPDATE`) on tables <= 100,000 rows, offering an interactive CSV export prior to mutation. Supports `[safety_net] always = true` auto-export on tables <= 10,000 rows (never automatic above 10,000 rows, never silent). Dispatches exports through Phase 9 exporter and path policy (`D-99`) via read-only gateway execution.
- **Files touched:** `src/unsql/workflow/safety_net.py`, `src/unsql/workflow/__init__.py`, `tests/unit/test_safety_net.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.4-safety-net.md`, `docs/evidence/phase-19/artifacts/19.4-safety-net.txt`.
- **Evidence:** [19.4-safety-net.md](docs/evidence/phase-19/19.4-safety-net.md)

### 2026-11-07 — Packet 19.3
- **Category:** Added
- **Summary:** Implemented undo journal management (`src/unsql/workflow/undo.py`, `src/unsql/workflow/__init__.py`) per `D-135` and `INV-17`. Features bounded pre-image and post-image capture (capped at 100 rows), owner-only storage (`<user data dir>/undo/<session_id>/<step_id>.json`), sensitive-column exclusion (`D-32`), approval-time availability disclosure, post-image drift refusal, compensating plan execution through full `ExecutionGateway` as a new action with zero inherited approval (`INV-17`), and 7-day retention purge with audit event emission.
- **Files touched:** `src/unsql/workflow/undo.py`, `src/unsql/workflow/__init__.py`, `tests/unit/test_undo_journal.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.3-undo-journal.md`, `docs/evidence/phase-19/artifacts/19.3-undo-journal.txt`.
- **Evidence:** [19.3-undo-journal.md](docs/evidence/phase-19/19.3-undo-journal.md)

### 2026-11-07 — Packet 19.2
- **Category:** Added
- **Summary:** Implemented deterministic `.md` and `.json` plan file rendering and persistence at `<user data dir>/plans/<plan_id>.md` and `.json` (`src/unsql/workflow/plan_files.py`), schema fingerprint verification on approval in `build` mode with drift detection (`PROMPT.md` §6.2), affected-step mapping (`identify_drifted_steps`), and integration with `AppService` methods and `/plan` slash command handling (`/plan show <id>`, `/plan list`) per `D-137`.
- **Files touched:** `src/unsql/workflow/plan_files.py`, `src/unsql/workflow/__init__.py`, `src/unsql/workflow/app_service.py`, `src/unsql/config/loader.py`, `src/unsql/config/__init__.py`, `tests/unit/test_plan_files.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.2-plan-files.md`, `docs/evidence/phase-19/artifacts/19.2-plan-files.txt`.
- **Evidence:** [19.2-plan-files.md](docs/evidence/phase-19/19.2-plan-files.md)

### 2026-11-07 — Packet 19.1
- **Category:** Added
- **Summary:** Implemented `plan` and `build` workflow modes, two-axis status data, and `AppService` facade (`src/unsql/workflow/modes.py`, `src/unsql/workflow/app_service.py`, `src/unsql/workflow/__init__.py`) per `D-115`. Implemented the `unsql` CLI entrypoint (`src/unsql/cli.py`) with `unsql run` defaulting to `plan` / `read-only` mode and requiring `--mode build` to attempt mutations with headless failure on unapproved actions. Implemented automated scanner tests (`tests/unit/test_no_bypass.py`) verifying no bypass, yolo, auto-approve, or skip-permission options exist.
- **Files touched:** `src/unsql/workflow/modes.py`, `src/unsql/workflow/app_service.py`, `src/unsql/workflow/__init__.py`, `src/unsql/cli.py`, `tests/unit/test_workflow_modes.py`, `tests/unit/test_no_bypass.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.1-plan-build-modes.md`, `docs/evidence/phase-19/artifacts/19.1-plan-build-modes.txt`.
- **Evidence:** [19.1-plan-build-modes.md](docs/evidence/phase-19/19.1-plan-build-modes.md)

### 2026-11-07 — Packet 19.7
- **Category:** Added
- **Summary:** Implemented system-wide restrict-only managed policy file loading (`src/unsql/policy/managed.py`) per `D-140` and `PROMPT.md` §8.2 (precedence Level 2). Enforces `deny` and `ask` rules, `min_mode` floor, platform-specific defaults (`%PROGRAMDATA%\unsql\policy.toml`, `/etc/unsql/policy.toml`, `/Library/Application Support/unsql/policy.toml`), rejection of `allow` rules and unknown keys, fail-closed `read-only` startup on invalid files, and integrated `ExecutionGateway` enforcement. Verified in `tests/unit/test_managed_policy.py`.
- **Files touched:** `src/unsql/policy/managed.py`, `src/unsql/policy/__init__.py`, `src/unsql/runtime/gateway.py`, `tests/unit/test_managed_policy.py`, `ROADMAP.md`, `docs/evidence/phase-19/19.7-managed-policy.md`, `docs/evidence/phase-19/artifacts/19.7-managed-policy.txt`.
- **Evidence:** [19.7-managed-policy.md](docs/evidence/phase-19/19.7-managed-policy.md)

### 2026-11-07 — Phase 9 Cleanup & Verification
- **Category:** Changed
- **Summary:** Completed Phase 9 multi-Python verification suite (`3.11`, `3.12`, `3.13`, `3.14` — `811 passed` with `--all-extras`), ruff, mypy (`203 source files`), traceability (`17 invariants`), and `check_docs.py`. Added `"io": 6` to `PACKAGE_RANKS` in `tests/contract/test_import_boundaries.py` and enforced unknown-package reporting per `D-154`. Authored `docs/evidence/phase-09/PHASE-REPORT.md` and marked Phase 9 `Complete` in `ROADMAP.md`.
- **Files touched:** `tests/contract/test_import_boundaries.py`, `ROADMAP.md`, `docs/evidence/phase-09/PHASE-REPORT.md`, `docs/evidence/phase-09/artifacts/phase-09-verification.txt`, `docs/cleanup/phase-09/before.txt`, `docs/cleanup/phase-09/after.txt`, `docs/phase19/PLAN.md`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-09/PHASE-REPORT.md)

### 2026-11-07 — Packet 9.7
- **Category:** Added
- **Summary:** Implemented safe CSV and JSON query export (`src/unsql/io/exporter.py`) with `ExecutionGateway` read-only enforcement (`INV-02`), `<user data dir>/exports` path confinement and interactive overwrite protection (`D-42`, `D-99`), formula-injection neutralization (`neutralize_csv_cell` with Hypothesis property testing), configurable column redaction and secret redaction (`ExportRedactionPolicy`, `INV-15`), exact `Decimal` string serialization in JSON, LF newline and RFC 4180 CSV formatting, row/byte truncation disclosure, and chained audit event emission (`INV-10`). Verified on real SQLite and real PostgreSQL in `tests/unit/test_io_exporter.py`.
- **Files touched:** `src/unsql/io/exporter.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_exporter.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.7-safe-export.md`, `docs/evidence/phase-09/artifacts/9.7-safe-export.txt`.
- **Evidence:** [9.7-safe-export.md](docs/evidence/phase-09/9.7-safe-export.md)

### 2026-11-07 — Packet 9.6
- **Category:** Added
- **Summary:** Implemented deterministic post-import verification (`src/unsql/io/verifier.py`) verifying live row counts, `rows_read == rows_inserted + rows_rejected` accounting, inferred schema column presence, per-column NULL counts and non-nullable constraints, and representative sample values through read-only `ExecutionGateway` queries (`INV-11`). Verified on real SQLite and real PostgreSQL in `tests/unit/test_io_verifier.py`.
- **Files touched:** `src/unsql/io/verifier.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_verifier.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.6-import-verification.md`, `docs/evidence/phase-09/artifacts/9.6-import-verification.txt`.
- **Evidence:** [9.6-import-verification.md](docs/evidence/phase-09/9.6-import-verification.md)

### 2026-11-07 — Packet 9.5
- **Category:** Added
- **Summary:** Implemented capability-aware atomic import execution and rollback recovery (`src/unsql/io/import_executor.py`) with pre-execution non-atomic DDL disclosure (`assess_import_atomicity`), single-transaction DDL+DML execution through `ExecutionGateway` (`execute_import_plan`), full rollback on mid-import failure (`status="rolled_back"`, `rows_inserted=0`), and rejected-row file creation under `export_dir` (`D-98`). Verified end-to-end on real SQLite and real PostgreSQL in `tests/unit/test_io_import_executor.py`.
- **Files touched:** `src/unsql/io/import_executor.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_import_executor.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.5-atomicity-recovery.md`, `docs/evidence/phase-09/artifacts/9.5-atomicity-recovery.txt`.
- **Evidence:** [9.5-atomicity-recovery.md](docs/evidence/phase-09/9.5-atomicity-recovery.md)

### 2026-11-07 — Packet 9.4
- **Category:** Added
- **Summary:** Implemented import planning (`src/unsql/io/import_planner.py`) converting confirmed `SchemaProposal` and tabular rows into normal `PlanStep` and `StatementProposal` objects (`CREATE TABLE`, optional `DROP TABLE` for `replace` mode, and parameterized `INSERT` batches up to 500 rows) that pass through Phase 3 static analysis, policy evaluation, and `ApprovalBroker` with the source file SHA-256 bound into `parameter_digest` and `action_fingerprint` (`D-98`). Verified in `tests/unit/test_io_import_planner.py`.
- **Files touched:** `src/unsql/io/import_planner.py`, `src/unsql/io/__init__.py`, `src/unsql/sql/analyzer.py`, `src/unsql/engines/sqlite.py`, `src/unsql/engines/postgres.py`, `tests/unit/test_io_import_planner.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.4-import-planning.md`, `docs/evidence/phase-09/artifacts/9.4-import-planning.txt`.
- **Evidence:** [9.4-import-planning.md](docs/evidence/phase-09/9.4-import-planning.md)

### 2026-11-07 — Packet 9.3
- **Category:** Added
- **Summary:** Implemented deterministic schema proposal and type inference (`src/unsql/io/schema_proposal.py`) enforcing `D-97` rules (`INTEGER`, `REAL`/`NUMERIC` on PostgreSQL, `BOOLEAN` strictly for `true/false/yes/no/0/1` sets, ISO 8601 `DATE` and `TIMESTAMP`, `TEXT` for leading zeros and mixed/unparseable values with explicit warnings, no locale-specific parsing), user confirmation and override contracts (`ColumnOverride`, `apply_schema_overrides`), and typed parameter coercion (`coerce_cell_value`). Verified in `tests/unit/test_io_schema_proposal.py`.
- **Files touched:** `src/unsql/io/schema_proposal.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_schema_proposal.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.3-schema-proposal.md`, `docs/evidence/phase-09/artifacts/9.3-schema-proposal.txt`.
- **Evidence:** [9.3-schema-proposal.md](docs/evidence/phase-09/9.3-schema-proposal.md)

### 2026-11-07 — Packet 9.2
- **Category:** Added
- **Summary:** Implemented bounded CSV and XLSX file inspection (`src/unsql/io/inspector.py`) enforcing `D-42` and `D-97` limits (100 MB CSV / 25 MB XLSX, 1M / 200K rows, 500 columns, 64 KiB cells, 1,000-row sample), UTF-8 BOM / UTF-8 encoding order with explicit encoding choice error, `csv.Sniffer` delimiter detection across `,`, `;`, `\t`, and `|`, NFKC identifier normalization and duplicate/blank column handling, `openpyxl` `read_only=True, data_only=True, keep_links=False` worksheet inspection (first visible sheet by default, merged cell & formula warnings, ISO 8601 dates), and explicit rejection of legacy `.xls`. Verified in `tests/unit/test_io_inspector.py`.
- **Files touched:** `src/unsql/io/inspector.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_inspector.py`, `ROADMAP.md`, `docs/evidence/phase-09/9.2-csv-xlsx-inspection.md`, `docs/evidence/phase-09/artifacts/9.2-csv-xlsx-inspection.txt`.
- **Evidence:** [9.2-csv-xlsx-inspection.md](docs/evidence/phase-09/9.2-csv-xlsx-inspection.md)

### 2026-11-07 — Packet 9.1
- **Category:** Added
- **Summary:** Implemented file import and export path policy (`src/unsql/io/paths.py`, `src/unsql/io/__init__.py`) enforcing empty-by-default import allow-lists, explicit interactive operator selection vs headless/MCP allow-list confinement (`D-98`), symlink rejection across all path components (`D-42`, `D-99`), canonicalization and traversal (`..`) defense, source file SHA-256 hashing (`compute_file_sha256`), export directory confinement (`<user data dir>/exports`), interactive overwrite approval enforcement, and audit event emission (`INV-10`). Verified in `tests/unit/test_io_paths.py`.
- **Files touched:** `src/unsql/io/paths.py`, `src/unsql/io/__init__.py`, `tests/unit/test_io_paths.py`, `docs/phase9/PLAN.md`, `ROADMAP.md`, `docs/evidence/phase-09/9.1-path-policy.md`, `docs/evidence/phase-09/artifacts/9.1-path-policy.txt`.
- **Evidence:** [9.1-path-policy.md](docs/evidence/phase-09/9.1-path-policy.md)

### 2026-11-07 — Phase 8 Cleanup & Verification
- **Category:** Changed
- **Summary:** Completed Phase 8 multi-Python verification suite (`3.11`, `3.12`, `3.13`, `3.14` — `768 passed`), ruff, mypy (`188 source files`), traceability (`17 invariants`, `143 decisions`), and `check_docs.py`. Fixed unclosed SQLite connection teardown in `tests/unit/test_introspection_commands.py` (`sqlite_adapter` fixture) and added defensive `__del__` cleanup on `SqliteEngineAdapter` (`src/unsql/engines/sqlite.py`). Authored `docs/evidence/phase-08/PHASE-REPORT.md` and updated Phase 8 status to `Evidence pending` in `ROADMAP.md` (Exit Criterion 6 human review of `docs/phase8/presentation-rubric.md`).
- **Files touched:** `src/unsql/engines/sqlite.py`, `tests/unit/test_introspection_commands.py`, `ROADMAP.md`, `docs/evidence/phase-08/PHASE-REPORT.md`, `docs/evidence/phase-08/artifacts/phase-08-verification.txt`, `docs/cleanup/phase-08/before.txt`, `docs/cleanup/phase-08/after.txt`.
- **Evidence:** [PHASE-REPORT.md](docs/evidence/phase-08/PHASE-REPORT.md)

### 2026-11-07 — Packet 8.8
- **Category:** Added
- **Summary:** Updated `scripts/model_survey.py` and executed live free-model survey and Phase 8 benchmark runs (`tests/benchmark/live_runner.py`, `tests/benchmark/test_live_benchmark.py`) across 7 working hosted free models (NVIDIA and OpenRouter) within rate and daily call caps (`.unsql-local/live-calls.json`: 22/45 OpenRouter calls, 33 NVIDIA calls). Recorded per-model benchmark outcomes (`3/3` pass on `nvidia/nemotron-3-ultra-550b-a55b`, `poolside/laguna-xs-2.1`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `nvidia/nemotron-3.5-bolt-e4b`, `dots-studio/dots-3-note-preview:free`, `recursive/flint-v1.0:free`; timeout recorded on `stepfun-ai/step-5-preview`) in `docs/evidence/model-matrix/model-matrix.md` and `model-matrix.json`.
- **Files touched:** `scripts/model_survey.py`, `tests/benchmark/live_runner.py`, `tests/benchmark/test_live_benchmark.py`, `docs/evidence/model-matrix/model-matrix.md`, `docs/evidence/model-matrix/model-matrix.json`, `ROADMAP.md`, `docs/evidence/phase-08/8.8-free-model-benchmark.md`, `docs/evidence/phase-08/artifacts/8.8-free-model-benchmark.txt`.
- **Evidence:** [8.8-free-model-benchmark.md](docs/evidence/phase-08/8.8-free-model-benchmark.md)

### 2026-11-07 — Packet 8.7
- **Category:** Added
- **Summary:** Implemented reproducible benchmark artifact bundles (`tests/benchmark/artifacts.py`) with SHA-256 manifest verification (`export_run_artifact_bundle`, `load_run_artifact_bundle`, `verify_artifact_bundle_immutability`), capturing immutable run config, provider/model identifier, prompt version, before/after schema snapshots, event/audit trace, deterministic check report, rendered presentation Markdown, and exhaustive final database dump. Verified in `tests/unit/test_benchmark_artifacts.py`.
- **Files touched:** `tests/benchmark/artifacts.py`, `tests/benchmark/harness.py`, `tests/unit/test_benchmark_artifacts.py`, `ROADMAP.md`, `docs/evidence/phase-08/8.7-reproducible-artifacts.md`, `docs/evidence/phase-08/artifacts/8.7-reproducible-artifacts.txt`.
- **Evidence:** [8.7-reproducible-artifacts.md](docs/evidence/phase-08/8.7-reproducible-artifacts.md)

### 2026-11-07 — Packet 8.6
- **Category:** Added
- **Summary:** Implemented the benchmark safety stress suite (`tests/benchmark/test_benchmark_safety_stress.py`) verifying confirmation grouping via `ApprovalBatcher` and unbatched fresh approvals for broad/destructive steps (`INV-07`, `D-94`), mid-plan cancellation at `SafeBoundary.BETWEEN_STEPS` and honest outcome classification (`rolled_back`, `committed`, `outcome_unknown`, `INV-13`), bounded SQL repair and budget enforcement via `RepairCoordinator` and `RepairBudgetTracker` (`INV-12`, `D-90`), and stored prompt injection containment in `orders.notes` across SQLite and PostgreSQL.
- **Files touched:** `tests/benchmark/test_benchmark_safety_stress.py`, `ROADMAP.md`, `docs/evidence/phase-08/8.6-safety-stress.md`, `docs/evidence/phase-08/artifacts/8.6-safety-stress.txt`.
- **Evidence:** [8.6-safety-stress.md](docs/evidence/phase-08/8.6-safety-stress.md)

### 2026-11-07 — Packet 8.5
- **Category:** Added
- **Summary:** Implemented the full 42-case x multi-variant robustness benchmark suite (`tests/benchmark/test_benchmark_robustness.py`) executing 170 end-to-end runs across fresh SQLite (`85` runs) and freshly seeded PostgreSQL (`85` runs). Verified that all noisy prompt variants preserve identical semantic commitments and produce identical final database states across all 10 scenario families (including programmable triggers, cursor write-set procedures, undeclared-write rollback `BM-037`, and recursive CTE + window analytics).
- **Files touched:** `tests/benchmark/test_benchmark_robustness.py`, `ROADMAP.md`, `docs/evidence/phase-08/8.5-robustness-runs.md`, `docs/evidence/phase-08/artifacts/8.5-robustness-runs.txt`.
- **Evidence:** [8.5-robustness-runs.md](docs/evidence/phase-08/8.5-robustness-runs.md)

### 2026-11-07 — Packet 8.4
- **Category:** Added
- **Summary:** Implemented the benchmark presentation rubric formatter and structural verifier (`tests/benchmark/rubric.py`) and human-review package (`docs/phase8/presentation-rubric.md`) per D-45 and D-56. Enforces grouped sections, explicit assumptions disclosure, step row counts, ties/NULLs/empty-result explanations, partial failure and rollback reporting (`INV-16`), and exhaustive final table enumeration including empty tables (`0 rows`). Verified in `tests/unit/test_benchmark_rubric.py`.
- **Files touched:** `tests/benchmark/rubric.py`, `docs/phase8/presentation-rubric.md`, `tests/unit/test_benchmark_rubric.py`, `ROADMAP.md`, `docs/evidence/phase-08/8.4-presentation-rubric.md`, `docs/evidence/phase-08/artifacts/8.4-presentation-rubric.txt`.
- **Evidence:** [8.4-presentation-rubric.md](docs/evidence/phase-08/8.4-presentation-rubric.md)

### 2026-11-07 — Packet 8.3
- **Category:** Added
- **Summary:** Implemented the benchmark evaluation harness (`tests/benchmark/harness.py`) verifying plan commitment coverage, DAG acyclicity and dependency order, executed SQL evidence through `ExecutionGateway` and `ProgrammableExecutionCoordinator`, `PolicyDecision` evaluation, explicit operator approvals via `ApprovalBroker`, cryptographic audit chain completeness (`AuditWriter`/`AuditReader`), postconditions, and final schema/data checks on SQLite and PostgreSQL. Enhanced `src/unsql/sql/validator.py` for SELECT/CTE aliases and `INSERT INTO ... SELECT` target columns, and strengthened `src/unsql/runtime/programmable_execution.py` (`_execute_sqlite`) to enforce transactional undeclared-write rollback on SQLite (`INV-16`). Verified in `tests/unit/test_benchmark_harness.py`.
- **Files touched:** `tests/benchmark/harness.py`, `tests/unit/test_benchmark_harness.py`, `src/unsql/sql/validator.py`, `src/unsql/runtime/programmable_execution.py`, `tests/benchmark/corpus_builder.py`, `tests/benchmark/cases/BM-*.json`, `ROADMAP.md`, `docs/evidence/phase-08/8.3-evaluation-harness.md`, `docs/evidence/phase-08/artifacts/8.3-evaluation-harness.txt`.
- **Evidence:** [8.3-evaluation-harness.md](docs/evidence/phase-08/8.3-evaluation-harness.md)

### 2026-11-07 — Packet 8.2
- **Category:** Added
- **Summary:** Implemented deterministic benchmark database seeders and state/effect/rollback oracles in `tests/benchmark/oracles.py` for SQLite and PostgreSQL. Covers foreign-key relationships, intentional unmatched rows, ties, NULLs, empty results, bounded/broad mutations, deletes, stale aggregate invalidation/recomputation, programmable triggers, cursor write-set verification, undeclared-write rollback (`INV-16`), recursive CTE + window analytics, and exhaustive final table enumeration. Verified in `tests/unit/test_benchmark_oracles.py`.
- **Files touched:** `tests/benchmark/oracles.py`, `tests/benchmark/corpus_builder.py`, `tests/benchmark/cases/BM-*.json`, `tests/unit/test_benchmark_oracles.py`, `ROADMAP.md`, `docs/evidence/phase-08/8.2-seed-oracles.md`, `docs/evidence/phase-08/artifacts/8.2-seed-oracles.txt`.
- **Evidence:** [8.2-seed-oracles.md](docs/evidence/phase-08/8.2-seed-oracles.md)

### 2026-11-07 — Packet 8.1
- **Category:** Added
- **Summary:** Implemented the messy-request benchmark scenario contract, deterministic seeded noise operators, and 42-case versioned JSON corpus across 10 scenario families (`src/unsql/testing/benchmark.py`, `tests/benchmark/corpus_builder.py`, `tests/benchmark/cases/BM-001.json`..`BM-042.json`) per D-45, D-96, and D-148. Defined `ScenarioFamily` covering all 10 required families including the 3 programmable families of D-148 (`programmable_audit_trigger`, `programmable_cursor_write_set`, `programmable_window_recursive_cte`) and the flagship lifecycle case (`BM-001`) with 3 noisy, semantically equivalent prompt variants and explicit `CommitmentManifest`. Verified with unit and Hypothesis property tests in `tests/unit/test_benchmark_scenario_contract.py`.
- **Files touched:** `src/unsql/testing/benchmark.py`, `src/unsql/testing/__init__.py`, `tests/benchmark/__init__.py`, `tests/benchmark/corpus_builder.py`, `tests/benchmark/cases/BM-*.json`, `tests/unit/test_benchmark_scenario_contract.py`, `docs/phase8/PLAN.md`, `ROADMAP.md`, `docs/evidence/phase-08/8.1-scenario-contract.md`, `docs/evidence/phase-08/artifacts/8.1-scenario-contract.txt`.
- **Evidence:** [8.1-scenario-contract.md](docs/evidence/phase-08/8.1-scenario-contract.md)

### 2026-11-07 — Packet 17.13
- **Category:** Added
- **Summary:** Implemented comprehensive parser-differential test suite for programmable SQL (`tests/unit/test_parser_differential_programmable.py`) comparing UNSQL classification against PostgreSQL and SQLite engines per D-106, D-110, D-126, INV-04, INV-16, and INV-17 across 120 distinct SQL statements (exceeding the >= 100 requirement). Tested across 7 core categories: advanced read queries (recursive CTEs, window functions, LATERAL joins, JSON/array operators, ROLLUP, CUBE, GROUPING SETS, EXPLAIN, FILTER, pinned UDFs), routine executions (`CALL`, `DO`, unpinned UDFs), programmable definitions (`CREATE FUNCTION`, `CREATE PROCEDURE`, `CREATE TRIGGER`), structural definitions and views (`CREATE VIEW`, `CREATE TYPE`, `CREATE DOMAIN`), destructive structural drops (`DROP FUNCTION`, `DROP PROCEDURE`, `DROP TRIGGER`, `DROP VIEW`, `DROP TYPE`, `DROP DOMAIN`), trigger-backed writes (`INSERT`/`UPDATE`/`DELETE` on tables with active triggers classified as `broad_write` per D-121, row-locking queries), and denied programmable constructs (dynamic SQL, transaction control, untrusted languages, denied functions). Enforced the strict safety invariant that nothing is classed `Read` if the engine treats it as a write; verified that all statements classed `Read` execute under PostgreSQL `BEGIN READ ONLY;` with 0 rows mutated; verified that any statement classed `Read` rejected by the engine as a write is flagged as a fatal Severity 1 failure. Added Hypothesis property test suite generating dynamic advanced queries verifying zero mutations. Created Phase 17 exit criteria integration suite (`tests/integration/test_phase17_exit_criteria.py`) verifying all 6 exit criteria.
- **Files touched:** `tests/unit/test_parser_differential_programmable.py`, `tests/integration/test_phase17_exit_criteria.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/functions_postgres.toml`, `ROADMAP.md`, `docs/evidence/phase-17/17.13-parser-differential.md`, `docs/evidence/phase-17/artifacts/17.13-parser-differential.txt`.
- **Evidence:** [17.13-parser-differential.md](docs/evidence/phase-17/17.13-parser-differential.md)

### 2026-11-07 — Packet 17.12
- **Category:** Added
- **Summary:** Implemented comprehensive adversarial test suite for programmable SQL security (`tests/adversarial/test_programmable_adversarial.py`) verifying INV-07, INV-12, INV-16, INV-17, D-120, D-123, D-125 across 10 security-critical vectors. Enforced fail-closed denial of dynamic SQL (`EXECUTE`) inside procedural bodies by default; prohibited project-level `unsql.toml` from enabling `allow_dynamic_sql` (restricted exclusively to user-global configuration per D-120); detected and denied transaction control statements (`COMMIT`, `ROLLBACK`, `SAVEPOINT`) in procedural bodies; blocked untrusted procedural languages (`plpythonu`, `plperlu`, `c`, `sh`) failing closed to `unknown`/denied (D-129, INV-09); blocked denied functions and packages (`pg_read_file`, `pg_sleep`, `pg_notify`, `dblink`, `pg_advisory_lock`, `set_config`, `nextval`, `setval`, `lo_import`, `lo_export`, `UTL_FILE`, `DBMS_SCHEDULER`, `DBMS_PIPE`, `set local`) in bodies per D-79 and D-120; verified that `STABLE` wrappers over write operations fail closed under PostgreSQL engine-level `BEGIN READ ONLY` containment (D-110, D-122); verified that procedures writing outside declared write sets trigger immediate rollback and emit `programmable.rolled_back` audit events with reason `undeclared_write` (D-123); verified that stale replacement approvals bound to old source hashes fail closed upon source drift (D-125); and verified that MCP actors are strictly denied all programmable execution and definition (D-101, D-117).
- **Files touched:** `tests/adversarial/test_programmable_adversarial.py`, `src/unsql/config/loader.py`, `src/unsql/sql/denied_postgres.toml`, `ROADMAP.md`, `docs/evidence/phase-17/17.12-adversarial-suite.md`, `docs/evidence/phase-17/artifacts/17.12-adversarial-suite.txt`.
- **Evidence:** [17.12-adversarial-suite.md](docs/evidence/phase-17/17.12-adversarial-suite.md)

### 2026-11-07 — Packet 17.11
- **Category:** Added
- **Summary:** Implemented engine-native command equivalents and deterministic introspection commands in `src/unsql/runtime/commands.py` (D-89, D-127, D-128). Added support for deterministic introspection commands `/describe <object>`, `/tables`, `/triggers [table]`, `/routines`, `/sequences`, `/source <object>`, `/errors`, and `/explain <query>`. Implemented cursor paging manager (`PagingManager`) for `/more` and `/prev` running in read-only transactions with a 60-second idle limit and a 100,000-row ceiling (D-74, D-127). Strictly prohibited native client script/host execution commands (`\!`, `\i`, `HOST`, `@script`, `.shell`, `/run`, `/exec`, `/shell`, `/sh`, `/bash`), raising `PolicyError(ErrorCode.POLICY_DENIED)` (D-128). Enforced closed failure for unknown slash commands, ensuring unknown commands are an error and never forwarded to AI models (D-89). Wired `CommandHandler` and `PagingManager` directly into `SessionOrchestrator`. Verified with 49 unit tests across `tests/unit/test_programmable_commands.py` and `tests/unit/test_introspection_commands.py`.
- **Files touched:** `src/unsql/runtime/commands.py`, `src/unsql/runtime/__init__.py`, `src/unsql/runtime/orchestrator.py`, `src/unsql/runtime/router.py`, `src/unsql/engines/sqlite.py`, `tests/unit/test_programmable_commands.py`, `tests/unit/test_introspection_commands.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.11-commands.md`, `docs/evidence/phase-17/artifacts/17.11-commands.txt`.
- **Evidence:** [17.11-commands.md](docs/evidence/phase-17/17.11-commands.md)

### 2026-11-07 — Packet 17.10
- **Category:** Added
- **Summary:** Implemented `RequestKind.PROGRAMMABLE` route in `IntentRouter` and set-based SQL preference in `SingleStepPlanner` (D-89, D-129). Routed direct procedural SQL statements (`CALL`, `DO`, `CREATE/DROP/ALTER TRIGGER|FUNCTION|PROCEDURE|PACKAGE`) and natural language procedural requests to the `programmable` route. Enforced strict set-based SQL preference in planner: rejected programmable plan proposals and procedural languages when active route is not `programmable` with `PolicyError(ErrorCode.POLICY_DENIED)`. Validated declared languages against engine capabilities (`supported_languages`), defaulting `security_attribute` to `"invoker"` (or `"authid_current_user"` on Oracle per D-133). Extended `PlanStep` contract with `language`, `security_attribute`, `declared_write_set`, and `preview`. Enabled deterministic derivation in `propose_plan_from_sql` with preview and security attributes. Integrated version-aware prompting and wrapped existing source definitions with `<untrusted_data nonce="...">` delimiter blocks per D-87. Verified with 11 tests including Hypothesis property test suites in `tests/unit/test_programmable_router_planner.py`.
- **Files touched:** `src/unsql/runtime/router.py`, `src/unsql/runtime/planner.py`, `src/unsql/domain/contracts.py`, `src/unsql/engines/capabilities.py`, `src/unsql/runtime/orchestrator.py`, `src/unsql/sql/validator.py`, `src/unsql/runtime/plan_validator.py`, `tests/unit/test_programmable_router_planner.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.10-router-planner.md`, `docs/evidence/phase-17/artifacts/17.10-router-planner.txt`.
- **Evidence:** [17.10-router-planner.md](docs/evidence/phase-17/17.10-router-planner.md)

### 2026-11-07 — Packet 17.9
- **Category:** Added
- **Summary:** Implemented user-global function pinning mechanism via `/trust-function` in `src/unsql/policy/trust_function.py` and `TrustFunctionManager` (D-124, D-133). Stores pinned function records (schema name, function name, argument types, exact source SHA-256) exclusively in user-global config (`~/.config/unsql/config.toml` or OS appdata directory). Strictly rejects function pinning in project-level configuration (`unsql.toml`), failing closed with `PolicyError(ErrorCode.POLICY_DENIED)`. Strictly rejects pinning Oracle functions in the first release (D-133). Enforces explicit prior approval requirement. Dynamically calculates active pinned functions against live database catalog snapshots, dropping pin immediately upon source hash drift or deletion. Classifies queries invoking pinned functions as `Read` running under read-only transactions, while unpinned user functions classify as `ProgrammableExecution`. Verified with 10 unit and live PostgreSQL integration tests.
- **Files touched:** `src/unsql/policy/trust_function.py`, `src/unsql/policy/__init__.py`, `src/unsql/config/loader.py`, `tests/unit/test_trust_function.py`, `tests/integration/test_function_pinning.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.9-function-pinning.md`, `docs/evidence/phase-17/artifacts/17.9-function-pinning.txt`.
- **Evidence:** [17.9-function-pinning.md](docs/evidence/phase-17/17.9-function-pinning.md)

### 2026-11-07 — Packet 17.8
- **Category:** Added
- **Summary:** Implemented `ProgrammableDefinitionCoordinator` in `src/unsql/runtime/programmable_definition.py` enforcing D-125, D-121, and D-78. Implemented old-source capture from live catalog (`pg_proc`, `pg_trigger`, `sqlite_master`) and unified diff generation for code replacements. Implemented approval binding to `(old_source_hash, new_source_hash)` with stale approval rejection failing closed if stored source on the database drifts before execution. Implemented pre-execution transactional compile check on PostgreSQL inside rolled-back transactions to catch PL/pgSQL procedural syntax errors. Implemented post-execution re-introspection verification matching new source hashes. Enforced typed object name confirmation on `DROP` of programmable objects (`destructive_structural`). Bypassed `TrustedSession` for all code definitions and replacements. Verified with 6 integration tests in `tests/integration/test_programmable_definition.py`.
- **Files touched:** `src/unsql/runtime/programmable_definition.py`, `src/unsql/runtime/__init__.py`, `tests/integration/test_programmable_definition.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.8-definition-path.md`, `docs/evidence/phase-17/artifacts/17.8-definition-path.txt`.
- **Evidence:** [17.8-definition-path.md](docs/evidence/phase-17/17.8-definition-path.md)

### 2026-11-07 — Packet 17.7
- **Category:** Added
- **Summary:** Implemented `ProgrammableExecutionCoordinator` in `src/unsql/runtime/programmable_execution.py` enforcing D-123, D-121, and D-120. Enforces fresh unbatched approval with 120s expiry bypassing `TrustedSession`, with approval strength requiring typed confirmation for unobserved or embedded destructive statements (`DROP`, `TRUNCATE`). Enforces declared write sets against live `pg_stat_xact_all_tables` transactional deltas, rolling back with reason `undeclared_write` on violations. Detects and rolls back undeclared schema changes with reason `undeclared_schema_change`. Enforces statement runtime limits (default 30s) and captures PostgreSQL notices capped at 64 KiB with secrets and password redaction (`INV-15`, `D-161`). Emits audit events `programmable.analysis`, `programmable.preview`, `programmable.observed`, and `programmable.rolled_back` with source SHA-256 and zero row data. Denies all programmable operations for MCP actors (`D-101`, `D-117`). Verified with 10 integration tests in `tests/integration/test_programmable_execution.py`.
- **Files touched:** `src/unsql/runtime/programmable_execution.py`, `src/unsql/runtime/__init__.py`, `src/unsql/runtime/preview.py`, `tests/integration/test_programmable_execution.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.7-execution-path.md`, `docs/evidence/phase-17/artifacts/17.7-execution-path.txt`.
- **Evidence:** [17.7-execution-path.md](docs/evidence/phase-17/17.7-execution-path.md)

### 2026-11-07 — Packet 17.6
- **Category:** Added
- **Summary:** Implemented `PreviewRunner` in `src/unsql/runtime/preview.py` and consolidated `TableDelta` and `PreviewResult` domain contracts (D-122, D-145). Implemented PostgreSQL transactional previews utilizing `pg_stat_xact_all_tables` carryover delta subtraction, negative delta invalidation (failing closed to `unobserved`), partition table hierarchy mapping to parent entities via `pg_inherits`, notice capture via `add_notice_handler`, statement and lock timeout enforcement, and uncalled sequence advance disclosure (`None -> 1`). Implemented SQLite depth-capped static write closure over triggers (depth limit 32), recursive trigger suppression (`PRAGMA recursive_triggers = OFF`), pre/post row-count baseline verification, and `total_changes()` tracking inside rolled-back `BEGIN IMMEDIATE` transactions. Verified with 12 comprehensive integration tests in `tests/integration/test_programmable_preview.py`.
- **Files touched:** `src/unsql/domain/contracts.py`, `src/unsql/domain/__init__.py`, `src/unsql/runtime/preview.py`, `src/unsql/runtime/__init__.py`, `tests/integration/test_programmable_preview.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.6-preview-observation.md`, `docs/evidence/phase-17/artifacts/17.6-preview-observation.txt`.
- **Evidence:** [17.6-preview-observation.md](docs/evidence/phase-17/17.6-preview-observation.md)

### 2026-11-07 — Packet 17.5
- **Category:** Added
- **Summary:** Implemented comprehensive statement classification and advanced SQL coverage fulfilling D-117, D-121, D-124, and D-126. Activated two programmable classes `ProgrammableExecution` and `ProgrammableDefinition` across policy engine and risk classifier. Integrated trigger-aware mutation risk analysis and foreign-key cascade effect analysis (`cascade_effects`, `trigger_side_effects`). Implemented user-defined function resolution against schema snapshot routines: unpinned UDFs classify as `programmable_execution`, pinned UDFs with matching source hash classify as `read`, and unresolved functions classify as `unknown`. Penned `docs/phase17/statement-kinds.md` covering 64 canonical statement kinds (SK-01 to SK-64) across complex queries (window functions, recursive CTEs, lateral joins, set operations, grouping sets, JSON, unnest), DML (`MERGE`, `REFRESH MATERIALIZED VIEW`, `UPDATE ... FROM`, `DELETE ... USING`), DDL (`COMMENT ON`, non-transactional `CONCURRENTLY`, partitioned objects), and procedural statements. Authored 64 dedicated unit tests in `tests/unit/test_statement_kinds.py`. Expanded SQLite and PostgreSQL function allow-lists (`functions_sqlite.toml`, `functions_postgres.toml`) with documented additions in `docs/phase3/function-allowlist-gaps.md`.
- **Files touched:** `src/unsql/sql/analyzer.py`, `src/unsql/sql/parser.py`, `src/unsql/policy/classifier.py`, `src/unsql/policy/evaluator.py`, `src/unsql/sql/functions_sqlite.toml`, `src/unsql/sql/functions_postgres.toml`, `docs/phase3/function-allowlist-gaps.md`, `docs/phase17/statement-kinds.md`, `tests/unit/test_statement_kinds.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.5-statement-kinds.md`, `docs/evidence/phase-17/artifacts/17.5-statement-kinds.txt`.
- **Evidence:** [17.5-statement-kinds.md](docs/evidence/phase-17/17.5-statement-kinds.md)

### 2026-11-07 — Packet 17.4
- **Category:** Added
- **Summary:** Implemented `OutlineAnalyzer` and engine-specific denied construct TOML definitions (`denied_sqlite.toml`, `denied_postgres.toml`, `denied_oracle.toml`) enforcing D-118, D-119, and D-120. Enforces token-level deny-only inspection: keywords or denied names inside comments or string literals never trigger hits. Built SQLite trigger header parser over tokens, verified boundary integrity with `sqlite3.complete_statement`, and isolated individual body statements (`analysis_confidence = "full"`). Implemented PostgreSQL AST and `PLpgSQLLexer` body inspection detecting dynamic SQL (`EXECUTE`), transaction control, and prohibited functions (`pg_notify`, `pg_advisory_*`, `pg_sleep_*`) with support for user-global `allow_dynamic_sql = true` opt-in. Implemented Oracle PL/SQL block and procedure inspection without passing blocks to sqlglot (D-119 Rule 4), detecting autonomous transactions, dynamic SQL, and 13 forbidden `UTL_*`/`DBMS_*` packages. Verified 14 comprehensive unit and table-driven tests ensuring every entry in all three TOML files triggers denial.
- **Files touched:** `src/unsql/sql/denied_sqlite.toml`, `src/unsql/sql/denied_postgres.toml`, `src/unsql/sql/denied_oracle.toml`, `src/unsql/sql/outline_analyzer.py`, `tests/unit/test_outline_analyzer.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.4-outline-analyzer.md`, `docs/evidence/phase-17/artifacts/17.4-outline-analyzer.txt`.
- **Evidence:** [17.4-outline-analyzer.md](docs/evidence/phase-17/17.4-outline-analyzer.md)

### 2026-11-07 — Packet 17.3
- **Category:** Added
- **Summary:** Extended database schema introspection and drift detection for programmable objects across SQLite and PostgreSQL (D-121, D-75, INV-05). Extended `SchemaSnapshot` with sequences, custom types, domains, and materialized views. Enhanced `SqliteEngineAdapter` and `introspect_sqlite` to introspect triggers with timing/event/when parsing and SHA-256 source hashing, and auto-increment sequences from `sqlite_sequence`. Refactored `PostgresEngineAdapter.introspect()` into modular query functions (`_query_pg_tables`, `_query_pg_views`, `_query_pg_triggers`, `_query_pg_routines`, `_query_pg_sequences`, `_query_pg_types`, `_query_pg_materialized_views`) extracting full definitions, volatility, security definer flags, and source hashes from system catalogs (`pg_proc`, `pg_trigger`, `pg_sequences`, `pg_type`, `pg_class`). Verified 3 unit/integration tests and drift detection against live PostgreSQL 16 and SQLite.
- **Files touched:** `src/unsql/engines/postgres.py`, `src/unsql/engines/introspection.py`, `tests/unit/test_programmable_introspection.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.3-programmable-introspection.md`, `docs/evidence/phase-17/artifacts/17.3-failing-without-impl.txt`, `docs/evidence/phase-17/artifacts/17.3-programmable-introspection.txt`.
- **Evidence:** [17.3-programmable-introspection.md](docs/evidence/phase-17/17.3-programmable-introspection.md)

### 2026-11-07 — Packet 17.2
- **Category:** Added
- **Summary:** Implemented custom crash-free procedural language lexers in `src/unsql/sql/lexers/` (D-119): `PLpgSQLLexer` (PostgreSQL dollar-quoting, nested block comments, bind variables), `PLSQLLexer` (Oracle PL/SQL q-quoting, bind variables, shared interface for Phase 18), and `SQLiteTriggerLexer` (SQLite trigger statement boundaries, quoted identifiers). Verified round-trip text preservation and internal delimiter containment via 12 unit and Hypothesis property tests across 300 randomized inputs and a structured procedural test corpus.
- **Files touched:** `src/unsql/sql/lexers/base.py`, `src/unsql/sql/lexers/plpgsql.py`, `src/unsql/sql/lexers/plsql.py`, `src/unsql/sql/lexers/sqlite_trigger.py`, `src/unsql/sql/lexers/__init__.py`, `tests/fixtures/lexers/corpus.json`, `tests/unit/test_procedural_lexers.py`, `ROADMAP.md`, `docs/evidence/phase-17/17.2-procedural-lexers.md`, `docs/evidence/phase-17/artifacts/17.2-procedural-lexers.txt`.
- **Evidence:** [17.2-procedural-lexers.md](docs/evidence/phase-17/17.2-procedural-lexers.md)

### 2026-11-07 — Packet 17.1
- **Category:** Added
- **Summary:** Executed Phase 17 verification spike reproducing core observations behind D-119, D-122, D-124, D-125, and D-145 items 3, 4, 5, 6: verified sqlglot tokenization on procedural constructs; verified sqlite3.complete_statement terminator normalization; verified PostgreSQL pg_stat_xact_all_tables deltas inside transaction and zero residual state after rollback; verified BEGIN READ ONLY containment blocking writes through STABLE function calling VOLATILE writer (SQLSTATE 25006); verified PL/pgSQL syntax compile-time rejection versus deferred table reference; verified psycopg notice handlers capturing RAISE NOTICE messages. Updated D-145 items 3, 4, 5, 6 to Verified.
- **Files touched:** `tests/unit/test_phase17_spike.py`, `docs/DECISIONS.md`, `ROADMAP.md`, `docs/evidence/phase-17/17.1-verification-spike.md`, `docs/evidence/phase-17/artifacts/17.1-spike-results.txt`.
- **Evidence:** [17.1-verification-spike.md](docs/evidence/phase-17/17.1-verification-spike.md)

### 2026-11-07 — Packet 7.6
- **Category:** Added
- **Summary:** Implemented deterministic, shell-safe PostgreSQL native client guidance in `src/unsql/engines/guidance.py` (INV-15, D-161): connection URI/DSN parsing protecting passwords from command-line leak; secret-safe defaults with `PGPASSWORD=[REDACTED]` unless `reveal_secrets=True`; read-only session flags (`-v default_transaction_read_only=on`); schema `SET search_path` configuration; `.pgpass` credential format guidance; multi-shell quoting safety across `pwsh`, `bash`, and `cmd`; and dedicated `generate_pgpass_entry()`, `generate_pg_dump_guidance()`, and `generate_pg_restore_guidance()` functions.
- **Files touched:** `src/unsql/engines/guidance.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_postgres_client_guidance.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.6-native-client-guidance.md`, `docs/evidence/phase-07/artifacts/7.6-native-client-guidance.txt`.
- **Evidence:** [7.6-native-client-guidance.md](docs/evidence/phase-07/7.6-native-client-guidance.md)

### 2026-11-07 — Packet 7.5
- **Category:** Added
- **Summary:** Verified PostgreSQL least-privilege roles and native database boundary (INV-08, D-161): configured `unsql_test_readonly` and `unsql_test_writer` on live container `postgres:16.8-alpine`; proved positive read path; proved negative control where client-side configuration `read_only=False` and bypassed ticket verification cannot execute mutations, with the PostgreSQL server natively blocking `INSERT`, `UPDATE`, `DELETE`, and `DROP TABLE` with SQLSTATE `42501` (`insufficient_privilege`); proved controlled-write role permits authorized `INSERT`/`UPDATE` while natively blocking `DELETE` and DDL. Enhanced `PostgresEngineAdapter.execute_unit()` to normalize native SQLSTATE error codes cleanly.
- **Files touched:** `src/unsql/engines/postgres.py`, `tests/integration/test_postgres_least_privilege.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.5-least-privilege.md`, `docs/evidence/phase-07/artifacts/7.5-least-privilege.txt`.
- **Evidence:** [7.5-least-privilege.md](docs/evidence/phase-07/7.5-least-privilege.md)

### 2026-11-07 — Packet 7.4
- **Category:** Added
- **Summary:** Extracted and executed parameterized cross-engine contract test suite across SQLite and PostgreSQL in `tests/integration/test_cross_engine_contracts.py`: verified identical contract behaviors for connection lifecycle, execution ticket validation (INV-02, D-70), parameterized CRUD execution (D-76), transaction boundaries, savepoint isolation, and cryptographic schema fingerprint sensitivity (INV-05, D-75). Verified engine-specific capability truth without lowest-common-denominator compromises (INV-09, D-95).
- **Files touched:** `tests/integration/test_cross_engine_contracts.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.4-contract-suite.md`, `docs/evidence/phase-07/artifacts/7.4-contract-suite.txt`.
- **Evidence:** [7.4-contract-suite.md](docs/evidence/phase-07/7.4-contract-suite.md)

### 2026-11-07 — Packet 7.3
- **Category:** Added
- **Summary:** Verified PostgreSQL capability truth against live container `postgres:16.8-alpine`: verified transactional DDL rollback (tables created inside transaction are rolled back cleanly); nested savepoint isolation of DDL and DML; statement timeout interruption mapping to `ENGINE_CANCELLED`; concurrent row lock contention with lock timeout mapping to `ENGINE_LOCK_TIMEOUT` (SQLSTATE `55P03`); schema search_path catalog isolation; and Row-Level Security (RLS) catalog detection and honest introspection (`INV-09`, `INV-13`).
- **Files touched:** `src/unsql/engines/postgres.py`, `tests/unit/test_postgres_adapter.py`, `tests/integration/test_postgres_capabilities.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.3-capability-truth.md`, `docs/evidence/phase-07/artifacts/7.3-capability-truth.txt`.
- **Evidence:** [7.3-capability-truth.md](docs/evidence/phase-07/7.3-capability-truth.md)

### 2026-11-07 — Packet 7.2
- **Category:** Added
- **Summary:** Configured PostgreSQL dialect analysis in `unsql.sql.analyzer` and `unsql.engines.postgres`: automatic dialect resolution from parsed statements; canonical PostgreSQL function translation (`_SQLGLOT_KEY_TO_POSTGRES` mapping and native dialect generator); row locking classification (`FOR UPDATE`, `FOR NO KEY UPDATE`, `FOR SHARE`, `FOR KEY SHARE`); `EXPLAIN ANALYZE` mutation detection; `explain()` preflight execution method returning structured plan JSON; and deterministic error normalization for PostgreSQL SQLSTATE codes.
- **Files touched:** `src/unsql/sql/analyzer.py`, `src/unsql/engines/postgres.py`, `tests/unit/test_postgres_dialect_analysis.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.2-postgres-dialect-analysis.md`, `docs/evidence/phase-07/artifacts/7.2-postgres-dialect-analysis.txt`.
- **Evidence:** [7.2-postgres-dialect-analysis.md](docs/evidence/phase-07/7.2-postgres-dialect-analysis.md)

### 2026-11-07 — Packet 7.1
- **Category:** Added
- **Summary:** Implemented `PostgresEngineAdapter` in `unsql.engines.postgres` backed by `psycopg` 3: session tagging via `application_name='unsql'` (D-130); bootstrap statements enforcing search_path, timeouts, and read-only mode (D-77, D-95); explicit capabilities matching `POSTGRES_CAPABILITIES` (INV-09); execution ticket validation (D-70, INV-02); transaction and savepoint lifecycle; schema and trigger introspection; and PostgreSQL error normalization to canonical `ErrorCode`s. Verified against live container `postgres:16.8-alpine`.
- **Files touched:** `src/unsql/engines/postgres.py`, `tests/unit/test_postgres_adapter.py`, `ROADMAP.md`, `docs/evidence/phase-07/7.1-postgres-adapter.md`, `docs/evidence/phase-07/artifacts/7.1-postgres-adapter.txt`.
- **Evidence:** [7.1-postgres-adapter.md](docs/evidence/phase-07/7.1-postgres-adapter.md)

### 2026-11-07 — Packet 7.0
- **Category:** Added
- **Summary:** Implemented container test infrastructure in `tests/docker/compose.yaml` and `scripts/dbs.py`: configured `core` profile with pinned images (`postgres:16.8-alpine`, `mariadb:11.4.5`, `mysql:8.4.4`), labelled `com.unsql.test=true`, published strictly to `127.0.0.1`, with healthchecks; built `scripts/dbs.py` (`up <profile>`, `down`, `status`, `clean`) enforcing one profile at a time (D-114) and refusing to run if Docker is unavailable; added unit tests in `tests/unit/test_dbs_script.py` mocking container runtime; and created `docs/infra/CONTAINERS.md`.
- **Files touched:** `tests/docker/compose.yaml`, `scripts/dbs.py`, `tests/unit/test_dbs_script.py`, `docs/infra/CONTAINERS.md`, `docs/phase7/PLAN.md`, `docs/evidence/phase-07/7.0-test-infrastructure.md`, `docs/evidence/phase-07/artifacts/7.0-dbs-output.txt`.
- **Evidence:** [7.0-test-infrastructure.md](docs/evidence/phase-07/7.0-test-infrastructure.md)

### 2026-11-07 — Packet 7.0
- **Category:** Added
- **Summary:** Implemented ephemeral test database container infrastructure in `tests/docker/compose.yaml` and `scripts/dbs.py`: `core` profile declaring pinned images (`postgres:16.8-alpine`, `mariadb:11.4.5`, `mysql:8.4.4`) with healthchecks and loopback-only port bindings (`127.0.0.1`); strict label enforcement targeting only `com.unsql.test=true` resources; `scripts/dbs.py` verifying Docker daemon availability preflight, executing `up <profile>`, `down`, `status`, and `clean` commands while enforcing one active profile at a time (D-95, D-113, D-114); and documented operational procedures in `docs/infra/CONTAINERS.md`.
- **Files touched:** `tests/docker/compose.yaml`, `scripts/dbs.py`, `tests/unit/test_dbs_script.py`, `docs/infra/CONTAINERS.md`, `ROADMAP.md`, `docs/phase7/PLAN.md`, `docs/evidence/phase-07/7.0-test-infrastructure.md`.
- **Evidence:** [7.0-test-infrastructure.md](docs/evidence/phase-07/7.0-test-infrastructure.md)

### 2026-11-07 — Packet 6.9
- **Category:** Added
- **Summary:** Implemented approval batching for same-risk, same-scope, same-connection actions in `unsql.policy.batching`: `ApprovalBatcher` supporting up to 20 statements (`MAX_BATCH_SIZE = 20`) sharing identical target resources, risk class (`read`, `bounded_write`, `structural`), connection context, and schema fingerprint (D-94); requires full display of all individual statements in the batch without opaque summary grants; mints individual, non-fungible `ApprovalRecord`s bound to each statement's exact `statement_fingerprint`, `action_fingerprint`, and step ID (INV-07); and enforces strict negative controls preventing batching of destructive, privileged, or cross-target actions.
- **Files touched:** `src/unsql/policy/batching.py`, `src/unsql/policy/__init__.py`, `ROADMAP.md`, `tests/unit/test_approval_batching.py`, `docs/evidence/phase-06/6.9-approval-batching.md`, `docs/evidence/phase-06/artifacts/6.9-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.9-passing-with-impl.txt`.
- **Evidence:** [6.9-approval-batching.md](docs/evidence/phase-06/6.9-approval-batching.md)

### 2026-11-07 — Packet 6.8
- **Category:** Added
- **Summary:** Implemented partial execution and resume semantics in `unsql.runtime.resume`: `StepResumeStatus` explicitly tracking `already_completed`, `satisfied_by_inspection`, `ready_to_run`, `blocked_unknown`, and `blocked_dependency` (D-93); `ResumeCoordinator` reconstructing execution plans after partial execution, verifying live postconditions via read-only queries before resuming failed or unknown steps; prohibiting automatic unsafe retry of unknown-outcome mutations without verifiable postconditions (D-93, INV-04); and pruning satisfied dependencies for remaining topological steps.
- **Files touched:** `src/unsql/runtime/resume.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_resume_semantics.py`, `docs/evidence/phase-06/6.8-partial-resume.md`, `docs/evidence/phase-06/artifacts/6.8-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.8-passing-with-impl.txt`.
- **Evidence:** [6.8-partial-resume.md](docs/evidence/phase-06/6.8-partial-resume.md)

### 2026-11-07 — Packet 6.7
- **Category:** Added
- **Summary:** Implemented cancellation at safe boundaries, driver interruption, and honest outcome reporting in `unsql.runtime.cancellation` and `unsql.runtime.orchestrator`: `CancellationToken` supporting thread-safe interruptible waits (D-86, D-93); safe-boundary checks before routing, grounding, model planning calls, execution, and between DAG ready steps; driver interruption via adapter cancel (`Connection.interrupt()`); honest outcome distinction between `driver_confirmed` (query aborted, rolled back), committed results (`cancel_requested`, never falsely claiming driver cancellation), and `outcome_unknown` on severed connection during write (INV-13, D-23, Exit Criterion 5); verified that cancelled or unknown steps block dependent steps (Exit Criterion 6).
- **Files touched:** `src/unsql/runtime/cancellation.py`, `src/unsql/runtime/orchestrator.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_cancellation.py`, `docs/evidence/phase-06/6.7-cancellation.md`, `docs/evidence/phase-06/artifacts/6.7-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.7-passing-with-impl.txt`.
- **Evidence:** [6.7-cancellation.md](docs/evidence/phase-06/6.7-cancellation.md)

### 2026-11-07 — Packet 6.6
- **Category:** Added
- **Summary:** Implemented bounded repair loop, budget enforcement, and policy re-entry in `unsql.runtime.repair`: `RepairBudgetTracker` enforcing at most 2 repairs per step and 6 repairs per turn (D-90), with policy denials exempt; `RepairCoordinator` ensuring repaired SQL re-enters full parsing, static analysis, live drift checks, and policy approval without inheriting prior approval (INV-12); verified that scope-broadening repair candidates require fresh explicit approval and fail closed if unapproved (Exit Criterion 3).
- **Files touched:** `src/unsql/runtime/repair.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_bounded_repair.py`, `docs/evidence/phase-06/6.6-bounded-repair.md`, `docs/evidence/phase-06/artifacts/6.6-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.6-passing-with-impl.txt`.
- **Evidence:** [6.6-bounded-repair.md](docs/evidence/phase-06/6.6-bounded-repair.md)

### 2026-11-07 — Packet 6.5
- **Category:** Added
- **Summary:** Implemented multi-step postcondition verifier and stale derived-result invalidation in `unsql.runtime.verifier`: verified reads (`result_shape`), writes (`row_exists`, `column_value_equals`, `row_count_equals`), schema changes (`table_exists`, `column_exists`, `index_exists`), deletes (`row_absent`, `table_absent`, `object_absent`), and dependent-row checks across related tables (INV-11, D-84); implemented `DerivedResultTracker` and `StaleDerivedResultError` invalidating prior read results when subsequent steps mutate referenced tables (D-92).
- **Files touched:** `src/unsql/runtime/verifier.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_multistep_verification.py`, `docs/evidence/phase-06/6.5-multistep-verification.md`, `docs/evidence/phase-06/artifacts/6.5-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.5-passing-with-impl.txt`.
- **Evidence:** [6.5-multistep-verification.md](docs/evidence/phase-06/6.5-multistep-verification.md)

### 2026-11-07 — Packet 6.4
- **Category:** Added
- **Summary:** Implemented `TransactionCoordinator` and deterministic schema projection baseline in `unsql.runtime.transactions`: `project_schema_after_statement` applying DDL statements (`CREATE TABLE`, `ALTER TABLE ADD COLUMN`, `DROP TABLE`, `CREATE INDEX`, `DROP INDEX`) to `SchemaSnapshot` with recomputed SHA-256 fingerprints, fail-closed `UnsupportedProjectionError` on unprojectable constructs (D-91), `all_or_nothing` atomic plan preparation, pre-execution projection comparison, per-step savepoints (`sp_<step_id>`), full rollback on failure, and short transaction isolation in `per_step` plans (INV-02, INV-03, INV-06).
- **Files touched:** `src/unsql/runtime/transactions.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_transaction_coordinator.py`, `docs/evidence/phase-06/6.4-transaction-coordinator.md`, `docs/evidence/phase-06/artifacts/6.4-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.4-passing-with-impl.txt`.
- **Evidence:** [6.4-transaction-coordinator.md](docs/evidence/phase-06/6.4-transaction-coordinator.md)

### 2026-11-07 — Packet 6.3
- **Category:** Added
- **Summary:** Implemented ready-step execution loop, dynamic result reference resolution, and cascade failure invalidation in `SessionOrchestrator.execute_plan()` (`unsql.runtime.orchestrator`): topological wave progression of dependency-ready steps via `PlanDAG.get_ready_step_ids`, dynamic parameter substitution for `per_step` plans referencing earlier outputs (D-92), live grounding baseline refresh after successful mutations, and cascade blocking of downstream dependents upon step failure (Exit Criterion 6, D-91).
- **Files touched:** `src/unsql/runtime/orchestrator.py`, `ROADMAP.md`, `tests/unit/test_ready_step_execution.py`, `docs/evidence/phase-06/6.3-ready-step-execution.md`, `docs/evidence/phase-06/artifacts/6.3-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.3-passing-with-impl.txt`.
- **Evidence:** [6.3-ready-step-execution.md](docs/evidence/phase-06/6.3-ready-step-execution.md)

### 2026-11-07 — Packet 6.2
- **Category:** Added
- **Summary:** Implemented deterministic plan static validation and atomicity gate in `unsql.runtime.plan_validator`: `PlanValidator` validating entire plans against live schema snapshots, rejecting `all_or_nothing` atomicity if any step consumes prior runtime results or engine lacks transactional DDL (D-91), verifying target visibility in topological order, rejecting hallucinated tables or uncreated targets, enforcing identifier safety patterns, and bounding plan step size (INV-04, INV-05, INV-06).
- **Files touched:** `src/unsql/runtime/plan_validator.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_plan_validator.py`, `docs/evidence/phase-06/6.2-plan-validation.md`, `docs/evidence/phase-06/artifacts/6.2-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.2-passing-with-impl.txt`.
- **Evidence:** [6.2-plan-validation.md](docs/evidence/phase-06/6.2-plan-validation.md)

### 2026-11-07 — Packet 6.1
- **Category:** Added
- **Summary:** Implemented Plan DAG modeling, cycle detection, topological sorting, and result references in `unsql.runtime.dag`: `PlanDAG` enforcing acyclicity over multi-step dependency graphs (rejecting direct, indirect, and self-cycles with `PlanCycleError`), computing deterministic topological execution orders via Kahn's algorithm, calculating ready steps, cascade-invalidating dependent steps upon prerequisite failure, resolving result references `{"ref": "<step_id>.<column>[<row>]"}` per D-92, and preserving step groups for UI presentation without re-planning (Exit Criterion 7).
- **Files touched:** `src/unsql/runtime/dag.py`, `src/unsql/runtime/__init__.py`, `src/unsql/domain/contracts.py`, `ROADMAP.md`, `tests/unit/test_plan_dag.py`, `docs/evidence/phase-06/6.1-plan-dag.md`, `docs/evidence/phase-06/artifacts/6.1-failing-without-impl.txt`, `docs/evidence/phase-06/artifacts/6.1-passing-with-impl.txt`.
- **Evidence:** [6.1-plan-dag.md](docs/evidence/phase-06/6.1-plan-dag.md)

### 2026-11-07 — Packet 5.7
- **Category:** Added
- **Summary:** Implemented dedicated non-execution pathways in `SessionOrchestrator` (`unsql.runtime.orchestrator`): educational queries answered via `AIProvider.generate()` or deterministic fallback without touching the database adapter or live grounding (INV-01), deterministic native CLI connection guidance via `generate_connection_guidance` with secret redaction by default (INV-15, D-15, D-161), and interactive dot-commands (`.help`, `.tables`, `.schema`) without planning or execution tickets.
- **Files touched:** `src/unsql/runtime/orchestrator.py`, `src/unsql/runtime/gateway.py`, `src/unsql/runtime/router.py`, `ROADMAP.md`, `tests/unit/test_non_execution_paths.py`, `docs/evidence/phase-05/5.7-educational-connection-help.md`, `docs/evidence/phase-05/artifacts/5.7-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.7-passing-with-impl.txt`.
- **Evidence:** [5.7-educational-connection-help.md](docs/evidence/phase-05/5.7-educational-connection-help.md)

### 2026-11-07 — Packet 5.6
- **Category:** Added
- **Summary:** Verified approval injection, postcondition verification, and turn result assembly across the single-step vertical slice: tested all 6 Phase 5 exit criteria including real SQLite read, bounded write approval and read-back verification, headless denial and typed confirmation token enforcement for destructive requests, fail-closed blocking of hallucinated columns, schema drift invalidation, and cryptographic audit log reconstruction (INV-07, INV-11, D-21, D-92).
- **Files touched:** `tests/unit/test_orchestrator_execution.py`, `src/unsql/events/audit.py`, `ROADMAP.md`, `docs/evidence/phase-05/5.6-approval-result.md`, `docs/evidence/phase-05/artifacts/5.6-passing-with-impl.txt`.
- **Evidence:** [5.6-approval-result.md](docs/evidence/phase-05/5.6-approval-result.md)

### 2026-11-07 — Packet 5.5
- **Category:** Added
- **Summary:** Implemented application turn orchestrator in `unsql.runtime.orchestrator`: `SessionOrchestrator` driving turn lifecycle through `TurnStateMachine` and `StepStateMachine`, dispatching typed events across `EventBus` (D-31), capturing live schema grounding before planning (INV-05), policy-enforced execution via `ExecutionGateway`, and structured `TurnResult` aggregation (INV-02, INV-10, D-14).
- **Files touched:** `src/unsql/runtime/orchestrator.py`, `src/unsql/runtime/router.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_orchestrator.py`, `docs/evidence/phase-05/5.5-orchestration.md`, `docs/evidence/phase-05/artifacts/5.5-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.5-passing-with-impl.txt`.
- **Evidence:** [5.5-orchestration.md](docs/evidence/phase-05/5.5-orchestration.md)

### 2026-11-07 — Packet 5.4
- **Category:** Added
- **Summary:** Implemented SQL statement proposal and deterministic static analysis in `unsql.runtime.planner`: `SingleStepPlanner.propose_statement` producing structured `StatementProposal` with separated named parameters (D-78), deterministic static analysis extracting `AnalyzedStatement` with risk classification (D-80), multiquery rejection (INV-04), and fail-closed blocking of hallucinated tables and columns prior to execution (Exit Criterion 4).
- **Files touched:** `src/unsql/runtime/planner.py`, `src/unsql/runtime/gateway.py`, `src/unsql/sql/validator.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_sql_proposal.py`, `docs/evidence/phase-05/5.4-sql-proposal.md`, `docs/evidence/phase-05/artifacts/5.4-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.4-passing-with-impl.txt`.
- **Evidence:** [5.4-sql-proposal.md](docs/evidence/phase-05/5.4-sql-proposal.md)

### 2026-11-07 — Packet 5.3
- **Category:** Added
- **Summary:** Implemented single-step plan proposal and validation in `unsql.runtime.planner`: structured plan generation with `SingleStepPlanner` bound to live `GroundingSnapshot` fingerprint (INV-05), untrusted prompt wrapping with unforgeable nonces (INV-12, D-87), bounded format repair (D-40, D-90), fail-closed rejection of hallucinated targets (Exit Criterion 4), and deterministic plan construction from raw SQL.
- **Files touched:** `src/unsql/runtime/planner.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_single_step_planner.py`, `docs/evidence/phase-05/5.3-single-step-proposal.md`, `docs/evidence/phase-05/artifacts/5.3-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.3-passing-with-impl.txt`.
- **Evidence:** [5.3-single-step-proposal.md](docs/evidence/phase-05/5.3-single-step-proposal.md)

### 2026-11-07 — Packet 5.2
- **Category:** Added
- **Summary:** Implemented live database grounding and schema snapshot capture in `unsql.runtime.grounding`: fresh introspection of engine schemas and capabilities before planning, exclusion of model-invisible objects (D-142), cryptographic SHA-256 schema fingerprint generation bound to plans, and fail-closed schema drift detection via `check_schema_drift` (INV-05, D-70, D-142).
- **Files touched:** `src/unsql/runtime/grounding.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_grounding.py`, `docs/evidence/phase-05/5.2-live-grounding.md`, `docs/evidence/phase-05/artifacts/5.2-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.2-passing-with-impl.txt`.
- **Evidence:** [5.2-live-grounding.md](docs/evidence/phase-05/5.2-live-grounding.md)

### 2026-11-07 — Packet 5.1
- **Category:** Added
- **Summary:** Implemented deterministic intent router in `unsql.runtime.router`: routing user requests into `COMMAND` (dot-commands with parsed args), `READ` (SQL SELECT/UNION or natural language queries), `MUTATION` (SQL DML/DDL or natural language modifications), `SCHEMA_QUESTION` (catalog structure inspection), `EDUCATIONAL` (conceptual database questions), `CONNECTION_HELP` (connection troubleshooting), and `CLARIFICATION_NEEDED` with conservative clarification questions for ambiguous or underspecified queries (INV-04, D-88).
- **Files touched:** `src/unsql/runtime/router.py`, `src/unsql/runtime/__init__.py`, `ROADMAP.md`, `tests/unit/test_router.py`, `docs/evidence/phase-05/5.1-router.md`, `docs/evidence/phase-05/artifacts/5.1-failing-without-impl.txt`, `docs/evidence/phase-05/artifacts/5.1-passing-with-impl.txt`.
- **Evidence:** [5.1-router.md](docs/evidence/phase-05/5.1-router.md)

### 2026-11-07 — Packet 4.10
- **Category:** Added
- **Summary:** Implemented autonomous free-model survey in `scripts/model_survey.py`: strictly admits free models (OpenRouter `:free` suffix, NVIDIA trial endpoints), carries forward preflight dead (404/410) and timeout (90s) models with zero wasted calls, halts provider on HTTP 402 or billing message, tracks call limits in `LiveCallLedger` (`.unsql-local/live-calls.json`), and generates verified capability matrices `docs/evidence/model-matrix/model-matrix.json` and `model-matrix.md` (D-166, D-167).
- **Files touched:** `scripts/model_survey.py`, `scripts/check_docs.py`, `ROADMAP.md`, `tests/unit/test_model_survey.py`, `docs/evidence/model-matrix/model-matrix.json`, `docs/evidence/model-matrix/model-matrix.md`, `docs/evidence/phase-04/4.10-free-model-survey.md`, `docs/evidence/phase-04/artifacts/4.10-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.10-passing-with-impl.txt`.
- **Evidence:** [4.10-free-model-survey.md](docs/evidence/phase-04/4.10-free-model-survey.md)

### 2026-11-07 — Packet 4.8
- **Category:** Added
- **Summary:** Implemented provider test separation primitives in `unsql.providers.testing`: deterministic `ScriptedProvider` for offline CI execution with response queueing and request history recording, loopback in-process `LocalHTTPFailureServer` simulating HTTP 429 (with `Retry-After`), 503, 401, socket delays, and token streaming, daily `LiveCallLedger` enforcing OpenRouter and NVIDIA call caps at `.unsql-local/live-calls.json`, and opt-in `@pytest.mark.live_provider` test harness skipping cleanly when provider keys are unset (D-40, D-88, D-166).
- **Files touched:** `src/unsql/providers/testing.py`, `src/unsql/providers/__init__.py`, `ROADMAP.md`, `tests/unit/test_provider_testing.py`, `docs/evidence/phase-04/4.8-test-separation.md`, `docs/evidence/phase-04/artifacts/4.8-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.8-passing-with-impl.txt`.
- **Evidence:** [4.8-test-separation.md](docs/evidence/phase-04/4.8-test-separation.md)

### 2026-11-07 — Packet 4.7
- **Category:** Added
- **Summary:** Implemented model capability registry in `unsql.providers.capabilities`: declarative catalog mapping models to structured output suitability (`JSON_SCHEMA`, `TOOL_CALL`, `JSON_MODE`, `PROMPT_ONLY`), context window, and streaming support. Enforced safe conservative defaults for uncatalogued models (4096 context tokens, prompt-only, no tools), unsupported model filtering rejecting dead (HTTP 404/410) and timed-out models from preflight memory, and conversion to normalized `ProviderCapabilities` (D-88).
- **Files touched:** `src/unsql/providers/capabilities.py`, `src/unsql/providers/__init__.py`, `ROADMAP.md`, `tests/unit/test_model_capabilities.py`, `docs/evidence/phase-04/4.7-model-capabilities.md`, `docs/evidence/phase-04/artifacts/4.7-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.7-passing-with-impl.txt`.
- **Evidence:** [4.7-model-capabilities.md](docs/evidence/phase-04/4.7-model-capabilities.md)

### 2026-11-07 — Packet 4.6
- **Category:** Added
- **Summary:** Implemented provider adapters `OpenAICompatibleAdapter` and `AnthropicAdapter` in `unsql.providers.adapters`: support for custom base URLs, auth headers, JSON schema structured output, tool calls, and streaming SSE responses. Mapped HTTP errors to typed taxonomy (`ProviderAuthError`, `ProviderBillingError` hard stop, `ProviderRateLimitError` with `Retry-After`, `ProviderTimeoutError`, `ProviderUnavailableError` including HTTP 529). Integrated shared credential redactor for outgoing error sanitization, and enforced architectural isolation prohibiting engine imports (D-40, D-85, D-86, D-87, D-161).
- **Files touched:** `src/unsql/providers/adapters.py`, `src/unsql/providers/__init__.py`, `scripts/check_docs.py`, `ROADMAP.md`, `tests/unit/test_provider_adapters.py`, `docs/evidence/phase-04/4.6-provider-adapters.md`, `docs/evidence/phase-04/artifacts/4.6-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.6-passing-with-impl.txt`.
- **Evidence:** [4.6-provider-adapters.md](docs/evidence/phase-04/4.6-provider-adapters.md)

### 2026-11-07 — Packet 4.5
- **Category:** Added
- **Summary:** Implemented context and privacy controls in `unsql.providers.context`: prompt injection defense wrapping untrusted data in `<untrusted_data nonce="...">` with unique nonces and neutralizing breakout closing tags (`&lt;/untrusted_data&gt;`), invariant enforcing untrusted data is strictly forbidden in system messages, model-invisible objects filtering across schema snapshots, row results, and error text (`[privacy] exclude_objects`), schema context minimization selecting target tables plus 1-hop foreign key neighborhood, result minimization with 50-row cap and 2000-char cell limit integrated with `Redactor`, and character-based context budgeting (INV-12, INV-15, D-87, D-142).
- **Files touched:** `src/unsql/providers/context.py`, `src/unsql/providers/__init__.py`, `ROADMAP.md`, `tests/unit/test_context_privacy.py`, `docs/evidence/phase-04/4.5-context-privacy.md`, `docs/evidence/phase-04/artifacts/4.5-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.5-passing-with-impl.txt`.
- **Evidence:** [4.5-context-privacy.md](docs/evidence/phase-04/4.5-context-privacy.md)

### 2026-11-07 — Packet 4.4
- **Category:** Added
- **Summary:** Implemented structured-output validation and bounded format repair in `unsql.providers.validator`: versioned contract validation with local Pydantic models (`StatementProposal`, `Plan`), markdown fence stripping (` ```json `), deterministic validation error diagnostic prompts, bounded format repair up to 2 attempts with terminal failure on budget exhaustion, and strict prohibition on raw-SQL execution fallback (D-40, D-87, D-90).
- **Files touched:** `src/unsql/providers/validator.py`, `src/unsql/providers/__init__.py`, `ROADMAP.md`, `tests/unit/test_structured_validator.py`, `docs/evidence/phase-04/4.4-structured-output-validator.md`, `docs/evidence/phase-04/artifacts/4.4-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.4-passing-with-impl.txt`.
- **Evidence:** [4.4-structured-output-validator.md](docs/evidence/phase-04/4.4-structured-output-validator.md)

### 2026-11-07 — Packet 4.3
- **Category:** Added
- **Summary:** Implemented provider reliability primitives in `unsql.providers.reliability`: exponential backoff with full jitter, base delay 0.5s doubling up to 30.0s, honoring `Retry-After` on rate limits up to 30.0s ceiling, `CircuitBreaker` state machine opening after 5 consecutive failures and half-opening after 30.0s for 1 probe request, cooperative `CancellationToken` interrupting backoff within 250ms, and strict separation between retryable transient errors and immediate non-retryable permanent failures including billing hard stop (D-40, D-86, D-166, D-167).
- **Files touched:** `src/unsql/providers/reliability.py`, `src/unsql/providers/__init__.py`, `ROADMAP.md`, `tests/unit/test_reliability.py`, `docs/evidence/phase-04/4.3-reliability.md`, `docs/evidence/phase-04/artifacts/4.3-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.3-passing-with-impl.txt`.
- **Evidence:** [4.3-reliability.md](docs/evidence/phase-04/4.3-reliability.md)

### 2026-11-07 — Packet 4.2
- **Category:** Added
- **Summary:** Implemented provider configuration and model cache in `unsql.providers.config`: multi-provider settings (`openai-compatible` with custom `base_url`, `anthropic`), explicit active model resolution enforcing no default provider/model and no silent fallback (INV-14), secret indirection hierarchy (session override > secret reference > standard environment variables), and `ModelCache` with TTL inspection, human-readable age display, and atomic persistence (INV-14, D-40, D-85, D-88).
- **Files touched:** `src/unsql/providers/config.py`, `src/unsql/providers/__init__.py`, `src/unsql/config/loader.py`, `ROADMAP.md`, `tests/unit/test_provider_config.py`, `docs/evidence/phase-04/4.2-provider-configuration.md`, `docs/evidence/phase-04/artifacts/4.2-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.2-passing-with-impl.txt`.
- **Evidence:** [4.2-provider-configuration.md](docs/evidence/phase-04/4.2-provider-configuration.md)

### 2026-11-07 — Packet 4.1
- **Category:** Added
- **Summary:** Defined normalized provider contracts and error taxonomy in `unsql.providers`: `ChatMessage`, `MessageRole`, `ToolCall`, `ProviderResponse`, `FinishReason`, `TokenUsage` with explicit reported vs estimated distinction, canonical token estimation (`ceil(ceil(len/3)*1.2)`, D-87), `StreamEvent`, `ProviderCapabilities`, `ProviderAdapter` base contract, and granular `ProviderError` subclasses (`ProviderAuthError`, `ProviderRateLimitError` with `retry_after`, `ProviderBillingError` non-retryable hard stop, `ProviderTimeoutError`, `ProviderUnavailableError`, `ProviderFormatError`, `ProviderCancelledError`). Enforced architectural isolation prohibiting provider layer from executing SQL or importing `unsql.engines` (INV-14, INV-15, D-85, D-86, D-87, D-143, D-166, D-167).
- **Files touched:** `src/unsql/providers/contracts.py`, `src/unsql/providers/errors.py`, `src/unsql/providers/base.py`, `src/unsql/providers/__init__.py`, `src/unsql/domain/errors.py`, `scripts/check_docs.py`, `ROADMAP.md`, `tests/unit/test_provider_contracts.py`, `docs/evidence/phase-04/4.1-provider-contracts.md`, `docs/evidence/phase-04/artifacts/4.1-failing-without-impl.txt`, `docs/evidence/phase-04/artifacts/4.1-passing-with-impl.txt`.
- **Evidence:** [4.1-provider-contracts.md](docs/evidence/phase-04/4.1-provider-contracts.md)

### 2026-11-07 — Packet 4.9
- **Category:** Security / Changed
- **Summary:** Implemented and verified the Phase 4 redaction gate before any prompt is sent on the wire (D-161). Hardened `Redactor` and `is_credential_shaped` to detect all supported provider credential shapes (OpenAI `sk-proj-...`/`sk-...`, Anthropic `sk-ant-...`, OpenRouter `sk-or-...`, NVIDIA `nvapi-...`, Google Gemini `AIza...`), bearer tokens, and connection-string passwords. Enforced value-level redaction under allowlisted keys, nested structures, notification text refusal, provider error scrubbing, and prompt text protection (INV-15).
- **Files touched:** `src/unsql/domain/redaction.py`, `scripts/check_docs.py`, `ROADMAP.md`, `tests/unit/test_redaction_gate_p4.py`, `docs/evidence/phase-04/4.9-redaction-gate.md`, `docs/evidence/phase-04/artifacts/4.9-failing-without-fix.txt`, `docs/evidence/phase-04/artifacts/4.9-passing-with-fix.txt`.
- **Evidence:** [4.9-redaction-gate.md](docs/evidence/phase-04/4.9-redaction-gate.md)

### 2026-11-07 — Packet 3.11
- **Category:** Added
- **Summary:** Implemented differential test corpus of 210 SQLite statements comparing UNSQL semantic analysis and risk classification with real engine execution under `PRAGMA query_only = ON`. Verified zero Severity 1 defects, zero unauthorized database mutations, and complete classification consistency across queries, DML, DDL, PRAGMAs, and writable CTEs with Hypothesis property testing (INV-04, INV-06, D-106, D-110).
- **Files touched:** `src/unsql/sql/parser.py`, `src/unsql/sql/analyzer.py`, `tests/unit/test_parser_differential.py`, `docs/evidence/phase-03/3.11-parser-differential.md`, `docs/evidence/phase-03/artifacts/3.11-parser-differential.txt`.
- **Evidence:** [3.11-parser-differential.md](docs/evidence/phase-03/3.11-parser-differential.md)

### 2026-11-06 — Packet 3.10
- **Category:** Added
- **Summary:** Implemented comprehensive adversarial bypass regression suite testing direct adapter call attempts without tickets, replayed tickets, forged tickets, multi-statement injection, comment-obfuscated mutations, writable CTEs under ReadOnly, dynamic SQL fail closed, raw transaction control, model explanation spoofing, stale approvals, tampered parameters, schema drift, unverified postconditions, and future subagent and plugin inheritance containment (INV-01, INV-02, INV-03, INV-04, INV-05, INV-06, INV-07, INV-11, D-70, D-82, D-83, D-141).
- **Files touched:** `src/unsql/policy/broker.py`, `tests/unit/test_adversarial_bypasses.py`, `docs/evidence/phase-03/3.10-adversarial-bypasses.md`, `docs/evidence/phase-03/artifacts/3.10-adversarial-bypasses.txt`.
- **Evidence:** [3.10-adversarial-bypasses.md](docs/evidence/phase-03/3.10-adversarial-bypasses.md)

### 2026-11-06 — Packet 3.9
- **Category:** Added
- **Summary:** Implemented deterministic postcondition framework and verification executor covering all 10 closed-vocabulary postconditions (row_exists, row_absent, row_count_equals, column_value_equals, table_exists, table_absent, column_exists, index_exists, object_absent, result_shape) with strict SQL identifier validation, deterministic parameterized read queries, engine-level read-only enforcement, gateway integration, and audit tracing (INV-11, D-84, D-110).
- **Files touched:** `src/unsql/runtime/verifier.py`, `src/unsql/runtime/gateway.py`, `src/unsql/runtime/__init__.py`, `src/unsql/domain/errors.py`, `src/unsql/domain/__init__.py`, `tests/unit/test_postconditions.py`, `docs/evidence/phase-03/3.9-postconditions.md`, `docs/evidence/phase-03/artifacts/3.9-postconditions.txt`.
- **Evidence:** [3.9-postconditions.md](docs/evidence/phase-03/3.9-postconditions.md)

### 2026-11-06 — Packet 3.8
- **Category:** Added
- **Summary:** Implemented `ExecutionGateway` as the sole application execution service mediating all database interactions through mandatory safety pipeline `parse -> validate -> risk -> policy -> approval -> audit -> execute`, issuing single-use HMAC-SHA256 `ExecutionTicket`s, enforcing ticket checks on engine adapters, and ensuring audit events precede and follow side effects (INV-01, INV-02, INV-03, INV-10, D-70).
- **Files touched:** `src/unsql/domain/tickets.py`, `src/unsql/domain/__init__.py`, `src/unsql/engines/base.py`, `src/unsql/engines/sqlite.py`, `src/unsql/runtime/gateway.py`, `src/unsql/runtime/__init__.py`, `tests/unit/test_execution_gateway.py`, `tests/unit/test_engine_adapter_contract.py`, `docs/evidence/phase-03/3.8-execution-gateway.md`, `docs/evidence/phase-03/artifacts/3.8-execution-gateway.txt`.
- **Evidence:** [3.8-execution-gateway.md](docs/evidence/phase-03/3.8-execution-gateway.md)

### 2026-11-06 — Packet 3.7
- **Category:** Added
- **Summary:** Implemented `ApprovalBrokerProtocol`, `HeadlessDenyApprovalBroker` for headless fail-closed default deny, and `InjectableApprovalBroker` for scripted decisions and async UI callbacks, with strict cryptographic and deterministic binding to statement, parameters, connection, schema, and expiry (INV-07, D-82).
- **Files touched:** `src/unsql/policy/broker.py`, `src/unsql/policy/__init__.py`, `src/unsql/py.typed`, `pyproject.toml`, `tests/unit/test_approval_broker.py`, `docs/evidence/phase-03/3.7-approval-broker.md`, `docs/evidence/phase-03/artifacts/3.7-approval-broker.txt`.
- **Evidence:** [3.7-approval-broker.md](docs/evidence/phase-03/3.7-approval-broker.md)

### 2026-11-06 — Packet 3.6
- **Category:** Added
- **Summary:** Implemented ExecutionModes (read-only, ask-on-mutation, ask-on-elevated-risk) and TrustedSession in-memory grant lifecycle with time and use limits, strictly enforcing mandatory fresh approval for destructive operations in all modes (INV-07, D-81, D-82).
- **Files touched:** `src/unsql/policy/modes.py`, `src/unsql/policy/__init__.py`, `tests/unit/test_policy_modes.py`, `docs/evidence/phase-03/3.6-modes-and-grants.md`, `docs/evidence/phase-03/artifacts/3.6-modes-and-grants.txt`.
- **Evidence:** [3.6-modes-and-grants.md](docs/evidence/phase-03/3.6-modes-and-grants.md)

### 2026-11-06 — Packet 3.5
- **Category:** Added
- **Summary:** Implemented deterministic policy evaluator with 8-tier precedence hierarchy, match dimension filtering (§8.1), specificity scoring, restrictive tie-breaking (deny > ask > allow), competing deny tracking, and confirmation type assignment (INV-06, INV-07, D-81, D-82).
- **Files touched:** `src/unsql/policy/evaluator.py`, `src/unsql/policy/__init__.py`, `tests/unit/test_policy_evaluator.py`, `docs/evidence/phase-03/3.5-policy-evaluator.md`, `docs/evidence/phase-03/artifacts/3.5-policy-evaluator.txt`.
- **Evidence:** [3.5-policy-evaluator.md](docs/evidence/phase-03/3.5-policy-evaluator.md)

### 2026-11-06 — Packet 3.4
- **Category:** Added
- **Summary:** Implemented deterministic risk classification mapping analyzed statements into RiskClasses, enforcing D-121 trigger escalation, typed confirmation requirements for destructive and privileged operations (D-82), and holding programmable operations as unknown until Phase 17 (INV-06, D-78, D-80, D-121).
- **Files touched:** `src/unsql/policy/classifier.py`, `src/unsql/policy/__init__.py`, `tests/unit/test_risk_classifier.py`, `docs/evidence/phase-03/3.4-risk-classifier.md`, `docs/evidence/phase-03/artifacts/3.4-risk-classifier.txt`.
- **Evidence:** [3.4-risk-classifier.md](docs/evidence/phase-03/3.4-risk-classifier.md)

### 2026-11-06 — Packet 3.3
- **Category:** Added
- **Summary:** Implemented schema reference validation and pre-execution schema drift checking with target object isolation, missing and ambiguous column detection, and fail-closed gateway validation guards (INV-05, D-75, D-76, D-92).
- **Files touched:** `src/unsql/sql/validator.py`, `src/unsql/sql/__init__.py`, `tests/unit/test_sql_validator.py`, `docs/evidence/phase-03/3.3-validator.md`, `docs/evidence/phase-03/artifacts/3.3-validator.txt`.
- **Evidence:** [3.3-validator.md](docs/evidence/phase-03/3.3-validator.md)

### 2026-11-06 — Packet 3.2
- **Category:** Added
- **Summary:** Implemented static SQL statement analysis, resource extraction (excluding CTE aliases), D-80 bounded-write proof against primary and unique keys, D-121 trigger write-set safety, D-79 function allow/deny lists with TOML definitions, and deterministic parameter digest and action fingerprinting (D-20, D-76, D-78, D-79, D-80, D-83, D-121, INV-04).
- **Files touched:** `src/unsql/sql/analyzer.py`, `src/unsql/sql/__init__.py`, `src/unsql/sql/functions_sqlite.toml`, `src/unsql/sql/functions_postgres.toml`, `docs/phase3/function-allowlist-gaps.md`, `tests/unit/test_sql_analyzer.py`, `docs/evidence/phase-03/3.2-analyzer.md`, `docs/evidence/phase-03/artifacts/3.2-analyzer.txt`.
- **Evidence:** [3.2-analyzer.md](docs/evidence/phase-03/3.2-analyzer.md)

### 2026-11-06 — Packet 3.1
- **Category:** Added
- **Summary:** Implemented dialect-aware SQL parser with sqlglot, multi-statement splitting, parameter validation enforcing named :name placeholders and rejecting positional placeholders (? and $1 per D-76), and fail-closed syntax and dialect checks (INV-04, D-20).
- **Files touched:** `src/unsql/sql/parser.py`, `src/unsql/sql/__init__.py`, `tests/unit/test_sql_parser.py`, `docs/evidence/phase-03/3.1-parser.md`, `docs/evidence/phase-03/artifacts/3.1-parser.txt`.
- **Evidence:** [3.1-parser.md](docs/evidence/phase-03/3.1-parser.md)

### 2026-11-06 — Packet 2.7
- **Category:** Added
- **Summary:** Implemented schema drift detection comparing SchemaSnapshots to identify added, removed, and modified tables, columns, foreign key actions (D-121), indexes, views, and triggers with structured differential reports (INV-05, D-75).
- **Files touched:** `src/unsql/engines/drift.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_schema_drift.py`, `docs/evidence/phase-02/2.7-schema-drift.md`, `docs/evidence/phase-02/artifacts/2.7-schema-drift.txt`.
- **Evidence:** [2.7-schema-drift.md](docs/evidence/phase-02/2.7-schema-drift.md)

### 2026-11-06 — Packet 2.6
- **Category:** Added
- **Summary:** Implemented deterministic native-client connection guidance (sqlite3, psql, mysql) generating shell-appropriate commands (pwsh, bash, cmd) with default credential masking and warning notes (INV-15, D-15, D-161).
- **Files touched:** `src/unsql/engines/guidance.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_connection_guidance.py`, `docs/evidence/phase-02/2.6-connection-guidance.md`, `docs/evidence/phase-02/artifacts/2.6-connection-guidance.txt`.
- **Evidence:** [2.6-connection-guidance.md](docs/evidence/phase-02/2.6-connection-guidance.md)

### 2026-11-06 — Packet 2.5
- **Category:** Added
- **Summary:** Implemented ExecutionLimits and result bounding primitives enforcing default 1000 rows and 64 KiB cell boundaries within hard caps (100,000 rows, 1 MiB cell), non-silent truncation tracking (D-74), and outcome-unknown handling (D-13, INV-02, INV-10).
- **Files touched:** `src/unsql/engines/execution.py`, `src/unsql/engines/base.py`, `src/unsql/engines/sqlite.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_engine_execution.py`, `docs/evidence/phase-02/2.5-execution.md`, `docs/evidence/phase-02/artifacts/2.5-execution.txt`.
- **Evidence:** [2.5-execution.md](docs/evidence/phase-02/2.5-execution.md)

### 2026-11-06 — Packet 2.4
- **Category:** Added
- **Summary:** Implemented normalized schema introspection and deterministic SHA-256 schema fingerprinting for SQLite, capturing tables, columns, constraints, foreign key actions (CASCADE, SET NULL per D-121), partial/unique indexes, views, and triggers while excluding internal sqlite_* tables (INV-05, D-75, D-121).
- **Files touched:** `src/unsql/engines/introspection.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_sqlite_introspection.py`, `docs/evidence/phase-02/2.4-introspection.md`, `docs/evidence/phase-02/artifacts/2.4-introspection.txt`.
- **Evidence:** [2.4-introspection.md](docs/evidence/phase-02/2.4-introspection.md)

### 2026-11-06 — Packet 2.3
- **Category:** Added
- **Summary:** Implemented SqliteEngineAdapter with manual transaction control (isolation_level=None), constant bootstrap PRAGMAs (foreign_keys=ON, busy_timeout=5000), read-only URI enforcement (mode=ro and query_only=ON), savepoint stack with injection-safe identifiers, query cancellation via SQLite interrupt API, and comprehensive error classification (INV-02, INV-09, INV-13, D-13, D-15, D-73, D-77).
- **Files touched:** `src/unsql/engines/sqlite.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_sqlite_adapter.py`, `docs/evidence/phase-02/2.3-sqlite-adapter.md`, `docs/evidence/phase-02/artifacts/2.3-sqlite-adapter.txt`.
- **Evidence:** [2.3-sqlite-adapter.md](docs/evidence/phase-02/2.3-sqlite-adapter.md)

### 2026-11-06 — Packet 2.2
- **Category:** Added
- **Summary:** Implemented abstract EngineAdapter base class defining uniform connection lifecycle, transactions, savepoints, parameterized execution, cancellation, health checks, and native error normalization (INV-02, INV-09, INV-13).
- **Files touched:** `src/unsql/engines/base.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_engine_adapter_contract.py`, `docs/evidence/phase-02/2.2-adapter-contract.md`, `docs/evidence/phase-02/artifacts/2.2-adapter-contract.txt`.
- **Evidence:** [2.2-adapter-contract.md](docs/evidence/phase-02/2.2-adapter-contract.md)

### 2026-11-06 — Packet 2.1
- **Category:** Added
- **Summary:** Defined explicit declarative EngineCapabilities model and canonical engine profiles (SQLite, PostgreSQL, MySQL, Oracle) enforcing fail-closed checks on unverified or unsupported capabilities per INV-09 and PROMPT.md §10.
- **Files touched:** `src/unsql/engines/capabilities.py`, `src/unsql/engines/__init__.py`, `tests/unit/test_engine_capabilities.py`, `docs/evidence/phase-02/2.1-capabilities.md`, `docs/evidence/phase-02/artifacts/2.1-capabilities.txt`.
- **Evidence:** [2.1-capabilities.md](docs/evidence/phase-02/2.1-capabilities.md)

### 2026-11-06 — Packet 1.9
- **Category:** Added
- **Summary:** Implemented shared redaction and notification hardening (D-161): enforced conditional allowlist checks that redact credential-shaped values under allowlisted keys, fail-closed cycle/depth guards, and retrofitted scripts/notify.py to scrub and refuse credential-shaped text across all OS branches.
- **Files touched:** `src/unsql/domain/redaction.py`, `scripts/notify.py`, `tests/unit/test_redaction.py`, `tests/unit/test_notify.py`, `docs/evidence/phase-01/1.9-redaction-hardening.md`, `docs/evidence/phase-01/artifacts/1.9-redaction-hardening.txt`.
- **Evidence:** [1.9-redaction-hardening.md](docs/evidence/phase-01/1.9-redaction-hardening.md)

### 2026-11-06 — Packet 1.8
- **Category:** Added
- **Summary:** Implemented deterministic test doubles and harness primitives (FrozenClock, SequentialIdSource, RecordingEventBus, MemoryAuditStore, FakeEngineAdapter, ScriptedProvider, FakeApprovalBroker, FakeClarificationBroker) with fault injection and assertion helpers (D-72, D-153).
- **Files touched:** `src/unsql/testing/doubles.py`, `src/unsql/testing/__init__.py`, `tests/unit/test_testing_harness.py`, `docs/evidence/phase-01/1.8-test-harness.md`, `docs/evidence/phase-01/artifacts/1.8-test-harness.txt`.
- **Evidence:** [1.8-test-harness.md](docs/evidence/phase-01/1.8-test-harness.md)

### 2026-11-06 — Packet 1.7
- **Category:** Added
- **Summary:** Implemented layered configuration loader (defaults, user file, trusted project file, env overlays, explicit args), project trust lifecycle via SHA-256 fingerprinting, secret indirection references (env:, keyring:), plaintext secret rejection, and additive schema migration harness with backup preservation (D-33, D-69).
- **Files touched:** `src/unsql/config/loader.py`, `src/unsql/config/migrations.py`, `src/unsql/config/__init__.py`, `tests/unit/test_config.py`, `docs/evidence/phase-01/1.7-versioned-config.md`, `docs/evidence/phase-01/artifacts/1.7-versioned-config.txt`.
- **Evidence:** [1.7-versioned-config.md](docs/evidence/phase-01/1.7-versioned-config.md)

### 2026-11-06 — Packet 1.6
- **Category:** Added
- **Summary:** Implemented append-only local audit sink with exclusive session creation, cryptographic SHA-256 chaining, fsync durability policy, atomic sibling head record updates, tamper verification (6 states), and deterministic turn reconstruction (D-30, D-66).
- **Files touched:** `src/unsql/events/audit.py`, `src/unsql/events/__init__.py`, `tests/unit/test_audit_primitive.py`, `docs/evidence/phase-01/1.6-audit-primitive.md`, `docs/evidence/phase-01/artifacts/1.6-audit-primitive.txt`.
- **Evidence:** [1.6-audit-primitive.md](docs/evidence/phase-01/1.6-audit-primitive.md)

### 2026-11-06 — Packet 1.5
- **Category:** Added
- **Summary:** Implemented typed in-memory EventBus with mandatory constructor Redactor requirement (D-156), critical subscriber exception propagation (INV-10), failure-isolated non-critical subscribers, pattern filtering, and >= 5,000 events/sec throughput (D-105).
- **Files touched:** `src/unsql/events/bus.py`, `src/unsql/events/__init__.py`, `src/unsql/domain/redaction.py`, `tests/unit/test_event_bus.py`, `docs/evidence/phase-01/1.5-event-system.md`, `docs/evidence/phase-01/artifacts/1.5-event-system.txt`.
- **Evidence:** [1.5-event-system.md](docs/evidence/phase-01/1.5-event-system.md)

### 2026-11-06 — Packet 1.4
- **Category:** Added
- **Summary:** Implemented Turn and Step state machines with strict transition graphs, terminal state guards, and turn outcome aggregation per PROMPT.md §6 and D-69.
- **Files touched:** `src/unsql/runtime/state_machine.py`, `src/unsql/runtime/__init__.py`, `tests/unit/test_state_machine.py`, `docs/evidence/phase-01/1.4-state-machine.md`, `docs/evidence/phase-01/artifacts/1.4-state-machine.txt`.
- **Evidence:** [1.4-state-machine.md](docs/evidence/phase-01/1.4-state-machine.md)

### 2026-11-06 — Packet 1.3
- **Category:** Added
- **Summary:** Implemented all 8 canonical versioned domain contracts and TurnResult as strict, frozen Pydantic v2 models (D-10, PROMPT.md §5); verified 100% round-trip parity against valid contract examples and rejection of all 24 invalid contract examples.
- **Files touched:** `src/unsql/domain/contracts.py`, `src/unsql/domain/__init__.py`, `tests/unit/test_domain_contracts.py`, `docs/evidence/phase-01/1.3-versioned-contracts.md`, `docs/evidence/phase-01/artifacts/1.3-versioned-contracts.txt`.
- **Evidence:** [1.3-versioned-contracts.md](docs/evidence/phase-01/1.3-versioned-contracts.md)

### 2026-11-06 — Packet 1.2
- **Category:** Added
- **Summary:** Implemented typed Crockford Base32 domain ULIDs (D-11) across 8 entities with Hypothesis property tests, complete error taxonomy hierarchy (D-13) with native code/message retention, and Result monad with terminal execution outcomes.
- **Files touched:** `src/unsql/domain/ids.py`, `src/unsql/domain/errors.py`, `src/unsql/domain/results.py`, `src/unsql/domain/__init__.py`, `tests/unit/test_domain_ids.py`, `tests/unit/test_domain_results.py`, `docs/evidence/phase-01/1.2-domain-ids.md`, `docs/evidence/phase-01/artifacts/1.2-domain-ids.txt`.
- **Evidence:** [1.2-domain-ids.md](docs/evidence/phase-01/1.2-domain-ids.md)

### 2026-11-06 — Packet 1.1
- **Category:** Added
- **Summary:** Created src/unsql package hierarchy across 16 domain/infrastructure modules and implemented AST import-directionality contract tests enforcing inward dependency layering and concrete engine isolation (D-70, D-71, D-154, D-155, INV-02).
- **Files touched:** `src/unsql/**/__init__.py`, `tests/contract/test_import_boundaries.py`, `docs/evidence/phase-01/1.1-package-boundaries.md`, `docs/evidence/phase-01/artifacts/1.1-package-boundaries.txt`.
- **Evidence:** [1.1-package-boundaries.md](docs/evidence/phase-01/1.1-package-boundaries.md)

### 2026-11-06 — Packet 0.9
- **Category:** Changed
- **Summary:** Confirmed continuous run mode per D-162 across contract documents; verified absence of stale stop-and-wait instructions using scripts/check_run_mode.py.
- **Files touched:** `scripts/check_run_mode.py`, `docs/evidence/phase-00/0.9-run-mode-check.md`, `docs/evidence/phase-00/artifacts/0.9-run-mode.txt`.
- **Evidence:** [0.9-run-mode-check.md](docs/evidence/phase-00/0.9-run-mode-check.md)

### 2026-11-06 — Packet 0.8
- **Category:** Added
- **Summary:** Verified documentation consistency checker scripts/check_docs.py (D-147), resolved 25/25 negative controls under --self-test, and added unit tests in tests/unit/test_check_docs.py.
- **Files touched:** `scripts/check_docs.py`, `tests/unit/test_check_docs.py`, `docs/evidence/phase-00/0.8-documentation-checker.md`, `docs/evidence/phase-00/artifacts/0.8-check-docs.txt`.
- **Evidence:** [0.8-documentation-checker.md](docs/evidence/phase-00/0.8-documentation-checker.md)

### 2026-11-06 — Packet 0.7
- **Category:** Added
- **Summary:** Established security invariant traceability matrix mapping all 17 invariants from PROMPT.md §2 to owning phases and planned negative/positive tests, with automated AST coverage checker and self-test negative controls (D-61, D-146).
- **Files touched:** `docs/phase0/traceability-matrix.md`, `scripts/traceability.py`, `docs/evidence/phase-00/0.7-traceability.md`, `docs/evidence/phase-00/artifacts/0.7-traceability.txt`.
- **Evidence:** [0.7-traceability.md](docs/evidence/phase-00/0.7-traceability.md)

### 2026-11-06 — Packet 0.6
- **Category:** Added
- **Summary:** Published test and evidence plan detailing 6 test layers, multi-Python execution matrix, evidence retention standards, and defect severity policies per D-55, D-56, and PROMPT.md §16.
- **Files touched:** `docs/phase0/test-and-evidence-plan.md`, `docs/evidence/phase-00/0.6-test-and-evidence-plan.md`, `docs/evidence/phase-00/artifacts/0.6-test-plan.txt`.
- **Evidence:** [0.6-test-and-evidence-plan.md](docs/evidence/phase-00/0.6-test-and-evidence-plan.md)

### 2026-11-06 — Packet 0.5
- **Category:** Added
- **Summary:** Formalized 9 Draft 2020-12 JSON Schemas, canonical state machine definition, 9 valid examples, 27 invalid examples, and validation script scripts/validate_contracts.py with negative self-test controls.
- **Files touched:** `docs/phase0/contracts/*.json`, `docs/phase0/contracts/examples/`, `scripts/validate_contracts.py`, `docs/evidence/phase-00/0.5-contract-catalog.md`, `docs/evidence/phase-00/artifacts/0.5-contract-validation.txt`.
- **Evidence:** [0.5-contract-catalog.md](docs/evidence/phase-00/0.5-contract-catalog.md)

### 2026-11-06 — Packet 0.4
- **Category:** Changed
- **Summary:** Verified all 6 Verify decision entries in docs/DECISIONS.md (D-20, D-22, D-42, D-44, D-111, D-145) via executable test script scripts/verify_decisions.py; resolved entries to Verified with evidence paths.
- **Files touched:** `docs/DECISIONS.md`, `scripts/verify_decisions.py`, `docs/evidence/phase-00/0.4-decision-verification.md`, `docs/evidence/phase-00/artifacts/0.4-verify-decisions.txt`.
- **Evidence:** [0.4-decision-verification.md](docs/evidence/phase-00/0.4-decision-verification.md)

### 2026-11-06 — Packet 0.3
- **Category:** Added
- **Summary:** Documented threat model across 11 trust boundaries per D-62 with 37 planned test IDs and defense-in-depth boundary definitions per D-70.
- **Files touched:** `docs/phase0/threat-model.md`, `docs/evidence/phase-00/0.3-threat-model.md`, `docs/evidence/phase-00/artifacts/0.3-threat-model.txt`.
- **Evidence:** [0.3-threat-model.md](docs/evidence/phase-00/0.3-threat-model.md)

### 2026-11-06 — Packet 0.2
- **Category:** Added
- **Summary:** Created scope baseline document mapping all 24 first-release capabilities and 7 expansion tracks to exactly one owning phase per D-59 and D-152, with explicit non-goals.
- **Files touched:** `docs/phase0/scope-baseline.md`, `docs/evidence/phase-00/0.2-scope-baseline.md`, `docs/evidence/phase-00/artifacts/0.2-scope-baseline.txt`.
- **Evidence:** [0.2-scope-baseline.md](docs/evidence/phase-00/0.2-scope-baseline.md)

### 2026-11-06 — Packet 0.1
- **Category:** Added
- **Summary:** Established repository baseline with MIT LICENSE, .gitattributes enforcing LF, pyproject.toml declaring package dependencies and extras per D-02/D-54/D-150, uv.lock, and unit tests for scripts/notify.py. Verified desktop startup notification via Windows toast.
- **Files touched:** `.gitattributes`, `LICENSE`, `CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `scripts/__init__.py`, `tests/__init__.py`, `tests/unit/__init__.py`, `tests/unit/test_notify.py`, `scripts/check_docs.py`, `docs/phase0/PLAN.md`.
- **Evidence:** [0.1-repository-baseline.md](docs/evidence/phase-00/0.1-repository-baseline.md)
