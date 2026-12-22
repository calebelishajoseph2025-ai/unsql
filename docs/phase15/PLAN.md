# Phase 15 Plan: Packaging, Cross-Platform Release, and Upgrade Path

## Overview
Phase 15 produces a reproducible, secure release package and migration path that new operators and enterprise users can install, run, and upgrade cleanly across Windows, Linux, and macOS without undocumented steps per D-54, D-55, D-107, D-108, D-147, D-167, D-168, and `ROADMAP.md`.

## Work Packets

### 15.1 Dependency and Extras Policy
- Core vs Optional extras policy in `pyproject.toml`:
  - Required core: minimal deterministic foundation (SQLite, Pydantic, Click/Typer/Argparse, Platformdirs, etc.).
  - Optional engine extras: `postgres` (`psycopg[binary]`), `mysql` (`pymysql`), `oracle` (`oracledb`), `mssql` (`pyodbc`), `db2` (`ibm_db`), `clickhouse` (`clickhouse-connect`), `duckdb` (`duckdb`).
  - Feature extras: `mcp` (`mcp>=1.0.0`), `xlsx` (`openpyxl`), `keyring` (`keyring`), `all` (unions all extras).
- Licensing compliance audit (D-167): all dependencies must be under permissive, free open-source licenses (MIT, Apache 2.0, BSD, PSF, MPL). Zero proprietary/commercial runtimes.
- Reproducible lockfile and supply-chain verification: `uv.lock` validation, wheel builds with deterministic metadata.

### 15.2 Entry Points & Client Packaging
- Console entrypoints verification:
  - `unsql` CLI (in `pyproject.toml` `project.scripts`): `unsql run`, `unsql doctor`, `unsql ui-server`, `unsql mcp-server`, `unsql sessions`, `unsql report`, `unsql audit purge`.
  - Go TUI binary (`unsql-tui`): native cross-compiled executable built from `clients/tui` for Windows (`unsql-tui.exe`), Linux (`unsql-tui-linux`), and macOS (`unsql-tui-darwin`).
  - Python wheel build and packaging validation (`uv build`).

### 15.3 Config and Audit Migrations
- Migration engine (`src/unsql/config/migration.py`):
  - Additive schema versioning: v1.0 -> v1.1.
  - Automated backups: creates timestamped `.bak` files prior to any migration.
  - Rollback on failure: if migration fails mid-flight, restores original configuration cleanly.
  - Missing driver errors are specific and actionable with install guidance (`pip install 'unsql[postgres]'`).

### 15.4 Build, Provenance and Checksums
- Scripted release artifact build (`scripts/build_release.py`):
  - Builds Python sdist and wheel (`.whl`).
  - Compiles Go terminal client for target architectures (Windows amd64, Linux amd64, Darwin arm64/amd64).
  - Computes SHA-256 checksums (`SHA256SUMS.txt`).
  - Validates semantic versioning consistency (`0.1.0`).

### 15.5 Clean Install Verification
- Wheel installation into an isolated virtual environment (`uv venv` / `uv pip install`).
- Verification that `unsql --version`, `unsql --help`, and `unsql doctor` execute cleanly from the installed wheel without development dependencies.
- Validation of actionable diagnostics when optional database extras are missing.

### 15.6 First-Run Documentation & Quickstart
- First-run tutorial in `docs/QUICKSTART.md`:
  - Quickstart with SQLite (zero configuration, safe read-only by default).
  - PostgreSQL connection configuration via secret indirection.
  - Interactive Go terminal UI client startup (`unsql-tui`).
  - Operator approval workflow for mutations.
  - Audit log inspection and crash recovery overview.

## Exit Criteria
- [ ] Build -> publish to a test/release channel -> clean install from artifact succeeds.
- [ ] A new user completes a verified read and approved write without undocumented steps.
- [ ] Upgrade from every supported prior config version preserves data and policy or fails safely with recovery instructions.
- [ ] Missing driver/dependency errors are specific and actionable.
- [ ] Automated tests pass on all supported OS/Python combinations; manual TUI smoke passes on each OS family.
