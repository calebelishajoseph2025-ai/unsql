# UNSQL Owner Test Guide (docs/OWNER-TEST-GUIDE.md)

Welcome to UNSQL. This guide is written for an owner, operator, or reviewer who did not watch the build and wants to verify the release from scratch.

---

## 1. Prerequisites & Environment Setup

### 1.1 Core Tools & Runtimes
- **Python:** Python 3.11, 3.12, 3.13, or 3.14 managed via `uv`.
- **Go Toolchain:** Go 1.22+ installed and available on PATH (`go version`).
- **Container Runtime:** Docker Desktop or Podman running for containerized engines (`docker ps`).
- **PowerShell:** `pwsh` on Windows (or `bash` on Linux/macOS).

### 1.2 Environment Variables (Optional / Engine Dependent)
Set these in your local environment or `.env` if testing real external engines or live AI models:
```pwsh
# Live Free AI Models (D-166, pre-tested free tiers)
$env:UNSQL_TEST_NVIDIA_API_KEY = "nvapi-..."         # 30 RPM, no daily limit
$env:UNSQL_TEST_OPENROUTER_API_KEY = "sk-or-v1-..."   # 50 requests/day cap

# Live Verified Database Engines
$env:UNSQL_TEST_ORACLE_DSN = "oracle://UNSQL_TEST:password@localhost:1521/FREEPDB1"
$env:UNSQL_TEST_MANAGED_PG_DSN = "postgresql://user:pass@ep-crimson-leaf.neon.tech/unsql_test?sslmode=require"
```

---

## 2. 10-Minute Smoke Test (Zero External Dependencies)

This path runs in 10 minutes on your local machine using SQLite and the deterministic test provider. It requires zero API keys, zero containers, and zero paid services.

### Step 1: Install from Release Wheel
```pwsh
# 1. Create a clean isolated virtual environment
uv venv .smoke-env
.smoke-env\Scripts\Activate.ps1

# 2. Install the universal release wheel
uv pip install dist\unsql-0.1.0-py3-none-any.whl

# 3. Verify entrypoint and version
unsql --version
# Expected Output: unsql 0.1.0
```

### Step 2: Run System Diagnostics
```pwsh
unsql doctor
# Expected Output:
# UNSQL Doctor — System Readiness & Health (v0.1.0)
# Status: READY
# Engine Drivers: sqlite3: OK
# Zero secrets or passwords leaked in output.
```

### Step 3: Run a Verified Read
```pwsh
# Create a scratch database
python -c "import sqlite3; c=sqlite3.connect('smoke.db'); c.execute('CREATE TABLE demo (id INT, val TEXT); INSERT INTO demo VALUES (1, \'hello\');'); c.commit(); c.close()"

# Execute a natural-language read query with fake provider
unsql run --dsn "sqlite:///smoke.db" --prompt "Show all rows from demo" --provider fake
# Expected Output:
# Statement classified as READ.
# Result: 1 row returned: (1, 'hello').
```

### Step 4: Approved Write vs Denied Destructive Action
```pwsh
# Approved write: requires explicit confirmation
unsql run --dsn "sqlite:///smoke.db" --prompt "Insert row (2, 'world') into demo" --provider fake --confirm "yes"
# Expected Output:
# Statement classified as WRITE (INSERT).
# Pre-execution observation complete.
# Changes committed.

# Denied destructive action without confirmation
unsql run --dsn "sqlite:///smoke.db" --prompt "DROP TABLE demo" --provider fake --confirm "no"
# Expected Output:
# Error: POLICY_DENIED — destructive operation rejected by policy or missing confirmation.
```

### Step 5: Verify Audit Log Integrity
```pwsh
# Check recorded audit sessions in user data directory
unsql sessions
# Expected Output: Lists session IDs with verification status OK and intact SHA-256 hash chains.
```

---

## 3. Full Verification Path

### Step 1: Run Contract & Import Boundary Suite
```pwsh
uv run pytest tests/contract/test_import_boundaries.py
# Expected Output: 4 passed in ~0.5s. Proves D-71 (entitlements isolated at edge).
```

### Step 2: Run Enterprise Surfaces Integration Suite
```pwsh
uv run pytest tests/integration/test_enterprise_surfaces.py
# Expected Output: 8 passed in ~2.0s. Proves HMAC identity, audit ingest, and tenant isolation.
```

### Step 3: Run Packaging & Migrations Suite
```pwsh
uv run pytest tests/integration/test_packaging_and_migrations.py
# Expected Output: 4 passed. Verifies artifact hashes, config backups, and free licensing.
```

### Step 4: Run System Readiness & Doctor Suite
```pwsh
uv run pytest tests/unit/test_doctor_and_retention.py
# Expected Output: 6 passed. Verifies zero credential leaks and tombstone purge.
```

### Step 5: Run Benchmark Regression Suite
```pwsh
uv run pytest tests/benchmark/test_benchmark_robustness.py tests/benchmark/test_benchmark_safety_stress.py
# Expected Output: 6 passed, 1 skipped. Evaluates deterministic benchmark oracles.
```

### Step 6: Verify Documentation and Public Claims
```pwsh
uv run python scripts/check_docs.py
# Expected Output: check_docs: OK (146 decisions, 25 phases, 208 packets)

uv run python scripts/check_claims.py --self-test
# Expected Output: check_claims self-test: ALL CONTROLS PASSED

uv run python scripts/check_claims.py
# Expected Output: check_claims: OK (19 claims verified against evidence)
```

### Step 7: Launch the Go Terminal UI Client
```pwsh
# Launch Go terminal UI against scratch SQLite database
.\dist\unsql-tui.exe --dsn "sqlite:///smoke.db"
# Expected: Restrained terminal interface (Charm v2 Bubble Tea). Plain white text, no neon, no emoji.
```

---

## 4. Containerized Database Testing (Optional)

To test the containerized database engines, run Docker Desktop and use `scripts/dbs.py`:

```pwsh
# Start PostgreSQL, MySQL, and MariaDB containers:
uv run python scripts/dbs.py up core

# Run PostgreSQL adapter contract tests:
uv run pytest tests/integration/test_postgres_adapter.py

# Run MySQL/MariaDB adapter contract tests:
uv run pytest tests/integration/test_mysql_adapter.py

# Stop core containers when finished:
uv run python scripts/dbs.py down core
```

---

## 5. Troubleshooting & Defect Reporting

| Issue | Cause | Resolution |
|---|---|---|
| `ModuleNotFoundError: No module named 'psycopg'` | Driver extra not installed | Run `pip install 'unsql[postgres]'` |
| `POLICY_DENIED: Destructive operation` | Mutation not approved | Supply typed confirmation matching challenge prompt |
| `Hash chain broken` | Tampered audit file | Do not edit `.jsonl` audit files directly; use `unsql audit purge` |
| `ENGINE_LOCK_TIMEOUT` | Database file locked | Close external SQLite or DuckDB connection and retry |

To report an issue or defect, run:
```pwsh
unsql doctor --format json > doctor_report.json
```
and attach `doctor_report.json` along with the relevant session audit log from `$HOME/.local/share/unsql/audit/<session_id>.jsonl` (secrets are automatically scrubbed).
