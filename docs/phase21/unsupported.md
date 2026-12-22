# IBM Db2 Unsupported Features & Scope Limitations

**Date:** 2026-11-09  
**Scope:** Phase 21 (IBM Db2 LUW Community Edition) Scope Boundaries & Architectural Constraints (D-104, D-113, D-131, D-163, D-165, D-167).

---

## 1. Out-of-Scope Procedural Objects (SQL PL)

In accordance with D-165 and UNSQL's safe agentic execution model, procedural object authoring and execution within IBM Db2 is out of scope for Phase 21:

1. **Stored Procedures (`CREATE PROCEDURE`, `ALTER PROCEDURE`):**
   - UNSQL evaluates queries via whitelist AST static analysis and parameterized execution.
   - User-defined stored procedures with arbitrary control flow, branching (`IF...ELSE`), and iterative loops (`WHILE`, `LOOP`, `REPEAT`) are refused.
   - Procedure invocation (`CALL <procedure>`) is denied closed.

2. **User-Defined Triggers (`CREATE TRIGGER`):**
   - Autonomous execution does not create or alter persistent triggers in Db2 databases.
   - Triggers create implicit write amplification and invisible state mutations outside the declared transaction write-set.

3. **Procedural Blocks & Cursors (`BEGIN ATOMIC ... END`, `DECLARE ... CURSOR`):**
   - Compound SQL procedural blocks and explicit iterative cursors are blocked in favor of set-based analytical queries.

---

## 2. Denied Administrative & CLP Commands

The following Db2 CLP utilities, commands, and catalog procedures fail closed immediately during static analysis (`src/unsql/sql/denied_db2.toml` and `src/unsql/sql/db2_analyzer.py`):

- **Administrative Routine:** `SYSPROC.ADMIN_CMD` (prevents administrative maintenance operations from SQL statements).
- **Bulk & Data Utilities:** `LOAD`, `IMPORT`, `EXPORT`.
- **Maintenance Commands:** `RUNSTATS`, `REORG`, `BACKUP`, `RESTORE`, `QUIESCE`, `PRUNE`, `TERMINATE`.
- **Process Management:** `FORCE APPLICATION`, `ARCHIVE LOG`.

---

## 3. Engine Quirks & Dialect Limitations

1. **Deny-by-Default Static Analyzer (D-165):**
   - Because `sqlglot` lacks a native IBM Db2 dialect, Db2 queries are analyzed via a strict whitelist analyzer (`src/unsql/sql/db2_analyzer.py`) that admits ONLY positively recognized statement forms (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE TABLE/VIEW/INDEX`, `ALTER TABLE`, `DROP TABLE/VIEW/INDEX`, `SAVEPOINT`, `ROLLBACK TO SAVEPOINT`, `RELEASE SAVEPOINT`).
   - Unrecognized constructs and non-whitelisted functions fail closed (`ErrorCode.ANALYSIS_UNPARSEABLE` or `ErrorCode.POLICY_DENIED`).

2. **Explicit NOT NULL in Primary Keys (SQL0542N):**
   - In IBM Db2 LUW, all columns participating in a `PRIMARY KEY` or unique constraint MUST be explicitly declared `NOT NULL`. Omitting `NOT NULL` produces `SQL0542N`.

3. **Index Key Length on Standard 4K Bufferpools (SQL0613N):**
   - On default 4K page sizes, index keys cannot exceed ~1024 bytes. Columns with unique constraints or indexes must be sized accordingly (e.g. `VARCHAR(255)`) rather than large text types (`VARCHAR(4000)`).

4. **Recursive CTE Join Syntax (SQL0345N):**
   - In IBM Db2 LUW recursive CTEs, the recursive fullselect cannot contain an explicit ANSI `JOIN ... ON` clause. The recursive member MUST use an implicit comma join with a `WHERE` clause:
     `FROM departments d, DeptHierarchy r WHERE d.parent_dept_id = r.dept_id`.

5. **Database Name Length Limit (SQL0104N):**
   - IBM Db2 LUW strictly limits database names to a maximum of 8 characters (e.g. `unsqldb`).

6. **Savepoint Destruction on Commit (SQL0880N):**
   - In Db2, committing a transaction destroys all active savepoints. `preview()` avoids committing while inside an active preview transaction to preserve the savepoint rollback anchor.

7. **Windows Clidriver Loading:**
   - Under Windows Python 3.8+, loading the `ibm_db` C-extension requires explicit registration of all DLL directories under `clidriver` via `os.add_dll_directory` (`clidriver/bin`, `clidriver/bin/amd64.VC12.CRT`, `clidriver/bin/amd64.VC14.CRT`, `clidriver/bin/icc64`, `clidriver/security/plugin/IBM/client`).

---

## 4. Supported Core Capabilities

- **Relational DDL:** `CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, `CREATE INDEX`, `DROP INDEX` with full transactional rollback safety (`ddl_transactions=True`, `preview_rollback_safe=True`).
- **Data Manipulation:** `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `MERGE` with `?` parameter translation from `:named` parameters.
- **Savepoints:** `SAVEPOINT <name> ON ROLLBACK RETAIN CURSORS` and `ROLLBACK TO SAVEPOINT <name>`.
- **Introspection:** Full schema discovery across `SYSCAT.TABLES`, `SYSCAT.COLUMNS`, `SYSCAT.TABCONST`, `SYSCAT.KEYCOLUSE`, `SYSCAT.REFERENCES`, `SYSCAT.INDEXES`, `SYSCAT.VIEWS` with deterministic composite SHA-256 schema fingerprinting.
- **Security:** Strict denial of privileged `db2inst1` role without explicit test authorization; workload management session context tagging via `SYSPROC.WLM_SET_CLIENT_INFO`; least privilege enforcement verifying native rejection of writes under `unsql_ro`.
- **Benchmark Suite:** Canonical 8-table benchmark schema seeding and 10 benchmark cases (`BM-063` through `BM-072`).
