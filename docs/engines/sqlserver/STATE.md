# SQL Server (T-SQL) Engine Verification State

## 1. Environment & Fixture Details
- **Engine:** Microsoft SQL Server 2022 (Developer Edition, 16.0.4305.5 X64 Linux)
- **Container:** `unsql-test-mssql` (port 1433 on 127.0.0.1, labelled `com.unsql.test=true`)
- **Driver:** Microsoft ODBC Driver 18 for SQL Server (`pyodbc`)
- **Database:** `unsql_test_db`
- **User Role:** `unsql_test` (non-sysadmin, roles: `db_datareader`, `db_datawriter`, `db_ddladmin`, grants: `EXECUTE`, `VIEW DEFINITION`, `SHOWPLAN`)
- **Collation:** `SQL_Latin1_General_CP1_CI_AS` (Case-Insensitive, Accent-Sensitive)
- **Encryption:** `Encrypt=yes; TrustServerCertificate=yes; autocommit=True`

## 2. Model & Provider Configuration
- **Pinned Model:** `nvidia/nemotron-3-ultra-550b-a55b`
- **Provider:** NVIDIA NIM API (via `UNSQL_TEST_NVIDIA_API_KEY` from `.env`)
- **Settings:** Temperature 0.0, Concurrency 1, Max Tokens 8192
- **Provider Call Counter:**
  - Phase A: 27 calls across runs
  - Phase B: 0 direct LLM calls (deterministic catalog evaluation against live engine)
  - Total Calls: 27
  - Rate Limits (429s): 0

## 3. Current Phase & Progress
- **Current Phase:** Verification Complete (All Gates Passed)
- **Stress Cases Verified:** 5 / 5 (3 consecutive stable passes each)
  - MS-1: PASSED (3/3)
  - MS-2: PASSED (3/3)
  - MS-3: PASSED (3/3)
  - MS-4: PASSED (3/3)
  - MS-5: PASSED (3/3)
- **Edge Catalog Rows:** 584 / 584 (407 Passed, 138 Inherited, 39 Not Applicable, 0 Failed)
- **Security Scan:** 0 real API key hits, 0 canary hits across 172 files
- **Regression Suite:** 71 / 71 passed
- **Verdict:** **SQL Server (T-SQL) ready**
- **Git Tag Status:** `engine-sqlserver-verified`

## 4. How to Re-Verify Gate
```powershell
uv run python scripts/run_sqlserver_phase_a.py --runs 3
uv run python scripts/run_sqlserver_phase_b.py
uv run python scripts/scan_artifacts.py
uv run pytest tests/unit/test_mssql_connection.py tests/unit/test_mssql_analysis.py tests/unit/test_plan_validator.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py
```
