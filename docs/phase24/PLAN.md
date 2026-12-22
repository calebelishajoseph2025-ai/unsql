# Phase 24 Plan — DuckDB

## Goal
Add DuckDB as a free, embedded, single-file relational database engine per D-165, D-167, with external file and network access switched off and configuration locked, so that model-written statements cannot read or write anything outside the designated database file.

---

## Work Packets in Dependency Order

### Packet 24.1: Verification Spike
- **Objective:** Probe `duckdb` package in temporary directory, proving:
  - File-based connection creation and persistence.
  - Locking security configuration: `enable_external_access=false` and `lock_configuration=true`.
  - Verification that file readers (`read_csv`, `read_parquet`, `glob`) fail when external access is disabled.
  - Transactional DDL behavior and rollback (`CREATE TABLE` rollback inside transaction).
  - Savepoint functionality (`SAVEPOINT`, `ROLLBACK TO SAVEPOINT`).
  - Query cancellation/interruption via `conn.interrupt()`.
  - Read-only file open mode.
- **Evidence:** `scripts/duckdb_spike.py` -> `docs/evidence/phase-24/24.1-duckdb-spike.md`.

### Packet 24.2: Connection Configuration & Secrets Handling
- **Objective:**
  - Add `duckdb` optional dependency to `pyproject.toml` (and update `all` extra).
  - Implement `DuckDBConnectionConfig` and `parse_duckdb_dsn()` in `src/unsql/engines/duckdb.py`.
  - Support `duckdb:///path/to/file.db` and memory `:memory:` targets.
  - Enforce mandatory application of `enable_external_access=false` and `lock_configuration=true` on every connection prior to any statement execution.
  - Support read-only connection mode (`read_only=True`).
- **Evidence:** `tests/unit/test_duckdb_connection.py` -> `docs/evidence/phase-24/24.2-duckdb-connection.md`.

### Packet 24.3: Engine Adapter Contract Suite
- **Objective:**
  - Implement `DuckDBEngineAdapter` inheriting `EngineAdapter`.
  - Implement full CRUD, parameter binding with `?` and `$1` or `:name` translation.
  - Transaction lifecycle: `begin()`, `commit()`, `rollback()`.
  - Savepoint management: `create_savepoint()`, `rollback_savepoint()`, `release_savepoint()`.
  - Statement execution with execution time, row count, and column names.
  - Driver error mapping to `ErrorCode`.
- **Evidence:** `tests/integration/test_duckdb_adapter.py` -> `docs/evidence/phase-24/24.3-duckdb-adapter.md`.

### Packet 24.4: Catalog Introspection & Fingerprinting
- **Objective:**
  - Introspect database schema using `information_schema` and DuckDB system functions (`duckdb_tables()`, `duckdb_columns()`, `duckdb_constraints()`, `duckdb_views()`, `duckdb_indexes()`).
  - Construct structured `SchemaSnapshot` with table columns, types, primary/foreign keys, and indexes.
  - Compute deterministic SHA-256 schema fingerprints.
- **Evidence:** `tests/integration/test_duckdb_introspection.py` -> `docs/evidence/phase-24/24.4-duckdb-introspection.md`.

### Packet 24.5: DuckDB SQL Analysis & Deny List
- **Objective:**
  - Wire sqlglot `duckdb` dialect in `src/unsql/sql/parser.py` and `analyzer.py`.
  - Create `src/unsql/sql/functions_duckdb.toml` with 100+ standard DuckDB functions.
  - Create `src/unsql/sql/denied_duckdb.toml` blocking `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, `COPY`, `EXPORT DATABASE`, `IMPORT DATABASE`, `PRAGMA`, `SET`, `CALL`, file readers (`read_csv`, `read_parquet`, `read_json`, `glob`), and file paths in `FROM`.
  - Unit tests verifying forbidden statements are rejected at parse/analysis time.
- **Evidence:** `tests/unit/test_duckdb_analysis.py` -> `docs/evidence/phase-24/24.5-duckdb-analysis.md`.

### Packet 24.6: Capability Matrix & Concurrency Truth
- **Objective:**
  - Define `DUCKDB_CAPABILITIES`:
    - `transactional_ddl = True`
    - `savepoints = True`
    - `preview_rollback_safe = True`
    - `cancellation = True`
    - `write_observation = True`
    - `supports_users = False`
    - `supports_roles = False`
    - `single_writer = True`
  - Test single-writer concurrency lock behavior.
- **Evidence:** `tests/unit/test_duckdb_capabilities.py` -> `docs/evidence/phase-24/24.6-duckdb-capabilities.md`.

### Packet 24.7: Database-Native Read-Only Enforcement
- **Objective:**
  - Prove database-native denial of mutating statements by opening file in read-only mode (`read_only=True`).
  - Mutating statements (`INSERT`, `UPDATE`, `DELETE`, `CREATE TABLE`) fail with `Cannot execute write query in read-only mode`.
  - Map error to `ErrorCode.POLICY_DENIED`.
- **Evidence:** `tests/integration/test_duckdb_privileges.py` -> `docs/evidence/phase-24/24.7-duckdb-privileges.md`.

### Packet 24.8: Import and Export Conformance
- **Objective:**
  - Map DuckDB data types in `src/unsql/io/schema_proposal.py`.
  - Verify Phase 9 CSV/JSON import and export conformance with formula injection neutralization and batched inserts.
- **Evidence:** `tests/integration/test_duckdb_io_conformance.py` -> `docs/evidence/phase-24/24.8-duckdb-io.md`.

### Packet 24.9: Benchmark Conformance & Standing Regression
- **Objective:**
  - Implement `tests/benchmark/cases_duckdb.py` defining 10 cases (`BM-093` through `BM-102`).
  - Seed and verify canonical 8-table benchmark schema on fresh DuckDB database file.
  - Verify `verify_seed_invariants` with 0 failures.
  - Run full standing regression on SQLite, Oracle, and safety stress suites.
  - Write `docs/phase24/unsupported.md` and `docs/evidence/phase-24/PHASE-REPORT.md`.
- **Evidence:** `tests/benchmark/test_duckdb_benchmark.py` -> `docs/evidence/phase-24/24.9-duckdb-benchmark.md`.
