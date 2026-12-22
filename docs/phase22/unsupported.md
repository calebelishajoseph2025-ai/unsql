# ClickHouse Unsupported Features & Scope Limitations

**Date:** 2026-11-09  
**Scope:** Phase 22 (ClickHouse 24.3 LTS) Scope Boundaries & Architectural Constraints (D-104, D-113, D-131, D-163, D-165, D-167).

---

## 1. Architectural Invariants & Capability Truth (D-104, D-165)

ClickHouse is an open-source, columnar analytical database designed for ultra-fast aggregations and analytics. It differs fundamentally from traditional row-oriented relational OLTP engines in several architectural dimensions:

1. **No Multi-Statement Transactions (`transactions=False`, `ddl_transactions=False`):**
   - ClickHouse does not support multi-statement transactions (`BEGIN TRANSACTION`, `COMMIT`, `ROLLBACK`).
   - Every statement takes effect immediately upon completion.
   - Rollback previews are impossible: mutating statements are classified `preview_rollback_safe = False`.
2. **No Savepoints (`savepoints=False`):**
   - Transaction savepoints do not exist in ClickHouse.
   - Attempting `create_savepoint()`, `rollback_savepoint()`, or `release_savepoint()` fails closed immediately with `PolicyError(ErrorCode.POLICY_DENIED)`.
3. **Non-Enforcing Primary Keys:**
   - In ClickHouse `MergeTree` tables, `PRIMARY KEY` is a sorting key for sparse primary indexing, NOT a uniqueness constraint.
   - Inserting duplicate rows with identical primary key values is valid in ClickHouse and does not produce a constraint violation.
   - Uniqueness guarantees must never be assumed by agents or query planners.
4. **No Foreign Keys or Referential Constraints:**
   - ClickHouse does not support foreign keys (`REFERENCES`, `ON DELETE CASCADE`, `ON UPDATE CASCADE`).
   - Referential relationships are logical only and must be handled via explicit joins.
5. **Asynchronous Mutations (`mutations_sync = 1`):**
   - Data updates and deletions in ClickHouse are mutations (`ALTER TABLE ... UPDATE/DELETE`) that run as background operations across parts.
   - UNSQL enforces `SETTINGS mutations_sync = 1` on executing mutation statements to ensure synchronous completion before returning control to the caller.

---

## 2. Denied External Table Functions & Administrative Commands

The following constructs fail closed immediately during static analysis (`src/unsql/sql/denied_clickhouse.toml` and `src/unsql/sql/analyzer.py`):

1. **External & Network Table Functions:**
   - `file()`, `url()`, `s3()`, `remote()`, `remoteSecure()`, `mysql()`, `postgresql()`, `odbc()`, `jdbc()`, `hdfs()`, `executable()`, `input()`.
   - Table functions can read or write host filesystems or perform arbitrary outbound network requests and are strictly denied.
2. **Administrative & Process Management:**
   - `SYSTEM` commands (`SYSTEM DROP DNS CACHE`, `SYSTEM FLUSH LOGS`, etc. — permitted only in internal fixtures).
   - `KILL QUERY`, `KILL MUTATION` (permitted only internally through the adapter `cancel()` API).
   - `ATTACH TABLE`, `DETACH TABLE`, `EXCHANGE TABLES`, `DROP DATABASE`, `SHUTDOWN`.
3. **User & Access Management:**
   - `GRANT`, `REVOKE`, `CREATE/ALTER/DROP USER`, `CREATE/ALTER/DROP ROLE`, `CREATE/ALTER/DROP QUOTA`, `CREATE/ALTER/DROP ROW POLICY`.
4. **Denial-of-Service Functions:**
   - `sleep()`, `sleepEachRow()`.

---

## 3. Engine Quirks & Dialect Specifics

1. **Outer Join NULL Semantics (`join_use_nulls`):**
   - In standard ClickHouse configuration, unmatched rows in a `LEFT JOIN` or `FULL JOIN` yield the default value for the column's data type (`0` for numeric columns, empty string for strings), NOT `NULL`.
   - The UNSQL adapter passes `join_use_nulls = 1` in query settings so that outer joins return standard ANSI `NULL` for unmatched rows.
2. **Read-Only User Profile Constraints (`readonly = 1`):**
   - ClickHouse users provisioned with `SETTINGS readonly = 1` cannot alter session settings (`log_comment`, `max_execution_time`, etc.). The adapter gracefully omits client settings when connected as a read-only user.
3. **Privileged 'default' User Refusal (D-165):**
   - Direct connection as the default ClickHouse superuser (`default`) is prohibited unless explicitly authorized via test environment variables (`UNSQL_TEST_ALLOW_DEFAULT_USER`).
4. **Non-Test Database Refusal (D-165):**
   - Connections to databases not matching test naming conventions (must start with `test` or contain `unsql`) are rejected fail-closed with `PolicyError(ErrorCode.POLICY_DENIED)`.

---

## 4. Supported Core Capabilities

- **Table Creation & Schema DDL:** `CREATE TABLE` with `MergeTree` family engines (`MergeTree`, `ReplacingMergeTree`, etc.) and `ORDER BY` specifications.
- **Views:** Standard views (`CREATE VIEW ... AS SELECT ...`) and materialized views.
- **Analytical Queries:** Joins, aggregations, window functions (`dense_rank()`, `row_number()`, `rank()`, cumulative `sum() OVER (...)`), date/time manipulations, array and tuple operations.
- **Synchronous Mutations:** `ALTER TABLE ... UPDATE` and `ALTER TABLE ... DELETE` with synchronous completion verification.
- **Catalog Introspection:** Discovery of tables, views, engines, columns, and data types via `system.tables` and `system.columns` with deterministic SHA-256 fingerprinting.
- **Resource Limits & Cancellation:** Per-query execution timeouts (`max_execution_time`), row limit truncation, and query interruption via `KILL QUERY WHERE query_id = ...`.
- **Workload Tagging (D-130):** Workload context tagging via `log_comment` JSON audit trails in `system.query_log`.
- **Import/Export:** Formula-neutralized CSV exports, compliant JSON exports, and batched inserts.
- **Benchmark Suite:** Canonical 8-table benchmark schema seeding and 10 benchmark cases (`BM-073` through `BM-082`).
