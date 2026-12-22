# Phase 22 Plan — ClickHouse Engine Support

**Objective:** Add first-class support for ClickHouse (columnar, free open source) with honest capability truth (no multi-statement transactions, asynchronous mutations, non-enforcing primary keys), `clickhouse-connect` driver, sqlglot `clickhouse` parsing, introspection, resource controls, and benchmark conformance per D-104, D-113, D-131, D-163, D-165, and D-167.

---

## 1. Safety & Architecture Invariants

1. **Free Edition & License Compliance (D-165, D-167):**
   - Official ClickHouse LTS container image: `clickhouse/clickhouse-server:24.3-alpine`.
   - Free open-source Apache 2.0 software.
   - Single Profile Rule (D-163): ClickHouse runs alone (`scripts/dbs.py up clickhouse`), binding strictly to `127.0.0.1:8123` (HTTP) / `127.0.0.1:9000` (native).
   - Container resource limits enforced via compose (`mem_limit: 2g`).

2. **Honest Capability Truth (D-104, D-165):**
   - ClickHouse does not support multi-statement transactional rollback. DDL and DML take effect immediately: `ddl_transactions = False`, `preview_rollback_safe = False`.
   - Mutations (`ALTER TABLE ... UPDATE/DELETE`) execute asynchronously in the background. The adapter enforces synchronous completion via `SETTINGS mutations_sync = 1` or explicitly monitors `system.mutations`.
   - In ClickHouse `MergeTree`, `PRIMARY KEY` is a sorting key for sparse indexing, NOT a uniqueness constraint. Foreign keys do not exist. Verification and schema introspection record keys as informational only, never as enforced guarantees.
   - Mutating plans are executed `per_step` only; previews for mutating statements are skipped or labeled unobserved.

3. **Driver & Secrets Security (D-33, D-165):**
   - Driver: `clickhouse-connect` (v0.8.15+), using HTTP interface (port 8123).
   - URI scheme: `clickhouse://` or `clickhousedb://`.
   - All credentials masked in logs and `__repr__`.
   - Strict refusal of the privileged `default` user and non-test databases (fail closed with `PolicyError(ErrorCode.POLICY_DENIED)`).

4. **Resource & Privilege Controls (D-130, D-165):**
   - Dedicated test database (`unsql_test_db`).
   - Per-query resource limits configured on client/session: `max_execution_time`, `max_memory_usage`, `max_rows_to_read`.
   - Query interruption / cancellation via `KILL QUERY WHERE query_id = ...`.
   - Session tagging via `log_comment` JSON string on every request containing `app="unsql"` and `connection_id`.
   - Database-native read-only denial proven with a `readonly=1` user profile.

5. **Static Analysis & Denylist (D-165):**
   - Dialect: sqlglot `clickhouse`.
   - `functions_clickhouse.toml`: allowed mathematical, string, array, date/time, and aggregate functions.
   - `denied_clickhouse.toml`: blocks external/network table functions (`file`, `url`, `s3`, `remote`, `mysql`, `postgresql`, `executable`, `hdfs`, `input`, `INSERT INTO FUNCTION`), administrative commands (`SYSTEM`, `KILL`, `SET`), user/access management (`GRANT`, `REVOKE`, `CREATE/ALTER/DROP USER/ROLE/QUOTA/ROW POLICY`), and table management operations (`ATTACH`, `DETACH`, `EXCHANGE TABLES`).

---

## 2. Work Packets & Dependency Order

### Packet 22.1: Verification Spike & Container Profile
- Stop active `db2` container and add `clickhouse` service to `tests/docker/compose.yaml` (profile `clickhouse`, image `clickhouse/clickhouse-server:24.3-alpine`, port `8123`, healthcheck).
- Configure dedicated test users (`unsql_admin`, `unsql_ro`) and test database (`unsql_test_db`).
- Verify `clickhouse-connect` driver connectivity on Windows host.
- Probe asynchronous mutations, `mutations_sync=1`, sorting key behavior, `log_comment` tagging, query cancellation, and timeout.
- Output: `docs/evidence/phase-22/22.1-clickhouse-spike.md`.

