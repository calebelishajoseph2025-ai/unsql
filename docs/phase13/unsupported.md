# Phase 13: Unsupported Features and Architectural Boundaries (MySQL and MariaDB)

## 1. Implicit DDL Commit (D-104)
Unlike PostgreSQL and SQLite, both MySQL and MariaDB execute an implicit `COMMIT` before and after every DDL statement.
Statements affected include:
- `CREATE TABLE`, `DROP TABLE`, `ALTER TABLE`, `TRUNCATE TABLE`
- `CREATE INDEX`, `DROP INDEX`
- `CREATE VIEW`, `DROP VIEW`
- `CREATE PROCEDURE`, `DROP PROCEDURE`, `CREATE FUNCTION`, `DROP FUNCTION`
- `CREATE TRIGGER`, `DROP TRIGGER`

### Implications for UNSQL:
1. **No Transactional DDL:** `MYSQL_CAPABILITIES.ddl_transactions = False` and `MARIADB_CAPABILITIES.ddl_transactions = False`.
2. **Preview Safety:** Plans containing DDL statements are **not** preview-safe because running them inside a transaction will immediately persist changes to the catalog, preventing rollback. `preview_rollback_safe` is strictly `False`.
3. **Multi-Step Rollback:** Multi-step plans mixing DDL and DML cannot guarantee all-or-nothing atomicity across the DDL step boundary.

## 2. Denied Dangerous Commands & File Operations (D-120)
UNSQL strictly forbids operations that interact directly with the host filesystem or modify database server administration state:
- `SELECT ... INTO OUTFILE` / `SELECT ... INTO DUMPFILE`: Denied. File export must be handled securely through UNSQL's audited export pipeline.
- `LOAD DATA INFILE` / `LOAD DATA LOCAL INFILE`: Denied. Data import must proceed through UNSQL's inspected import executor.
- `SHUTDOWN`, `RESET MASTER`, `RESET SLAVE`, `CHANGE MASTER TO`, `PURGE BINARY LOGS`: Denied administrative commands.
- `INSTALL PLUGIN`, `UNINSTALL PLUGIN`: Denied code loading constructs.
- `GRANT`, `REVOKE`: Denied privilege manipulation commands outside administrative scope.

## 3. Denied Dangerous Functions (D-79, D-120)
- `sleep()`: Denied to prevent resource exhaustion / connection holding.
- `benchmark()`: Denied to prevent intentional CPU starvation.
- `load_file()`: Denied to prevent local filesystem exposure.
- `sys_eval()`, `sys_exec()`, `sys_get()`, `sys_set()`, `sys_bineval()`, `do_system()`: Denied OS command execution UDFs.

## 4. Privileged Root Connections (D-165)
Connecting to MySQL or MariaDB as the `root` user is refused by default to preserve the principle of least privilege. In test environments where schema provisioning requires superuser rights, the environment variable `UNSQL_TEST_ALLOW_ROOT=1` must be explicitly set.

## 5. Procedural Language Support Differences
- PL/SQL is specific to Oracle and is not supported on MySQL or MariaDB.
- Stored procedures on MySQL / MariaDB use standard SQL/PSM syntax (`BEGIN ... END`) and do not support autonomous transactions (`PRAGMA AUTONOMOUS_TRANSACTION`).
