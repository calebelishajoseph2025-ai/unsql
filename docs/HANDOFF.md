# Handoff — UNSQL Autonomous Build Complete

## 2026-11-19 Batch 1 Verification Campaign Status & Hardening

1. **MariaDB Self-Healing Verified**:
   - `MB-0003` permissions error was repaired (granted missing `CREATE DATABASE` privileges to `unsql_admin` on MariaDB).
   - Retest for `MB-0003` PASSED on Attempt 2 and completed regression battery.
   - Solo runner exited after reaching `MB-0006`.
2. **Hardening Against Runaway Retest Runner**:
   - Modified `scripts/run_engine_campaign.py` so that `--retest-case` strictly verifies the failed case, executes the targeted regressions, updates ledgers, and exits with code 0. It no longer cascades into subsequent cases solo.
3. **Structured Output Validator Fix**:
   - `src/unsql/providers/validator.py`: Changed `validate_structured_output` to use `extract_json_from_text(stripped)` instead of strict `fullmatch()`. This fixes cases where LLMs include markdown commentary around JSON proposals (fixing the `MB-0006` format repair exhaustion defect).
   - Verified with 9/9 passing tests in `tests/unit/test_structured_validator.py`.
4. **Current Batch 1 Engine Queue States**:
   - SQLite: Resumes at `MB-0005` (4 passed)
   - MariaDB: Resumes at `MB-0006` (5 passed)
   - PostgreSQL: Resumes at `MB-0002` (1 passed)
   - MySQL: Starts at `MB-0001`
   - Oracle: Starts at `MB-0001`
5. **Action for Parent Orchestrator**:
   - Re-run `MB-0006` retest on MariaDB with the validator fix applied.
   - Launch `scripts/run_all_engines_parallel.py` to drive all 5 engines concurrently.

## 2026-11-17 SQLite terminal acceptance with live NVIDIA inference

The Windows Go TUI replay passed against a fresh SQLite 3.53.1 fixture using the owner's configured NVIDIA key and `nvidia/nemotron-3-ultra-550b-a55b`. All ten natural-language reads matched independent SQLite queries in row order. An approved update changed one fee from 420 to 500 cents, and the denied drop left `delivery_notes` intact. The replay covered all 27 advertised slash commands, verified 89 audit events, and captured the terminal through shell restoration. [Replay and verification](evidence/phase-10/2026-11-17-sqlite-nvidia-tui-e2e.md)

Use `.unsql-local/sqlite-nvidia-final/GALLERY.md` for the continuous ConPTY recording, GIF highlights and 44 captured screens. The planner now keeps column checks on generated reads without assuming a row count. The full replay recovered from six HTTP 429 responses on the same key and model.

## 2026-11-17 Native Oracle terminal acceptance

The Go client passed the requested Windows ConPTY run against Oracle 26ai Free on `localhost:1521/FREEPDB1` as `UNSQL_TUI_E2E`. The full replay covered all 27 advertised slash commands, with 38 command forms across the main and `/quit` runs. Independent Oracle readback, CSV values, denied destructive SQL, reconnect, and the 155-event audit chain were checked. [Run report and reproduction commands](evidence/phase-10/2026-11-17-oracle-tui-e2e.md)

Current local evidence is under `.unsql-local/oracle-tui-final/` and `.unsql-local/oracle-tui-final-quit/`. Use the `GALLERY.md` in the main directory to open the 89 individual captures. The test credential stays in Windows Credential Manager. The focused Python suite passed 155 tests. Broader Oracle procedural tests need a separately provisioned fixture, and the repository-wide mypy baseline remains open.

## 2026-11-17 SQL Server (T-SQL) Readiness Complete & Verified

