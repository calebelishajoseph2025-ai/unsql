# Phase 13 Implementation Plan: MariaDB and MySQL

**Goal:** Implement full, first-class support for the MariaDB and MySQL engine family using `PyMySQL` (MIT) and sqlglot `mysql` dialect against disposable Docker containers (`mariadb:11.4.5` and `mysql:8.4.4`) per D-104, D-113, D-131, D-163, and D-165.

---

## 1. Technical Baseline & Constraints

1. **Driver:** `PyMySQL` (MIT), purely Python-based, already installed. No external C client libraries required.
2. **Dialect:** sqlglot `mysql` dialect for SQL AST parsing and normalization.
3. **Implicit DDL Commit (D-104):** Both MariaDB and MySQL commit active transactions implicitly whenever any DDL statement (`CREATE`, `ALTER`, `DROP`, `TRUNCATE`) is executed.
   - Capability matrix MUST record `transactional_ddl = False`.
   - `preview_rollback_safe = False` for plans containing DDL.
   - Multi-step plans containing DDL cannot rely on atomic rollback across steps.
4. **Ports & Targets:**
   - MariaDB: `127.0.0.1:3307`, user `unsql_admin`, db `unsql_test_db`.
   - MySQL 8.4: `127.0.0.1:3306`, user `unsql_admin`, db `unsql_test_db`.
5. **Privileged Roles (D-165):**
   - Refuse root connections unless explicit test environment flag is set.
6. **Error Taxonomy:** Map PyMySQL exceptions (`OperationalError`, `ProgrammingError`, `IntegrityError`, etc.) to UNSQL `EngineError` subtypes with exact codes (`ENGINE_CONNECT_FAILED`, `ENGINE_CONSTRAINT_VIOLATION`, `ENGINE_LOCK_TIMEOUT`, etc.).

---

## 2. Work Packets

### Packet 13.1 — Connection & Secret Contract
- DSN parsing: `mysql://user:pass@host:port/database` and `mariadb://user:pass@host:port/database`.
- Safe secret resolution and password redaction in DSN representations.
- Default ports (3306 for MySQL, 3307 for MariaDB test instance).
- Refusal of root role in production / non-test contexts.
- Tests: `tests/unit/test_mysql_connection.py`.

### Packet 13.2 — PyMySQL Engine Adapter
- `MySQLEngineAdapter` implementing `EngineAdapter` protocol.
- Connection lifecycle: `connect()`, `disconnect()`, `is_connected()`, ping/healthcheck.
- Statement execution: `execute_query()` returning dict rows, `execute_unit()` for DML/DDL.
- Parameter binding using standard `%s` format.
- Strict error mapping to `unsql.domain.errors.EngineError`.
- Tests: `tests/integration/test_mysql_adapter.py`.

### Packet 13.3 — Comprehensive Catalog Introspection & Fingerprinting
- Introspection queries against `information_schema`:
  - `tables`, `columns`, `table_constraints`, `key_column_usage`, `referential_constraints`, `statistics` (indexes), and `views`.
- Normalized schema snapshot representation.
- Deterministic SHA-256 schema fingerprinting.
- Tests: `tests/integration/test_mysql_introspection.py`.

### Packet 13.4 — Dialect Parsing & Function Allow-Lists
- sqlglot `mysql` dialect analyzer integration.
- Function allowlist: `functions_mysql.toml`.
- Denied dangerous constructs: `denied_mysql.toml` (`INTO OUTFILE`, `INTO DUMPFILE`, `LOAD DATA LOCAL INFILE`, `SYSTEM`, etc.).
- Risk assessment: safe, mutation, structural, irreversible.
- Tests: `tests/unit/test_mysql_analysis.py`.

### Packet 13.5 — Capability Matrix Truth & Implicit DDL Commit (D-104)
- Verification that DDL executes outside transactional rollback.
- Explicit capability flags:
  - `transactional_ddl = False`
  - `preview_rollback_safe = False`
  - `savepoints = True`
  - `read_only_transactions = True` (`SET TRANSACTION READ ONLY`)
- Tests: `tests/unit/test_mysql_capabilities.py`.

### Packet 13.6 — Transactions, Savepoints & Cancellation
- DML rollback and commit tests.
- Savepoint lifecycle: `SAVEPOINT s1`, `RELEASE SAVEPOINT s1`, `ROLLBACK TO SAVEPOINT s1`.
- Statement timeout handling and connection cancellation.
- Tests: `tests/integration/test_mysql_transactions.py`.

### Packet 13.7 — Database-Native Least-Privilege & Read-Only Tests
- Creation / verification of read-only and read-write test accounts.
- Database-native rejection of write attempts by read-only user.
- Session read-only enforcement (`SET TRANSACTION READ ONLY`).
- Tests: `tests/integration/test_mysql_privileges.py`.

### Packet 13.8 — Import & Export Conformance
- CSV/JSON export with formula injection sanitization.
- Schema proposal mapping for MySQL types.
- CSV import execution with mid-batch error rollback.
- Tests: `tests/integration/test_mysql_io_conformance.py`.

### Packet 13.9 — Single-Step & Multi-Step Runtime Integration
- Full execution loop through `AppService` and `ExecutionGateway`.
- Plan verification and typed confirmation gating for destructive mutations.
- Tests: `tests/integration/test_mysql_runtime.py`.

### Packet 13.10 — Benchmark Conformance & Standing Regression
- Verification that benchmark cases execute correctly against MariaDB and MySQL.
- Full regression verification on SQLite, PostgreSQL, and Oracle suites.
- Tests: `tests/benchmark/test_mysql_benchmark.py`.

### Packet 13.11 — Packaging & External Driver Diagnostics
- Diagnostics for PyMySQL module presence and version validation.
- Clear error guidance when connection fails or service is unreachable.
- Tests: `tests/unit/test_mysql_diagnostics.py`.

### Packet 13.12 — Unsupported Feature Documentation
- Document implicit DDL commit implications, preview limitations, and procedural differences in `docs/phase13/unsupported.md`.
- Final Phase Report: `docs/evidence/phase-13/PHASE-REPORT.md`.

---

## 3. Exit Criteria
- [ ] No core special-case bypasses the adapter/capability contracts.
- [ ] Safety and audit behavior match the interfaces delivered in earlier phases.
- [ ] Full-loop final state is independently verified on real MariaDB and MySQL containers.
- [ ] Benchmark cases pass without engine-name prompt hacks.
- [ ] Implicit DDL commit is honestly reported in capability matrix and documented in unsupported features.
