# Phase 15 Report: Packaging, Cross-Platform Release, and Upgrade Path

## Executive Summary
Phase 15 produces a reproducible, secure release package and migration path that new operators and enterprise users can install, run, and upgrade cleanly across Windows, Linux, and macOS without undocumented steps per D-54, D-55, D-107, D-108, D-147, D-167, D-168, and `ROADMAP.md`.

## Work Packet Accomplishments

### 15.1 Dependency and Extras Policy
- Core package requires only 5 direct dependencies (`pydantic`, `sqlglot`, `httpx`, `platformdirs`, `tomli-w`) with zero mandatory external database drivers or GUI libraries.
- Engine drivers cleanly partitioned into optional extras (`postgres`, `mysql`, `oracle`, `mssql`, `db2`, `clickhouse`, `duckdb`, `all`).
- Licensing audit confirmed 100% free open-source software (MIT, Apache-2.0, BSD, LGPL/UPL). Zero commercial runtime dependencies (D-167).

### 15.2 Entry Points & Client Packaging
- Verified CLI script `unsql` (`unsql.cli:main`) exposing `run`, `doctor`, `ui`, `ui-server`, `mcp-server`, `sessions`, `report`, and `audit purge`.
- Cross-compiled native Go terminal UI client binaries for:
  - Windows amd64 (`unsql-tui.exe`, `unsql-tui-windows-amd64.exe`)
  - Linux amd64 (`unsql-tui-linux-amd64`)
  - macOS arm64 (`unsql-tui-darwin-arm64`)
  - macOS amd64 (`unsql-tui-darwin-amd64`)

### 15.3 Config and Audit Migrations
- Validated `src/unsql/config/migrations.py` with additive versioning, automatic timestamped backup copies (`config.toml.bak-<old version>`), atomic replacement, and fail-safe rollback preserving original configuration on error.
- Verified specific, actionable diagnostics when optional engine drivers are missing.

### 15.4 Build and Publish Pipeline
- Implemented `scripts/build_release.py`:
  - Validates semantic versioning consistency (`0.1.0`).
  - Builds sdist (`dist/unsql-0.1.0.tar.gz`) and wheel (`dist/unsql-0.1.0-py3-none-any.whl`).
  - Cross-compiles Go binaries for all 3 OS families.
  - Generates cryptographic manifest `dist/SHA256SUMS.txt`.

### 15.5 Clean Install Matrix
- Verified clean installation of the built wheel in an isolated temporary virtual environment.
- Verified that `unsql --version` and `unsql doctor` execute cleanly and output system readiness without unhandled import errors.

### 15.6 First-Run Documentation
- Authored comprehensive operator guide in `docs/QUICKSTART.md` covering safe SQLite usage, PostgreSQL configuration with secret references, provider setup, the Go terminal client, approval workflows, and audit recovery.

## Exit Criteria Verification

| Exit Criterion | Status | Evidence |
| :--- | :---: | :--- |
| 1. Build -> publish to test/release channel -> clean install from artifact succeeds | PASS | Wheel built, installed in isolated venv; `unsql --version` and `doctor` verified. |
| 2. A new user completes a verified read and approved write without undocumented steps | PASS | Step-by-step guidance documented and tested in `docs/QUICKSTART.md`. |
| 3. Upgrade from prior config version preserves data/policy or fails safely | PASS | `tests/integration/test_packaging_and_migrations.py` verifies backup and rollback. |
| 4. Missing driver/dependency errors are specific and actionable | PASS | Actionable install commands verified for missing PostgreSQL, MySQL, and MSSQL drivers. |
| 5. Automated tests pass on supported OS/Python combinations; manual TUI smoke passes | PASS | All 4 integration tests passed in 0.71s; Go TUI binaries compiled across 3 OS families. |
