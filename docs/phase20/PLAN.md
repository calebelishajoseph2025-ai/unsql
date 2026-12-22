# Phase 20 Execution Plan — Microsoft SQL Server

**Phase Goal:** Add Microsoft SQL Server support with T-SQL analysis that fails closed on unparseable/dangerous constructs, native least-privilege verification, capability truth, and benchmark conformance per D-104, D-131, D-132, D-163, D-165, and D-167.

---

## 1. Governance & Technical Context

- **Driver:** `pyodbc` (v5.5.0) binding to 64-bit `ODBC Driver 18 for SQL Server` installed natively on the system (D-165).
- **Free License & Edition:** Microsoft SQL Server 2022 Developer Edition (`mcr.microsoft.com/mssql/server:2022-latest`, `MSSQL_PID=Developer`, `ACCEPT_EULA=Y` per D-167).
- **Port & Binding:** `127.0.0.1:1433`, strictly isolated to test environment.
- **Connection Scheme:** `mssql://` or `odbc://` DSN formats converted into secure ODBC connection strings (`Driver={ODBC Driver 18 for SQL Server};Server=127.0.0.1,1433;Database=...;UID=...;PWD=...;TrustServerCertificate=yes;Connection Timeout=...`).
- **Transactional DDL Truth:** T-SQL natively supports transactional DDL! Unlike MySQL/MariaDB, SQL Server transactions wrap `CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, etc., and cleanly roll them back (`ddl_transactions=True`, `preview_rollback_safe=True`).
- **Savepoints:** Supported via `SAVE TRANSACTION <name>`, rolled back via `ROLLBACK TRANSACTION <name>`.
- **Procedural Objects Limitation:** T-SQL stored procedures, triggers, and cursors are out of scope for Phase 20 and must be refused with a clear message (D-165).

---

## 2. Work Packet Sequence

```
20.1 (Spike) -> 20.2 (Connection & Secrets) -> 20.3 (Adapter Contract) -> 20.4 (Introspection)
             -> 20.5 (T-SQL Analysis & Allow/Deny Lists) -> 20.6 (Capability Truth)
             -> 20.7 (Least Privilege & Tagging) -> 20.8 (Import/Export Conformance)
             -> 20.9 (Benchmark & Unsupported Gaps)
```

### Packet 20.1: Verification Spike
- Verify `ODBC Driver 18 for SQL Server` and `pyodbc`.
- Define `mssql` service in `tests/docker/compose.yaml` with Developer edition image.
- Start container with `python scripts/dbs.py up mssql`.
- Verify connectivity, transactional DDL rollback, savepoints, and basic sqlglot `tsql` parsing.
- Output: `docs/evidence/phase-20/20.1-mssql-spike.md`.

### Packet 20.2: Connection & Secrets
- `parse_mssql_dsn()` in `src/unsql/engines/mssql.py`.
- Support `mssql://user:pass@host:port/db?driver=...` and `odbc://...`.
- Secret reference indirection (`env:`, `keyring:`).
- Sanitize logged strings: zero passwords in connection logs or error traces.
- Enforce refusal of privileged `sa` role without explicit test override (`UNSQL_TEST_ALLOW_SA=1` per D-165).
- Output: `docs/evidence/phase-20/20.2-mssql-connection.md`.

### Packet 20.3: Adapter Contract Suite
- Implement `MSSQLEngineAdapter` extending `EngineAdapter`.
- `execute_unit`, `execute_query` with `?` parameter binding.
- Transaction management: `begin()`, `commit()`, `rollback()`.
- Savepoint management: `create_savepoint()`, `rollback_savepoint()`.
- Error normalization mapping pyodbc `Error`, `OperationalError`, `ProgrammingError`, `IntegrityError` to `EngineError` taxonomy.
- Output: `docs/evidence/phase-20/20.3-mssql-adapter.md`.

### Packet 20.4: Catalog Introspection & Fingerprinting
- Introspect metadata via `sys.tables`, `sys.columns`, `sys.types`, `sys.indexes`, `sys.key_constraints`, `sys.foreign_keys`, `sys.views`.
- Support bracket identifiers and schema scoping (default `dbo`).
- Produce deterministic SHA-256 schema snapshot fingerprint.
- Output: `docs/evidence/phase-20/20.4-mssql-introspection.md`.

### Packet 20.5: T-SQL Analysis & Function Allow/Deny Lists
- Create `src/unsql/sql/functions_tsql.toml` (100+ scalar, aggregate, window, and math functions).
- Create `src/unsql/sql/denied_tsql.toml` (blocking `xp_cmdshell`, `OPENROWSET`, `OPENQUERY`, `BULK INSERT`, `sp_configure`, `RECONFIGURE`, `EXEC` of string, `sp_executesql`, linked servers, `USE`).
- Reject client batch separator `GO`.
- Handle bracket-quoted identifiers `[schema].[table].[col]`.
- Output: `docs/evidence/phase-20/20.5-mssql-analysis.md`.

### Packet 20.6: Capability Truth Tests
- Prove behavior: `ddl_transactions=True`, `preview_rollback_safe=True`, `savepoints=True`.
- Query timeouts and cancellation testing.
- Record capability matrix truth in `MSSQL_CAPABILITIES`.
- Output: `docs/evidence/phase-20/20.6-mssql-capabilities.md`.

### Packet 20.7: Privileges & Tagging
- Session tagging with application name `APP=unsql` and `sp_set_session_context 'unsql_user', '...'`.
- Provision dedicated test users `unsql_ro` and `unsql_rw`.
- Verify database-native denial of mutations for `unsql_ro`.
- Output: `docs/evidence/phase-20/20.7-mssql-privileges.md`.

### Packet 20.8: Import and Export Conformance
- Phase 9 export verification: CSV formula injection neutralization (`=`, `+`, `-`, `@`).
- JSON export serialization and logical type proposal mapping for T-SQL types.
- Atomic mid-batch DML rollback on constraint failure.
- Output: `docs/evidence/phase-20/20.8-mssql-io.md`.

### Packet 20.9: Benchmark Conformance & Unsupported Report
- Seed canonical 8-table benchmark schema on SQL Server.
- Add 10 SQL Server benchmark cases (`BM-053` through `BM-062`).
- Verify standing regression across SQLite, PostgreSQL, Oracle, and MySQL oracles.
- Document architectural limitations in `docs/phase20/unsupported.md`.
- Output: `docs/evidence/phase-20/20.9-mssql-benchmark.md` and `docs/evidence/phase-20/PHASE-REPORT.md`.
