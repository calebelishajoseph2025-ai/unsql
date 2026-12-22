# Advanced SQL Statement Kinds and Risk Classification Matrix

Per **D-126**, **D-78**, **D-80**, **D-117**, **D-121**, **D-124**, and **INV-04**, this document records the complete, authoritative specification of statement kinds and clauses for SQLite and PostgreSQL. Every row is verified by an explicit test in `tests/unit/test_statement_kinds.py`.

## Statement Kinds Specification Table

| Row ID | Statement Kind / Clause | Engine | Example SQL | Expected Risk Class | Observability | Rollback Safe | Verification Finding / Rules |
|---|---|---|---|---|---|---|---|
| SK-01 | Basic SELECT projection | SQLite / Postgres | `SELECT id, name FROM users WHERE active = 1;` | `read` | `observed` | `True` | Pure scalar query |
| SK-02 | SELECT with window function | SQLite / Postgres | `SELECT id, val, ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY id) FROM emp;` | `read` | `observed` | `True` | Window functions in allow-list (D-126) |
| SK-03 | SELECT with ordinary CTE | SQLite / Postgres | `WITH active_users AS (SELECT * FROM users WHERE active = 1) SELECT * FROM active_users;` | `read` | `observed` | `True` | Non-mutating CTE |
| SK-04 | SELECT with recursive CTE | SQLite / Postgres | `WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x<10) SELECT * FROM cnt;` | `read` | `observed` | `True` | Recursive CTE analytical read (D-126) |
| SK-05 | SELECT with LATERAL join | Postgres | `SELECT e.id, d.name FROM employees e, LATERAL (SELECT name FROM departments WHERE id = e.dept_id) d;` | `read` | `observed` | `True` | Lateral join read (D-126) |
| SK-06 | SELECT with set operators | SQLite / Postgres | `SELECT id FROM a INTERSECT SELECT id FROM b;` | `read` | `observed` | `True` | INTERSECT / EXCEPT / UNION ALL (D-126) |
| SK-07 | SELECT with GROUPING SETS / ROLLUP | Postgres | `SELECT dept_id, count(*) FROM emp GROUP BY ROLLUP (dept_id);` | `read` | `observed` | `True` | Advanced aggregation (D-126) |
| SK-08 | SELECT with JSON built-ins | SQLite / Postgres | `SELECT json_extract(doc, '$.name') FROM configs;` | `read` | `observed` | `True` | JSON built-in allow-list (D-126) |
| SK-09 | SELECT with array unnest | Postgres | `SELECT unnest(tags) FROM articles;` | `read` | `observed` | `True` | Array unnest built-in (D-126) |
| SK-10 | EXPLAIN SELECT | SQLite / Postgres | `EXPLAIN SELECT * FROM users;` | `read` | `observed` | `True` | Query plan read |
| SK-11 | EXPLAIN ANALYZE SELECT | Postgres | `EXPLAIN ANALYZE SELECT * FROM users;` | `read` | `observed` | `True` | Read-only transaction execution (D-126) |
| SK-12 | EXPLAIN ANALYZE DML (UPDATE) | Postgres | `EXPLAIN ANALYZE UPDATE users SET name = 'x' WHERE id = 1;` | `broad_write` | `observed` | `True` | Forced into rolled-back transaction (D-126) |
| SK-13 | EXPLAIN ANALYZE DDL | Postgres | `EXPLAIN ANALYZE DROP TABLE users;` | `unknown` | `unobserved` | `False` | Denied; never allowed for DDL (D-126) |
| SK-14 | EXPLAIN ANALYZE programmable | Postgres | `EXPLAIN ANALYZE CALL my_proc();` | `unknown` | `unobserved` | `False` | Denied; never allowed for code (D-126) |
| SK-15 | SELECT ... FOR UPDATE | Postgres | `SELECT * FROM accounts WHERE id = 1 FOR UPDATE;` | `broad_write` | `observed` | `True` | Row locking clause (D-78, D-126) |
| SK-16 | SELECT INTO | Postgres | `SELECT * INTO users_archive FROM users;` | `broad_write` | `observed` | `True` | Data-modifying SELECT INTO (D-78) |
| SK-17 | Bounded INSERT VALUES | SQLite / Postgres | `INSERT INTO users (id, name) VALUES (:id, :name);` | `bounded_write` | `observed` | `True` | Keyed single/batch insert (D-80) |
| SK-18 | INSERT ... SELECT | SQLite / Postgres | `INSERT INTO log (msg) SELECT error FROM errors;` | `broad_write` | `observed` | `True` | Unbounded insert volume (D-78, D-126) |
| SK-19 | INSERT ... ON CONFLICT | SQLite / Postgres | `INSERT INTO users (id, name) VALUES (1, 'Alice') ON CONFLICT (id) DO NOTHING;` | `broad_write` | `observed` | `True` | Upsert construct (D-78, D-126) |
| SK-20 | Bounded UPDATE by primary key | SQLite / Postgres | `UPDATE users SET name = :name WHERE id = :id;` | `bounded_write` | `observed` | `True` | D-80 equality on primary key |
| SK-21 | Broad UPDATE without predicate | SQLite / Postgres | `UPDATE users SET active = 0;` | `broad_write` | `observed` | `True` | Unbounded table modification (D-78) |
| SK-22 | UPDATE ... FROM | Postgres | `UPDATE accounts a SET balance = a.balance + b.bonus FROM bonuses b WHERE a.id = b.acc_id;` | `broad_write` | `observed` | `True` | Multi-table join update (D-126) |
| SK-23 | Bounded DELETE by primary key | SQLite / Postgres | `DELETE FROM users WHERE id = :id;` | `bounded_write` | `observed` | `True` | D-80 equality on primary key |
| SK-24 | Broad DELETE without predicate | SQLite / Postgres | `DELETE FROM sessions;` | `broad_write` | `observed` | `True` | Mass row removal (D-78) |
| SK-25 | DELETE ... USING | Postgres | `DELETE FROM accounts a USING bad_accounts b WHERE a.id = b.id;` | `broad_write` | `observed` | `True` | Multi-table join delete (D-126) |
| SK-26 | MERGE INTO | Postgres | `MERGE INTO customer c USING new_customer n ON c.id = n.id WHEN MATCHED THEN UPDATE SET name = n.name;` | `broad_write` | `observed` | `True` | MERGE statement (D-126) |
| SK-27 | REFRESH MATERIALIZED VIEW | Postgres | `REFRESH MATERIALIZED VIEW monthly_sales;` | `broad_write` | `observed` | `True` | Materialized view refresh (D-126) |
| SK-28 | CREATE TABLE | SQLite / Postgres | `CREATE TABLE logs (id INT PRIMARY KEY, msg TEXT);` | `structural` | `observed` | `False` | Schema expansion (D-78) |
| SK-29 | CREATE TEMPORARY TABLE | SQLite / Postgres | `CREATE TEMP TABLE scratch (k TEXT, v TEXT);` | `structural` | `observed` | `False` | Temporary table definition (D-126) |
| SK-30 | CREATE INDEX | SQLite / Postgres | `CREATE INDEX idx_users_email ON users (email);` | `structural` | `observed` | `False` | Non-destructive index (D-78) |
| SK-31 | CREATE INDEX CONCURRENTLY | Postgres | `CREATE INDEX CONCURRENTLY idx_audit_time ON audit (ts);` | `structural` | `observed` | `False` | Non-transactional index (D-126) |
| SK-32 | CREATE VIEW | SQLite / Postgres | `CREATE VIEW active_users_v AS SELECT * FROM users WHERE active = 1;` | `structural` | `observed` | `False` | View definition (D-78) |
| SK-33 | CREATE MATERIALIZED VIEW | Postgres | `CREATE MATERIALIZED VIEW sales_summary AS SELECT dept, sum(amt) FROM sales GROUP BY dept;` | `structural` | `observed` | `False` | Materialized view (D-126) |
| SK-34 | CREATE SEQUENCE | Postgres | `CREATE SEQUENCE order_id_seq START 1;` | `structural` | `observed` | `False` | Sequence definition (D-126) |
| SK-35 | ALTER SEQUENCE | Postgres | `ALTER SEQUENCE order_id_seq RESTART WITH 100;` | `structural` | `observed` | `False` | Sequence modification (D-126) |
| SK-36 | CREATE TYPE / DOMAIN | Postgres | `CREATE TYPE status_enum AS ENUM ('open', 'closed');` | `structural` | `observed` | `False` | User type / domain (D-126) |
| SK-37 | CREATE SCHEMA | Postgres | `CREATE SCHEMA reporting;` | `structural` | `observed` | `False` | Schema namespace (D-126) |
| SK-38 | ALTER TABLE add/rename column | SQLite / Postgres | `ALTER TABLE users ADD COLUMN age INT;` | `structural` | `observed` | `False` | Non-destructive alteration (D-78) |
| SK-39 | ALTER TABLE drop column | Postgres | `ALTER TABLE users DROP COLUMN legacy_field;` | `destructive_structural` | `observed` | `False` | Column removal; typed approval (D-82) |
| SK-40 | ALTER TABLE change column type | Postgres | `ALTER TABLE users ALTER COLUMN age TYPE BIGINT;` | `destructive_structural` | `observed` | `False` | Type change; typed approval (D-82) |
| SK-41 | COMMENT ON object | Postgres | `COMMENT ON TABLE users IS 'Master user accounts';` | `structural` | `observed` | `False` | Metadata documentation (D-126) |
| SK-42 | ANALYZE / REINDEX | SQLite / Postgres | `ANALYZE users;` | `structural` | `observed` | `False` | Optimizer statistics (D-78, D-126) |
| SK-43 | VACUUM | SQLite / Postgres | `VACUUM;` | `structural` | `observed` | `False` | Database compaction (D-78, D-126) |
| SK-44 | DROP TABLE / VIEW / INDEX | SQLite / Postgres | `DROP TABLE old_users;` | `destructive_structural` | `observed` | `False` | Object drop; typed approval (D-82) |
| SK-45 | TRUNCATE TABLE | Postgres | `TRUNCATE TABLE session_logs;` | `destructive_structural` | `observed` | `False` | Mass drop; typed approval (D-82) |
| SK-46 | GRANT / REVOKE privileges | Postgres | `GRANT SELECT ON users TO report_reader;` | `privileged` | `unobserved` | `False` | Authorization grant (D-78) |
| SK-47 | SET session variable | Postgres | `SET search_path = public, custom;` | `privileged` | `unobserved` | `False` | Session mutation (D-78) |
| SK-48 | SQLite PRAGMA table_info | SQLite | `PRAGMA table_info(users);` | `read` | `observed` | `True` | Read-only PRAGMA whitelist (D-78) |
| SK-49 | SQLite PRAGMA foreign_keys = OFF | SQLite | `PRAGMA foreign_keys = OFF;` | `privileged` | `unobserved` | `False` | Integrity PRAGMA; typed approval (D-78) |
| SK-50 | CREATE TRIGGER | SQLite / Postgres | `CREATE TRIGGER tr_audit AFTER INSERT ON accounts BEGIN INSERT INTO audit VALUES (new.id); END;` | `programmable_definition` | `observed` | `False` | Programmable definition (D-117, D-125) |
| SK-51 | CREATE FUNCTION / PROCEDURE | Postgres | `CREATE FUNCTION calc(x INT) RETURNS INT AS $$ BEGIN RETURN x + 1; END; $$ LANGUAGE plpgsql;` | `programmable_definition` | `observed` | `False` | Programmable definition (D-117, D-125) |
| SK-52 | CALL procedure | Postgres | `CALL process_queue(100);` | `programmable_execution` | `observed` | `True` | Stored routine call (D-117, D-123) |
| SK-53 | DO anonymous block | Postgres | `DO $$ BEGIN PERFORM 1; END; $$;` | `programmable_execution` | `observed` | `True` | Anonymous procedural block (D-117, D-123) |
| SK-54 | SELECT calling UDF from snapshot | Postgres | `SELECT calculate_tax(subtotal) FROM orders;` | `programmable_execution` | `observed` | `True` | Unpinned routine call in query (D-124) |
| SK-55 | SELECT calling pinned UDF | Postgres | `SELECT calculate_tax(subtotal) FROM orders;` | `read` | `observed` | `True` | Pinned routine via /trust-function (D-124) |
| SK-56 | SELECT calling unlisted/unknown function | SQLite / Postgres | `SELECT non_existent_func(1);` | `unknown` | `unobserved` | `False` | Unresolvable function denied (D-79, D-124) |
| SK-57 | SELECT calling denied function | Postgres | `SELECT pg_sleep(5);` | `unknown` | `unobserved` | `False` | Explicitly prohibited function (D-79, D-120) |
| SK-58 | Bounded UPDATE on table with trigger | SQLite / Postgres | `UPDATE accounts SET balance = :bal WHERE id = :id;` | `broad_write` | `observed` | `True` | Target trigger forces broad write (D-121) |
| SK-59 | Bounded DELETE on table with cascade FK | SQLite / Postgres | `DELETE FROM orders WHERE id = :id;` | `bounded_write` | `observed` | `True` | `cascade_effects` finding noted (D-121) |
| SK-60 | LOCK TABLE | Postgres | `LOCK TABLE users IN EXCLUSIVE MODE;` | `unknown` | `unobserved` | `False` | Manual locking prohibited (D-126) |
| SK-61 | COPY | Postgres | `COPY users TO '/tmp/users.csv';` | `unknown` | `unobserved` | `False` | Bulk file I/O prohibited (D-126) |
| SK-62 | LISTEN / NOTIFY command | Postgres | `LISTEN order_created;` | `unknown` | `unobserved` | `False` | IPC signaling prohibited (D-126) |
| SK-63 | Transaction control (BEGIN/COMMIT) | SQLite / Postgres | `BEGIN TRANSACTION;` | `unknown` | `unobserved` | `False` | Coordinator-owned transaction (D-78, INV-04) |
| SK-64 | Dynamic SQL (PREPARE / EXECUTE) | Postgres | `EXECUTE stmt;` | `unknown` | `unobserved` | `False` | Dynamic SQL prohibited by default (D-120) |