### Packet 22.2: Connection & Secrets Handling
- Add `clickhouse` optional extra (`clickhouse-connect`) and include in `all` extra in `pyproject.toml`.
- Implement `ClickHouseConnectionConfig` and `parse_clickhouse_dsn()` in `src/unsql/engines/clickhouse.py`.
- Support `clickhouse://` and secret references (`env:`, `keyring:`).
- Refuse privileged `default` user and non-test databases (D-165).
- Output: `docs/evidence/phase-22/22.2-clickhouse-connection.md`.

### Packet 22.3: Adapter Contract Suite
- Implement `ClickHouseEngineAdapter` in `src/unsql/engines/clickhouse.py`.
- Support CRUD, parameter binding, `mutations_sync=1`, statement timeout, cancellation via `KILL QUERY`, and error normalization.
- Run shared engine adapter contract test suite against ClickHouse.
- Output: `docs/evidence/phase-22/22.3-clickhouse-adapter.md`.

### Packet 22.4: Catalog Introspection & Fingerprinting
- Introspect schema using `system.tables`, `system.columns`, and `INFORMATION_SCHEMA`.
- Capture table engine (`MergeTree`), sorting keys (`order_by`), primary keys, and data types.
- Keys recorded as informational only (non-enforcing).
- Compute deterministic composite SHA-256 schema fingerprint (D-75).
- Output: `docs/evidence/phase-22/22.4-clickhouse-introspection.md`.

### Packet 22.5: ClickHouse Dialect Analysis
- Wire sqlglot `clickhouse` parser in `src/unsql/sql/parser.py` and `analyzer.py`.
- Create `src/unsql/sql/functions_clickhouse.toml` (100+ allowed scalar, aggregate, array, date/time functions).
- Create `src/unsql/sql/denied_clickhouse.toml` (blocking table functions `file`, `url`, `s3`, `remote`, `SYSTEM`, `KILL`, `GRANT`, `REVOKE`, `ATTACH`, `DETACH`, etc.).
- Output: `docs/evidence/phase-22/22.5-clickhouse-analysis.md`.

### Packet 22.6: Capability Matrix Truth
- Record ground truth in `CLICKHOUSE_CAPABILITIES` in `src/unsql/engines/capabilities.py`.
- Test `ddl_transactions=False`, `preview_rollback_safe=False`, `savepoints=False`, `cancellation=True`, `unobserved_writes=True`.
- Output: `docs/evidence/phase-22/22.6-clickhouse-capabilities.md`.

### Packet 22.7: Resource & Privilege Controls
- Enforce per-query limits: `max_execution_time`, `max_memory_usage`, `max_rows_to_read`.
- Verify `log_comment` JSON audit tag on query log.
- Provision dedicated fixture users `unsql_ro` (`readonly=1`) and `unsql_rw`.
- Verify database-native denial of mutations on `unsql_ro`.
- Output: `docs/evidence/phase-22/22.7-clickhouse-privileges.md`.

### Packet 22.8: Import and Export Conformance
- Phase 9 CSV export formula neutralization (`=`, `+`, `-`, `@`, `\t`, `\r`).
- JSON export serialization and logical type proposals for ClickHouse storage types.
- Batched insert conformance without file/URL table functions.
- Output: `docs/evidence/phase-22/22.8-clickhouse-io.md`.

### Packet 22.9: Benchmark Conformance & Unsupported Report
- Seed canonical 8-table benchmark schema on ClickHouse using `ReplacingMergeTree` / `MergeTree`.
- Add 10 ClickHouse benchmark cases (`BM-073` through `BM-082`).
- Verify standing regression across SQLite, PostgreSQL, Oracle, MySQL, SQL Server, and Db2 oracles.
- Document architectural limitations in `docs/phase22/unsupported.md`.
- Output: `docs/evidence/phase-22/22.9-clickhouse-benchmark.md` and `docs/evidence/phase-22/PHASE-REPORT.md`.
