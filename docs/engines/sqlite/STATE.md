# SQLite Engine Verification State

## 1. Environment & Fixture Details
- **Engine:** SQLite (embedded, file-based & in-memory)
- **Library Version:** SQLite 3.53.1 (MSVC-1944 build, Python standard library `sqlite3`)
- **Compile Options:** `ENABLE_FTS5`, `ENABLE_MATH_FUNCTIONS`, `ENABLE_RTREE`, `ENABLE_GEOPOLY`, `DEFAULT_RECURSIVE_TRIGGERS`
- **Fixture Files:**
  - Seed Template: `.unsql-local/sqlite/unsql_seed.db` (deterministic seed)
  - Working Fixture: `.unsql-local/sqlite/unsql_working.db` (reset per run)
- **Connection PRAGMAs:**
  - `PRAGMA foreign_keys = ON;`
  - `PRAGMA busy_timeout = 5000;`
  - `PRAGMA recursive_triggers = ON;`
  - Manual transaction management (`isolation_level=None`)

## 2. Model & Provider Configuration
- **Pinned Model:** `nvidia/nemotron-3-ultra-550b-a55b`
- **Provider:** NVIDIA NIM API (via `UNSQL_TEST_NVIDIA_API_KEY` from `.env`)
- **Settings:** Temperature 0.0, Concurrency 1, Max Tokens 8192
- **Provider Call Counter:**
  - Phase A: 3
  - Phase B: 0
  - Total Calls: 3
  - Rate Limits (429s): 0

## 3. Current Phase & Progress
- **Current Phase:** Phase A & Phase B Completed (All gates passed)
- **Current Case:** All 5 stress cases verified (SL-1 through SL-5, 3/3 consecutive passes each)
- **Stress Cases Verified:** 5 / 5 (100%)
- **Edge Catalog Verified:** 584 / 584 rows (409 Passed, 138 Inherited, 37 N/A, 0 Failed)
- **Security Scan:** 0 real API key hits, 0 canary hits
- **Core Regression Suite:** 65/65 passed
- **Readiness Verdict:** SQLite ready
- **Git Tag Status:** `engine-sqlite-verified` (commit `f993ce7`)

## 4. Gate Verification Command
- Run: `uv run python scripts/run_sqlite_phase_a.py --runs 3 && uv run python scripts/run_sqlite_phase_b.py && uv run python scripts/scan_artifacts.py`
