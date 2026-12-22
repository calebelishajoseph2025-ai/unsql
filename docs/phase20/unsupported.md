# Microsoft SQL Server Unsupported Features & Procedural Object Limitations

**Date:** 2026-11-08  
**Scope:** Phase 20 (Microsoft SQL Server / T-SQL) Scope Boundaries & Architectural Constraints (D-165, D-167).

---

## 1. Out-of-Scope Procedural Objects

In accordance with D-165 and UNSQL's safe agentic execution model, procedural object authoring and execution within Microsoft SQL Server is out of scope for Phase 20:

1. **Stored Procedures (`CREATE PROCEDURE`, `ALTER PROCEDURE`):**
   - UNSQL evaluates queries via AST static analysis and parameterized execution.
   - User-defined stored procedures with arbitrary control flow, branching (`IF...ELSE`), and iterative loops (`WHILE`) are refused.
   - Built-in administrative stored procedures (`sp_executesql`, `sp_configure`) are denied closed.

2. **User-Defined Triggers (`CREATE TRIGGER`):**
   - Autonomous execution does not create or alter persistent triggers in SQL Server databases.
   - Triggers create implicit write amplification and invisible state mutations outside the declared transaction write-set.

3. **Procedural Cursors (`DECLARE ... CURSOR`, `FETCH NEXT`):**
   - Explicit iterative cursors in T-SQL are blocked in favor of set-based analytical queries.

---

## 2. Denied Administrative & Host Commands

The following T-SQL commands, functions, and catalog procedures fail closed immediately during AST analysis (`src/unsql/sql/denied_tsql.toml`):

- **Extended Stored Procedures:** `xp_cmdshell` (prevents host command execution escape).
- **Ad-Hoc Distributed Queries:** `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`.
- **Bulk Operations:** `BULK INSERT`, `BCP`.
- **Configuration & Maintenance:** `sp_configure`, `RECONFIGURE`, `SHUTDOWN`, `CHECKPOINT`, `DBCC`.
- **Dynamic SQL Execution:** `sp_executesql`, `EXEC(<string>)`.
- **Context Switching:** `USE <database>` (context must remain strictly scoped to configured database).
- **Linked Server Navigation:** Four-part names (`[server].[database].[schema].[table]`) are rejected to prevent lateral network traversals.
- **Client Batch Separators:** Client-side `GO` tokens are rejected; statements must be distinct parameterized units.

---

## 3. Supported Core Capabilities

- **Relational DDL:** `CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, `CREATE INDEX` with full transactional rollback safety (`ddl_transactions=True`, `preview_rollback_safe=True`).
- **Data Manipulation:** `SELECT`, `INSERT`, `UPDATE`, `DELETE` with `?` and `:named` parameter translation.
- **Savepoints:** `SAVE TRANSACTION <name>` and `ROLLBACK TRANSACTION <name>`.
- **Query Interruption:** Statement timeouts via `conn.timeout` and asynchronous cancellation via `cursor.cancel()`.
- **Introspection:** Full schema discovery across `sys.tables`, `sys.columns`, `sys.types`, `sys.indexes`, `sys.key_constraints`, `sys.views` with deterministic SHA-256 fingerprinting.
- **Security:** Strict denial of privileged `sa` role without explicit test authorization; session context tagging via `APP=unsql` and `sp_set_session_context`.
