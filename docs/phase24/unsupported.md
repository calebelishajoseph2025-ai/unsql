# DuckDB Unsupported Capabilities & Guardrails (Phase 24)

This document records UNSQL's intentional capability boundaries, rejected statements, and security guardrails for DuckDB (D-165, D-167).

## 1. Transactions & Savepoints
- **Savepoints Unsupported**: DuckDB does not support nested transactions or savepoints (`SAVEPOINT`, `RELEASE SAVEPOINT`, `ROLLBACK TO SAVEPOINT`). DuckDB's internal parser rejects `SAVEPOINT` tokens as syntax errors. In UNSQL, `DUCKDB_CAPABILITIES.savepoints` is `False`, and `DuckDBEngineAdapter.create_savepoint()` raises `PolicyError(ErrorCode.POLICY_DENIED)`.
- **Transactional DDL Supported**: Full ACID rollback is supported for DDL (`CREATE TABLE`, `DROP TABLE`, `ALTER TABLE`) within an active explicit transaction (`BEGIN TRANSACTION` ... `ROLLBACK`).

## 2. Foreign Key Cascade Constraints
- **CASCADE / SET NULL Rejected**: DuckDB does not permit `ON DELETE CASCADE`, `ON DELETE SET NULL`, or `ON DELETE SET DEFAULT` on foreign key constraints (`FOREIGN KEY constraints cannot use CASCADE, SET NULL or SET DEFAULT`). Foreign keys must use default `RESTRICT`/`NO ACTION` behavior.

## 3. Concurrency & File Locking
- **Single Writer File Lock**: DuckDB uses an exclusive file lock (`single_writer=True`). Only one process may open a DuckDB database file in read-write mode at a time. Secondary processes attempting read-write access receive `IO Error: Could not set lock on file ... Conflicting lock`.
- **Multiple Readers**: Multiple processes may read from a file if all open it in `read_only=True` mode.

## 4. Users, Roles & Database-Native Permissions
- **No Native Users or Roles**: DuckDB is an embedded single-user database engine (`supports_users=False`, `supports_roles=False`, `supports_row_security=False`).
- **Read-Only Enforcement**: Privilege containment and read-only sessions are enforced database-natively by DuckDB's connection configuration `read_only=True` at connection instantiation. In read-only mode, DuckDB denies any write operation (`INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `ALTER`) at the storage engine level.

## 5. Security & Denied Administrative Functions
- **External File & Network Isolation**: All UNSQL DuckDB connections unconditionally initialize with:
  - `SET enable_external_access=false;`
  - `SET lock_configuration=true;`
- **Denied Table Functions & Admin Commands**:
  - Table functions reading files: `read_csv`, `read_csv_auto`, `read_parquet`, `read_json`, `read_json_auto`, `glob`, `scan_csv`, `scan_parquet`.
  - Administrative commands: `ATTACH`, `DETACH`, `INSTALL`, `LOAD`, `COPY`, `EXPORT DATABASE`, `IMPORT DATABASE`, `PRAGMA`.
  - File path querying: Bare file paths in `FROM` or `JOIN` (e.g., `SELECT * FROM 'secret.csv'`).
