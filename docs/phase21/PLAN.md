# Phase 21 Plan — IBM Db2 Engine Support

**Objective:** Add first-class support for IBM Db2 (LUW, Community Edition) with a deny-by-default static analyzer, catalog introspection via `SYSCAT`, transactional DDL truth, savepoints, and benchmark conformance per D-104, D-113, D-131, D-163, D-165, and D-167.

---

## 1. Safety & Architecture Invariants

1. **Free Edition & License Compliance (D-165, D-167):**
   - Free Community Edition container image only (`icr.io/db2_community/db2` or `ibmcom/db2:11.5.9.0`).
   - Container requires `DB2_LICENSE=accept` (already set by owner in `tests/docker/.env`).
   - Single Profile Rule: Db2 runs alone (`scripts/dbs.py up db2`), binding to `127.0.0.1:50000`.

2. **Deny-by-Default Analysis (D-165):**
   - Because `sqlglot` lacks a native Db2 dialect, Db2 queries are analyzed with a strict whitelist analyzer (`src/unsql/sql/db2_analyzer.py`) that admits ONLY positively recognized statement forms (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, `CREATE INDEX`, `DROP INDEX`, `SAVEPOINT`, `ROLLBACK TO SAVEPOINT`, `RELEASE SAVEPOINT`).
   - All unrecognized syntax, administrative commands (`ADMIN_CMD`, `LOAD`, `IMPORT`, `EXPORT`), unknown procedure calls (`CALL`), and host routines are rejected closed (`ErrorCode.ANALYSIS_UNPARSEABLE` or `ErrorCode.POLICY_DENIED`).

3. **Driver & Secrets Security (D-33, D-165):**
   - Driver: `ibm_db` (or DB-API wrapper).
   - URI scheme: `db2://` or `ibm_db://`.
   - All credentials masked in logs and `__repr__`.
   - Refusal of privileged `db2inst1` role unless explicitly enabled via `UNSQL_TEST_ALLOW_DB2INST1=1`.

4. **Transactional DDL Truth:**
   - Verify Db2 LUW behavior: transactional DDL rollback (`CREATE TABLE` rollback inside transaction).
   - Savepoint lifecycle via `SAVEPOINT <name> ON ROLLBACK RETAIN CURSORS` / `ROLLBACK TO SAVEPOINT <name>`.

5. **Procedural Object Containment (D-165):**
   - SQL PL procedures, triggers, and cursors are refused with clear explanatory errors.

---

## 2. Work Packets & Dependency Order

### Packet 21.1: Verification Spike
- Add `db2` service to `tests/docker/compose.yaml` (profile `db2`, image `icr.io/db2_community/db2:11.5.9.0` or `ibmcom/db2:11.5.9.0`, port `50000`, healthcheck).
- Verify driver `ibm_db` installation on Windows host.
- Stop active `mssql` container and start `db2` profile via `scripts/dbs.py up db2`.
- Verify connectivity, transactional DDL, savepoints, statement timeout, and cancellation.
- Output: `docs/evidence/phase-21/21.1-db2-spike.md`.

### Packet 21.2: Connection & Secrets Handling
- Add `db2` optional extra and include in `all` extra in `pyproject.toml`.
- Implement `Db2ConnectionConfig` and `parse_db2_dsn()` in `src/unsql/engines/db2.py`.
- Support `db2://` and secret references (`env:`, `keyring:`).
- Refuse privileged instance owner `db2inst1` by default (D-165).
- Output: `docs/evidence/phase-21/21.2-db2-connection.md`.

### Packet 21.3: Adapter Contract Suite
- Implement `Db2EngineAdapter` in `src/unsql/engines/db2.py`.
- Support CRUD, parameter binding, transactions, savepoints, timeout, and cancellation.
- Run shared engine adapter contract test suite against Db2.
- Output: `docs/evidence/phase-21/21.3-db2-adapter.md`.

### Packet 21.4: Catalog Introspection & Fingerprinting
- Introspect schema using `SYSCAT.TABLES`, `SYSCAT.COLUMNS`, `SYSCAT.TABCONST`, `SYSCAT.KEYCOLUSE`, `SYSCAT.INDEXES`, and `SYSCAT.VIEWS`.
- Compute deterministic composite SHA-256 schema fingerprint (D-75).
- Output: `docs/evidence/phase-21/21.4-db2-introspection.md`.

### Packet 21.5: Db2 Deny-by-Default Analysis
- Build Db2 static analyzer (`src/unsql/sql/db2_analyzer.py`).
- Create `src/unsql/sql/functions_db2.toml` (100+ allowed scalar, aggregate, math, date functions).
- Create `src/unsql/sql/denied_db2.toml` (blocking `ADMIN_CMD`, `LOAD`, `IMPORT`, `CALL`, external UDFs).
- Output: `docs/evidence/phase-21/21.5-db2-analysis.md`.

### Packet 21.6: Capability Matrix Truth
- Record ground truth in `DB2_CAPABILITIES` in `src/unsql/engines/capabilities.py`.
- Test `ddl_transactions`, `preview_rollback_safe`, `savepoints`, `cancellation`, and timeout.
- Output: `docs/evidence/phase-21/21.6-db2-capabilities.md`.

### Packet 21.7: Privileges & Session Tagging
- Client information and application name tagging via `ibm_db.set_option` or `WLM_SET_CLIENT_INFO`.
- Provision dedicated test users `unsql_ro` and `unsql_rw`.
- Verify database-native denial of mutations on `unsql_ro`.
- Output: `docs/evidence/phase-21/21.7-db2-privileges.md`.

### Packet 21.8: Import and Export Conformance
- Phase 9 CSV export formula neutralization (`=`, `+`, `-`, `@`).
- JSON export serialization and logical type proposals for Db2 storage types.
- Atomic mid-batch DML rollback on constraint conflict.
- Output: `docs/evidence/phase-21/21.8-db2-io.md`.

### Packet 21.9: Benchmark Conformance & Unsupported Report
- Seed canonical 8-table benchmark schema on Db2.
- Add 10 Db2 benchmark cases (`BM-063` through `BM-072`).
- Verify standing regression across SQLite, PostgreSQL, Oracle, MySQL, and SQL Server oracles.
- Document architectural limitations in `docs/phase21/unsupported.md`.
- Output: `docs/evidence/phase-21/21.9-db2-benchmark.md` and `docs/evidence/phase-21/PHASE-REPORT.md`.