Microsoft SQL Server 2022 Developer Edition (`16.0.4305.5 X64 Linux`, container `unsql-test-mssql`, port 1433, user `unsql_test`, database `unsql_test_db`) readiness verification is **100% complete**. All requirements specified in the engine prompt contract (`AGENT PROMPT: SQL Server (T-SQL)`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, MS-1 through MS-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on the official SQL Server 2022 container, and recorded in persistent ledgers. The engine is declared **"SQL Server (T-SQL) ready"**.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (MS-1, MS-2, MS-3, MS-4, MS-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/sqlserver/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (407 Passed, 138 Inherited, 39 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/sqlserver/READINESS_REPORT.md` (comprehensive readiness audit report declaring "SQL Server (T-SQL) ready")
  - `docs/engines/sqlserver/STATE.md` (active run memory and status)
  - `docs/engines/sqlserver/FIXLOG.md` (5 categorized fixes: FIX-MS-001 through FIX-MS-005)
  - `docs/engines/sqlserver/LEDGER.csv` and `docs/engines/sqlserver/LEDGER.md` (584-row ledger)
  - `docs/engines/sqlserver/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/sqlserver/baseline/` (independent JSON baselines for MS-1..MS-5)
  - `docs/engines/sqlserver/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Regression Suite:** 71 / 71 unit tests passed (100%).
- **Git Tag:** `engine-sqlserver-verified`.
- **Status:** SQL Server (T-SQL) ready.

## 2026-11-17 SQLite Readiness Complete & Verified

SQLite readiness verification on embedded, file-based (`.unsql-local/sqlite/unsql_working.db`) and in-memory (`:memory:`) SQLite (v3.53.1) is **100% complete**. All requirements specified in the engine prompt contract (`AGENT PROMPT: SQLite`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, SL-1 through SL-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth, and recorded in persistent ledgers. The engine is declared **"SQLite ready"**.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (SL-1, SL-2, SL-3, SL-4, SL-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/sqlite/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (409 Passed, 138 Inherited, 37 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/sqlite/READINESS_REPORT.md` (comprehensive readiness audit report declaring "SQLite ready")
  - `docs/engines/sqlite/STATE.md` (active run memory and status)
  - `docs/engines/sqlite/FIXLOG.md` (3 categorized fixes: FIX-SL-001 through FIX-SL-003)
  - `docs/engines/sqlite/LEDGER.csv` and `docs/engines/sqlite/LEDGER.md` (584-row ledger)
  - `docs/engines/sqlite/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/sqlite/baseline/` (independent JSON baselines for SL-1..SL-5)
  - `docs/engines/sqlite/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-sqlite-verified`.
- **Status:** SQLite ready. Awaiting owner choice of next engine.

## 2026-11-16 Snowflake Readiness Complete & Verified (STATIC Mode)

Snowflake readiness verification in **STATIC mode** is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_SNOWFLAKE.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, SN-1 through SN-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified with live NVIDIA NIM model calls, official `sqlglot` Snowflake dialect parser assertions, dialect-leak linting, required/forbidden construct checks, and surrogate execution for semantic results. Per contract instructions, Snowflake is declared **"Snowflake DIALECT-VERIFIED, not live-verified"**.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (SN-1, SN-2, SN-3, SN-4, SN-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/snowflake/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (358 Dialect-verified, 61 Passed [server-independent], 127 Inherited, 38 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Dialect Leak Audit:** 0 leaks detected across all generated SQL blocks in `docs/engines/snowflake/GENERATED_QUERIES.md`.
- **Deliverables:**
  - `docs/engines/snowflake/READINESS_REPORT.md` (comprehensive readiness audit report declaring "Snowflake DIALECT-VERIFIED, not live-verified")
  - `docs/engines/snowflake/STATE.md` (active run memory and status)
  - `docs/engines/snowflake/FIXLOG.md` (5 categorized fixes: FIX-SN-001 through FIX-SN-005)
  - `docs/engines/snowflake/LEDGER.csv` and `docs/engines/snowflake/LEDGER.md` (584-row ledger)
  - `docs/engines/snowflake/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/snowflake/baseline/` (independent JSON baselines for SN-1..SN-5)
  - `docs/engines/snowflake/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-snowflake-verified`.
- **Status:** Snowflake dialect verification complete. Awaiting owner choice of next engine.

## 2026-11-16 Oracle (PL/SQL) Readiness Complete & Verified

Oracle (PL/SQL) readiness verification on Linux container `unsql-oracle` (`gvenzl/oracle-free:slim`, Oracle Database 23ai Free Release 23.26.3.0.0, port 1522, service `FREEPDB1`, user `unsql_test`) is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_ORACLE.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, OR-1 through OR-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on the official Oracle Free container, and recorded in persistent ledgers.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (OR-1, OR-2, OR-3, OR-4, OR-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/oracle/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (420 Passed, 127 Inherited, 37 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Dialect Leak Audit:** 0 leaks detected across all 67 generated SQL blocks in `docs/engines/oracle/GENERATED_QUERIES.md`.
- **Deliverables:**
  - `docs/engines/oracle/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/oracle/STATE.md` (active run memory and status)
  - `docs/engines/oracle/FIXLOG.md` (5 categorized fixes: FIX-OR-001 through FIX-OR-005)
  - `docs/engines/oracle/LEDGER.csv` and `docs/engines/oracle/LEDGER.md` (584-row ledger)
  - `docs/engines/oracle/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/oracle/baseline/` (independent JSON baselines for OR-1..OR-5)
  - `docs/engines/oracle/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-oracle-verified`.
- **Status:** Oracle (PL/SQL) ready. Awaiting owner choice of next engine.

## 2026-11-16 MySQL (8.4.4 LTS) Readiness Complete & Verified

MySQL (8.4.4 LTS) readiness verification on Linux container `unsql-test-mysql` (`mysql:8.4.4`) is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_MYSQL.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, MY-1 through MY-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on the official MySQL 8.4 LTS container, and recorded in persistent ledgers.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (MY-1, MY-2, MY-3, MY-4, MY-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/mysql/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (416 Passed, 127 Inherited, 41 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Dialect Leak Audit:** 0 leaks detected across all 68 generated SQL blocks in `docs/engines/mysql/GENERATED_QUERIES.md`.
- **Deliverables:**
  - `docs/engines/mysql/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/mysql/STATE.md` (active run memory and status)
  - `docs/engines/mysql/FIXLOG.md` (categorized fix: FIX-001)
  - `docs/engines/mysql/LEDGER.csv` and `docs/engines/mysql/LEDGER.md` (584-row ledger)
  - `docs/engines/mysql/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/mysql/baseline/` (independent JSON baselines for MY-1..MY-5)
  - `docs/engines/mysql/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-mysql-verified`.
- **Status:** MySQL ready. Awaiting owner choice of next engine.

## 2026-11-16 MariaDB (11.4.5 LTS) Readiness Complete & Verified

MariaDB (11.4.5 LTS) readiness verification on Linux container `mariadb:11.4.5-MariaDB-ubu2404` is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_MARIADB.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, MA-1 through MA-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on the official MariaDB container, and recorded in persistent ledgers.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (MA-1, MA-2, MA-3, MA-4, MA-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/mariadb/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (413 Passed, 127 Inherited, 44 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Dialect Leak Audit:** 0 leaks detected across all 85 generated SQL blocks in `docs/engines/mariadb/GENERATED_QUERIES.md`.
- **Deliverables:**
  - `docs/engines/mariadb/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/mariadb/STATE.md` (active run memory and status)
  - `docs/engines/mariadb/FIXLOG.md` (5 categorized fixes: FIX-001 through FIX-005)
  - `docs/engines/mariadb/LEDGER.csv` and `docs/engines/mariadb/LEDGER.md` (584-row ledger)
  - `docs/engines/mariadb/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/mariadb/baseline/` (independent JSON baselines for MA-1..MA-5)
  - `docs/engines/mariadb/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-mariadb-verified`.
- **Status:** MariaDB ready. Awaiting owner choice of next engine.

## 2026-11-16 IBM Db2 (SQL PL) Readiness Complete & Verified

IBM Db2 (SQL PL) readiness verification on Linux LUW Community Edition 11.5.9.0 is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_DB2.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, DB-1 through DB-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on the official Db2 Community Edition container (`icr.io/db2_community/db2:11.5.9.0`), and recorded in persistent ledgers.

- **Stress Cases (Phase A):** **5 / 5 Verified Passed** (DB-1, DB-2, DB-3, DB-4, DB-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 5 / 5 verified JSON artifacts saved in `docs/engines/db2/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (416 Passed, 127 Inherited, 41 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/db2/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/db2/STATE.md` (active run memory and status)
  - `docs/engines/db2/FIXLOG.md` (6 categorized fixes: FIX-001 through FIX-006)
  - `docs/engines/db2/LEDGER.csv` and `docs/engines/db2/LEDGER.md` (584-row ledger)
  - `docs/engines/db2/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/db2/baseline/` (independent JSON baselines for DB-1..DB-5)
  - `docs/engines/db2/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-db2-verified`.
- **Status:** IBM Db2 ready. Awaiting owner choice of next engine.

## 2026-11-16 Amazon Aurora (MySQL & PostgreSQL compatible) Readiness Complete & Verified

Amazon Aurora (dual-flavor: MySQL-compatible and PostgreSQL-compatible) readiness verification is **100% complete**. All requirements specified in the engine prompt contract (`PROMPT_AURORA.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, AU-1 through AU-5 on both flavors), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth on local stand-ins, and recorded in persistent ledgers.

- **Stand-In Notice:** All tests were verified on local stand-in containers (`unsql-test-mysql:8.4.4` and `unsql-test-postgres:16.8-alpine`) emulating Aurora read-only replicas, parameter groups, and writer/reader endpoint behaviors. Everything verified is labelled **"Aurora-compatible stand-in, NOT live Aurora"**.
- **Stress Cases (Phase A):**
  - **Aurora-MySQL Stand-in:** **5 / 5 Verified Passed** (AU-1, AU-2, AU-3, AU-4, AU-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - **Aurora-PostgreSQL Stand-in:** **5 / 5 Verified Passed** (AU-1, AU-2, AU-3, AU-4, AU-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
  - Total Baselines: 10 / 10 verified JSON artifacts saved in `docs/engines/aurora/baseline/`.
- **Edge Cases (Phase B):** **584 / 584 Accounted For** (424 Passed, 127 Inherited, 33 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/aurora/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/aurora/STATE.md` (active run memory and status)
  - `docs/engines/aurora/FIXLOG.md` (9 categorized fixes: FIX-AU-01 through FIX-AU-09)
  - `docs/engines/aurora/LEDGER.csv` and `docs/engines/aurora/LEDGER.md` (584-row ledger)
  - `docs/engines/aurora/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/aurora/baseline/` (independent JSON baselines for AU-1..AU-5 on both flavors)
  - `docs/engines/aurora/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across all artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-aurora-verified`.
- **Status:** Amazon Aurora ready on local stand-ins. Awaiting owner choice of next engine.

## 2026-11-16 Microsoft Access (ACE/Jet SQL) Readiness Complete & Verified

Microsoft Access (ACE/Jet SQL) readiness verification is **100% complete**. All 5 stress cases (AC-1 through AC-5) and all 584 edge case catalog rows (Sections A through V) have been executed, independently verified against deterministic database ground truth, and recorded in persistent ledgers.

- **Stress Cases:** 5 / 5 Verified Passed (AC-1, AC-2, AC-3, AC-4, AC-5), each with verified 3-run fresh-seed stability (15 / 15 successful runs).
- **Edge Cases:** 584 / 584 Accounted For (403 Passed, 127 Inherited, 54 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/access/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/access/STATE.md` (active run memory and status)
  - `docs/engines/access/FIXLOG.md` (6 categorized fixes: FIX-AC-001 through FIX-AC-006)
  - `docs/engines/access/LEDGER.csv` and `docs/engines/access/LEDGER.md` (584-row ledger)
  - `docs/engines/access/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/access/baseline/` (independent JSON baselines for AC-1..AC-5)
  - `docs/engines/access/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across 171 artifacts (`scan_artifacts.py` passed).
- **Git Tag:** `engine-access-verified`.
- **Status:** Microsoft Access ready. Awaiting owner choice of next engine.

## 2026-11-15 PostgreSQL Readiness Complete & Verified

PostgreSQL readiness verification is **100% complete**. All 5 stress cases (PG-1 through PG-5) and all 584 edge case catalog rows (Sections A through V) have been executed, independently verified against deterministic database ground truth, and recorded in persistent ledgers.

- **Stress Cases:** 5 / 5 Verified Passed (PG-1, PG-2, PG-3, PG-4, PG-5), each with verified 3-run fresh-seed stability.
- **Edge Cases:** 584 / 584 Accounted For (529 Passed, 55 Not Applicable, 0 Failed, 0 Blocked, 0 Soft-failed, 0 Catalog Question).
- **Deliverables:**
  - `docs/engines/postgres/READINESS_REPORT.md` (comprehensive readiness audit report)
  - `docs/engines/postgres/STATE.md` (active run memory and status)
  - `docs/engines/postgres/FIXLOG.md` (15 categorized fixes: FIX-001 through FIX-015)
  - `docs/engines/postgres/LEDGER.csv` and `docs/engines/postgres/LEDGER.md` (584-row ledger)
  - `docs/engines/postgres/GENERATED_QUERIES.md` (audited LLM outputs and traces)
  - `docs/engines/postgres/baseline/` (independent JSON baselines for PG-1..PG-5)
  - `docs/engines/postgres/ARCHITECTURE_NOTES.md` and `docs/engines/SHARED_IMPACT_MAP.md` (pipeline and blast radius map)
- **Security Audit:** 0 real API key hits, 0 canary hits across 1,343 artifacts.
- **Git Tag:** `engine-postgres-verified`.
- **Status:** PostgreSQL ready. Awaiting owner choice of next engine.

## 2026-11-12 release verification

The stress and edge-case release gate remains unmet. Live verification now includes the disposable Oracle target from `.env.test` and MySQL/PostgreSQL runs labeled Aurora-compatible. Snowflake received dialect-only checks. A real Access fixture exists at `.unsql-local/stress-2026-11-12/access-scratch.accdb` and still needs an UNSQL adapter. The owner explicitly excluded the original Oracle schema. The standing benchmark accidentally reset benchmark objects there through its fallback DSN. Every later Oracle verification command must validate and explicitly select the disposable target before pytest or the app starts. See the [impact and verification report](evidence/stress-and-edge-2026-11-12.md).

- **Timestamp:** 2026-11-09T17:15:00+05:30
- **Final Completed Phase:** Phase 16 — Team, Enterprise, and Go-to-Market Surfaces (`D-71`, `D-109`, `D-113`, `D-167`, `D-170`)
- **Status:** **ALL PHASES COMPLETE** (0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16) per `D-114`, `D-162`, and `ROADMAP.md`.

---

## Completed in Phase 16 (Team, Enterprise, and Go-to-Market Surfaces)
1. **Packet 16.1 — Entitlements Edge Service:**
   - Implemented `src/unsql/enterprise/entitlements.py` with `EntitlementProvider` protocol (`AllFeaturesEntitlementProvider`, `DenyAllEntitlementProvider`, `StaticEntitlementProvider`) and `check_entitlement()`.
   - Verified D-71 invariant: `entitlements` is strictly at the edge and never imported by `runtime`, `policy`, `sql`, or `engines`.
   - Verified core local execution behaves 100% identically with entitlements enabled or denied.
   - Evidence: `docs/evidence/phase-16/16.1-entitlements.md`.
2. **Packet 16.2 — Organizational Identity & Roles:**
   - Implemented `src/unsql/enterprise/identity.py`: `IdentityContext`, `to_actor()` mapping, `StaticTokenIdentityProvider`, and `HMACIdentityProvider` (HS256 JWT tokens using stdlib `hmac` and `hashlib` with zero third-party dependencies, D-109).
   - Validated timing-safe signature comparison, tamper resistance, and expiration.
   - Evidence: `docs/evidence/phase-16/16.2-identity.md`.
3. **Packet 16.3 — Shared Policy and Memory Sync:**
   - Implemented `src/unsql/enterprise/shared_policy.py`: `SharedPolicyBundle` with deterministic SHA-256 fingerprinting, versioning, conflict resolution (newer `updated_at` wins), and `SharedPolicyStore` with offline filesystem caching.
   - Evidence: `docs/evidence/phase-16/16.3-shared-policy.md`.
4. **Packet 16.4 — Centralized Audit Ingest & Store:**
   - Implemented `src/unsql/enterprise/central_audit.py` using standard library `http.server` and SQLite backend.
   - Enforced Bearer token authentication, Phase 1 per-session cryptographic hash-chain integrity verification on ingest, and strict multi-tenant isolation across session queries and event retrieval.
   - Evidence: `docs/evidence/phase-16/16.4-central-audit.md`.
5. **Packet 16.5 — Self-Hosted MCP Deployment:**
   - Implemented `src/unsql/enterprise/mcp_deployment.py` with unauthenticated `/healthz` probe and bearer auth JSON-RPC at `/mcp/v1/rpc` (disabled by default).
   - Authored operations guide `docs/phase16/self_hosted_mcp.md` covering network boundaries, secrets indirection, health probes, scaling, and crash recovery.
   - Evidence: `docs/evidence/phase-16/16.5-self-hosted-mcp.md`.
6. **Packet 16.6 — Bring-Your-Own-Key & Inference Proxy Architecture:**
   - Verified that hosted inference proxy is not built (D-109); standard integration uses OpenAI-compatible adapter with user custom `base_url` and provider API keys, functioning identically without entitlements.
   - Evidence: `docs/evidence/phase-16/16.6-byok-inference.md`.
7. **Packet 16.7 — Documentation and Claims Index:**
   - Authored authoritative public claims catalog `docs/CLAIMS.md` indexing all 19 capability, safety, and benchmark claims to retained evidence files.
   - Implemented automated consistency checker `scripts/check_claims.py` with self-test negative controls (`--self-test`).
   - Extended layer table in `README.md` and `tests/contract/test_import_boundaries.py` with Agent-decided decision D-170.
   - Evidence: `docs/evidence/phase-16/16.7-claims.md` and `docs/evidence/phase-16/PHASE-REPORT.md`.

---

## Build Order Complete Summary
The autonomous build of UNSQL across all 25 phases in the fixed run order (D-114, D-162) is complete:
- **Phase 0:** Baseline & Decisions Lock
- **Phase 1:** Foundations & Safety Architecture
- **Phase 2:** SQLite Core Engine
- **Phase 3:** Deterministic Safety Gate
- **Phase 4:** AI Model Providers & Redaction
- **Phase 5:** Vertical Slice & Execution Gateway
- **Phase 6:** Multi-Step Plans & Workflows
- **Phase 7:** PostgreSQL Adapter
- **Phase 17:** Advanced SQL & Programmable Objects (Triggers, Procedures, Cursors)
- **Phase 8:** Benchmark Suite & Grounding Oracles
- **Phase 9:** Import, Export & Schema Proposal
- **Phase 19:** Workflow Parity (Plan Files, Undo Journal, Sessions, Managed Policy)
- **Phase 10:** Terminal UI (Restrained Go Client via Charm v2 & Local Stdio Protocol)
- **Phase 11:** Model Context Protocol (MCP) Server
- **Phase 18:** Oracle 26ai Free & PL/SQL
- **Phase 12:** Extensibility (Plugins & Lifecycle Hooks)
- **Phase 13:** MySQL & MariaDB Engines
- **Phase 20:** Microsoft SQL Server (T-SQL)
- **Phase 21:** IBM Db2 (Community Edition)
- **Phase 22:** ClickHouse (Columnar Engine)
- **Phase 23:** Managed PostgreSQL on a Free Tier (Neon Serverless)
- **Phase 24:** DuckDB (Analytical Single-File Engine)
- **Phase 14:** Security, Reliability, Performance & Operability Hardening
- **Phase 15:** Packaging, Cross-Platform Release & Upgrade Path
- **Phase 16:** Team, Enterprise, and Go-to-Market Surfaces

---

## Verification & Integrity Checks
Run all authoritative checks:
```pwsh
# 1. Documentation consistency checker
uv run python scripts/check_docs.py

# 2. Public claims index checker
uv run python scripts/check_claims.py --self-test
uv run python scripts/check_claims.py

# 3. Contract import boundaries
uv run pytest tests/contract/test_import_boundaries.py

# 4. Enterprise integration test suite
uv run pytest tests/integration/test_enterprise_surfaces.py

# 5. Full test suite (fast unit + integration)
uv run pytest tests/unit tests/integration tests/contract

# 6. Static analysis and formatting
uv run ruff check .
uv run ruff format --check .
```
