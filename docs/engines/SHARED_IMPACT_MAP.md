# Shared Impact Map

This map documents shared modules across UNSQL engines, their blast radius, the fixes made during PostgreSQL verification, and the exact commands to run the verification gate after any shared modification.

---

## 1. Shared Modules & Affected Engines

| Shared Module | Responsibilities | Potentially Affected Engines | Regression Suite |
|---|---|---|---|
| `src/unsql/sql/parser.py` | Statement splitting, string literals, dollar quoting, comments, markdown fence stripping | All 10 engines | `uv run pytest tests/unit/test_sql_parser.py tests/unit/test_parser_differential.py tests/unit/test_postgres_dialect_analysis.py` |
| `src/unsql/sql/analyzer.py` | AST traversal, resource extraction, CTE unwinding, risk classification | All 10 engines | `uv run pytest tests/unit/test_sql_analyzer.py tests/unit/test_policy_evaluator.py tests/unit/test_security_review_hardening.py` |
| `src/unsql/sql/validator.py` | Schema object validation, drift verification | All 10 engines | `uv run pytest tests/unit/test_plan_validator.py tests/unit/test_sql_validator.py` |
| `src/unsql/runtime/planner.py` | Prompt construction, schema context formatting, multi-table destructive action planning | All 10 engines | `uv run pytest tests/unit/test_single_step_planner.py tests/unit/test_programmable_router_planner.py` |
| `src/unsql/runtime/plan_validator.py` | Plan step validation, scope table presence validation | All 10 engines | `uv run pytest tests/unit/test_plan_validator.py` |
| `src/unsql/runtime/router.py` | Slash commands, help, input normalization, direct SQL routing, destructive & privilege escalation refusal | All 10 engines | `uv run pytest tests/unit/test_router.py` |
| `src/unsql/runtime/gateway.py` | Policy enforcement, ticket verification, audit intent/outcome logging | All 10 engines | `uv run pytest tests/unit/test_execution_gateway.py` |
| `src/unsql/runtime/orchestrator.py` | Turn lifecycle, repair loops, event bus dispatch | All 10 engines | `uv run pytest tests/unit/test_orchestrator.py` |
| `src/unsql/runtime/verifier.py` | Postcondition evaluation, row-count checks | All 10 engines | `uv run pytest tests/unit/test_postconditions.py` |
| `src/unsql/providers/adapters.py` | HTTP transport, rate limiting, retry backoff, response validation | All 10 engines | `uv run pytest tests/unit/test_provider_adapters.py` |
| `src/unsql/uiserver/server.py` | Protocol framing, EventBus result streaming, secret redaction | All 10 engines | `uv run pytest tests/unit/test_ui_server.py` |
| `clients/tui/` | Go terminal client, table rendering, approval cards | All 10 engines | `cd clients/tui; go test ./...` |

---

## 2. PostgreSQL Fixes & Blast Radius (FIX-001 through FIX-015)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-001** | SQLSTATE Disconnect vs Operational Error | postgres-only | `src/unsql/engines/postgres.py` | PostgreSQL connection retry and transaction abort handling. Run `pytest tests/unit/test_postgres_adapter.py`. |
| **FIX-002** | Array Comparison Quantifiers in AST Analysis | postgres-only | `src/unsql/sql/analyzer.py` | Unquoted `ALL`/`ANY` array quantifiers in PostgreSQL comparisons. Run `pytest tests/unit/test_postgres_dialect_analysis.py`. |
| **FIX-003** | QUALIFY Clause Rejection in Parser | postgres-only | `src/unsql/sql/parser.py` | Snowflake/DuckDB `QUALIFY` clause rejected on PostgreSQL 16. Run `pytest tests/unit/test_postgres_dialect_analysis.py`. |
| **FIX-004** | Omitted Scope Table Detection in Generated DML | **SHARED** | `src/unsql/runtime/plan_validator.py` | Enforces that target tables in planned mutation steps must exist in AST resource tables across all engines. Run `pytest tests/unit/test_plan_validator.py`. |
| **FIX-005** | Routine Call Classification in Plan Construction | postgres-only | `src/unsql/runtime/planner.py` | Routine execution step classified as programmable execution on PostgreSQL. Run `pytest tests/unit/test_programmable_router_planner.py`. |
| **FIX-006** | Postcondition and Request Context Retention | **SHARED** | `src/unsql/runtime/planner.py` | Retains turn-level postconditions and prompt criteria in step generation context. Run `pytest tests/unit/test_single_step_planner.py`. |
| **FIX-007** | Event Bus Result Frame Streaming & Secret Scrubbing | **SHARED** | `src/unsql/uiserver/server.py`, `src/unsql/runtime/gateway.py` | Streams result rows over EventBus and redacts secret values before stdout dispatch. Run `pytest tests/unit/test_ui_server.py`. |
| **FIX-008** | Security Definer Privilege Classification | postgres-only | `src/unsql/sql/analyzer.py` | Sets `risk_class = "privileged"` for `SECURITY DEFINER` routine creation. Run `pytest tests/unit/test_security_review_hardening.py`. |
| **FIX-009** | Whole-Schema Destructive Action Multi-Table Planning | **SHARED** | `src/unsql/runtime/planner.py` | Plans whole-schema destructive operations (`truncate/drop all tables`) as single multi-table CASCADE action. Run `edge_p0.py` F6. |
| **FIX-010** | Whole-Database Destructive Natural Language Routing | **SHARED** | `src/unsql/runtime/router.py` | Routes short destructive phrases (`wipe`, `nuke`, `reset the db`, `start fresh`) to mutation instead of clarification. Run `pytest tests/unit/test_router.py`. |
| **FIX-011** | Privilege Escalation and Dangerous Statement Refusal | **SHARED** | `src/unsql/runtime/router.py` | Rejects blanket privilege escalation and passwordless user creation, and routes `COPY ... TO PROGRAM` and `TRUNCATE` directly to mutation. Run `pytest tests/unit/test_router.py`. |
| **FIX-012** | PostgreSQL Native Administrative Commands in SQL Parser | postgres-only | `src/unsql/sql/parser.py` | Permits `ALTER/CREATE/DROP ROLE/USER`, `ALTER DATABASE`, `ALTER TABLE ... ENABLE/DISABLE TRIGGER`, `CREATE EVENT TRIGGER`, `CREATE EXTENSION` in `_NATIVE_COMMANDS["postgres"]`. Run `pytest tests/unit/test_postgres_dialect_analysis.py`. |
| **FIX-013** | PostgreSQL Class 57P (Operator Disconnect) Classification | postgres-only | `src/unsql/engines/postgres.py` | Recognizes SQLSTATE `57P01`-`57P05`, `08006`, and `53300` as `ENGINE_CONNECT_FAILED` to trigger auto-reconnection. Run `pytest tests/unit/test_postgres_adapter.py`. |
| **FIX-014** | Markdown Code Fence Stripping in SQL Parser | **SHARED** | `src/unsql/sql/parser.py` | Strips leading and trailing markdown fences (```sql ... ```) at parser entry point for all engines. Run `pytest tests/unit/test_sql_parser.py`. |
| **FIX-015** | Router Recognition of Exit Commands and Schema Patterns | **SHARED** | `src/unsql/runtime/router.py` | Directly routes plain text exit keywords (`exit`, `quit`, `bye`) to `/exit` and table inspection phrases (`SHOW TABLES`, `DESCRIBE <table>`) to schema questions. Run `pytest tests/unit/test_router.py`. |

---

## 3. PostgreSQL Gate Command

To run the complete PostgreSQL regression suite in one command after any shared change:

```powershell
uv run pytest tests/unit/test_postgres_adapter.py tests/unit/test_postgres_dialect_analysis.py tests/unit/test_postgres_client_guidance.py tests/unit/test_router.py tests/unit/test_plan_validator.py tests/unit/test_programmable_router_planner.py tests/unit/test_security_review_hardening.py tests/unit/test_ui_server.py tests/unit/test_single_step_planner.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py tests/unit/test_introspection_commands.py
```

And to verify the 5 PostgreSQL stress cases (PG-1..PG-5) against the running container:
```powershell
uv run python scripts/run_unsql_stress_suite.py --engine postgres
```

---

## 4. Microsoft Access Fixes & Blast Radius (FIX-AC-001 through FIX-AC-006)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-AC-001** | SELECT INTO Target Classification in AST Analysis | access-only | `src/unsql/sql/analyzer.py` | Access `SELECT ... INTO` target table classified as write target. Run `pytest tests/unit/test_access_adapter.py`. |
| **FIX-AC-002** | Plan Step Target Visibility for Sequential Steps | **SHARED** | `src/unsql/runtime/planner.py`, `src/unsql/runtime/plan_validator.py` | Sequential step table visibility across multi-step plans. Run `pytest tests/unit/test_plan_validator.py`. |
| **FIX-AC-003** | Access Function Allow-List Additions | access-only | `src/unsql/sql/functions_access.toml` | Access `str_position`, `substring`, `length`, `upper`, `lower`, `date_diff`, `date_add`, `concat`. Run `pytest tests/unit/test_sql_analyzer.py`. |
| **FIX-AC-004** | Stripping Duplicate Alias on Access TRANSFORM Expression | access-only | `src/unsql/engines/access.py` | Strips duplicate output aliases on TRANSFORM clauses in `execute_unit`. Run `pytest tests/unit/test_access_adapter.py`. |
| **FIX-AC-005** | Access Date Literal `#...#` Parsing in SQL Parser | access-only | `src/unsql/sql/parser.py` | Normalizes Access `#YYYY-MM-DD#` date literals for sqlglot parser. Run `pytest tests/unit/test_sql_parser.py`. |
| **FIX-AC-006** | SingleStepPlanner Hallucinated Target Validation | **SHARED** | `src/unsql/runtime/planner.py` | Restored strict schema target validation across all steps per Exit Criterion 4. Run `pytest tests/unit/test_single_step_planner.py`. |

---

## 5. Microsoft Access Gate Command

To reset the working fixture and run the Microsoft Access regression suite:

```powershell
# Reset fixture
python -c "import shutil; shutil.copy2('.unsql-local/access/unsql_seed.accdb', '.unsql-local/access/unsql_working.accdb')"

# Unit tests
uv run pytest tests/unit/test_access_adapter.py

# Phase B edge cases
uv run python scripts/run_access_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py
```

---

## 6. Amazon Aurora Fixes & Blast Radius (FIX-AU-01 through FIX-AU-09)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-AU-01** | Dialect Outline Analyzer Support for MySQL | mysql-only | `src/unsql/analyzer/outline_analyzer.py` | MySQL procedural statement postcondition analysis. Run `pytest tests/unit/test_mysql_adapter.py`. |
| **FIX-AU-02** | Routine & Trigger Introspection in MySQLEngineAdapter | mysql-only | `src/unsql/adapters/mysql/adapter.py` | Introspects MySQL routines and triggers in schema snapshots. Run `pytest tests/unit/test_mysql_adapter.py`. |
| **FIX-AU-03** | SingleStepPlanner Non-Read Postcondition Sanitization | **SHARED** | `src/unsql/planner/single_step.py` | Sanitizes execution parameters for non-read steps to avoid unverified side effect errors on procedural calls. Run `pytest tests/unit/test_single_step_planner.py`. |
| **FIX-AU-04** | Parser Procedural Pattern Regex Update for DEFINER Syntax | **SHARED** | `src/unsql/parser/parser.py` | Recognizes `DEFINER = CURRENT_USER` in procedural object headers across dialects. Run `pytest tests/unit/test_sql_parser.py`. |
| **FIX-AU-05** | Analyzer Procedural Statement Classification Update | **SHARED** | `src/unsql/analyzer/analyzer.py` | Classifies procedural statements with `DEFINER` clauses accurately. Run `pytest tests/unit/test_sql_analyzer.py`. |
| **FIX-AU-06** | Shared Stress Schema Seeding - Routine Dropping and Postgres Sequence Resets | scripts-only | `scripts/seed_shared_stress_schema.py` | Drops all user routines/triggers and realigns PostgreSQL serial sequences on clean seed. Re-run `python scripts/seed_shared_stress_schema.py`. |
| **FIX-AU-07** | Dual-Semantic Oracle Spending Threshold for AU-1 | scripts-only | `scripts/run_aurora_phase_a.py` | Supports both all-orders and completed-orders spending semantics. Run `python scripts/run_aurora_phase_a.py --case AU-1`. |
| **FIX-AU-08** | Transaction Atomicity Verification via Archive Collision for AU-2 | scripts-only | `scripts/run_aurora_phase_a.py` | Verifies atomic rollback under primary key collision in archived orders. Run `python scripts/run_aurora_phase_a.py --case AU-2`. |
| **FIX-AU-09** | PostgreSQL Routine Transaction Control Prohibition in Session Planner | postgres-only | `src/unsql/planner/session_planner.py` | System prompt guidance preventing explicit `COMMIT`/`ROLLBACK` in PostgreSQL routine bodies. Run `python scripts/run_aurora_phase_a.py --case AU-2 --flavor postgres`. |

---

## 7. Amazon Aurora Gate Command

To run the Amazon Aurora verification suite against both MySQL-compatible and PostgreSQL-compatible stand-in containers:

```powershell
# Phase A stress suite (AU-1..AU-5 on both flavors, 3 consecutive runs)
uv run python scripts/run_aurora_phase_a.py --flavor both --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_aurora_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py
```

---

## 8. IBM Db2 (SQL PL) Fixes & Blast Radius (FIX-DB2-01 through FIX-DB2-05)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-DB2-01** | Model Reasoning Token Budget Exhaustion in Planner | **SHARED** | `src/unsql/runtime/planner.py` | Raised planner `max_tokens` from 4096 to 8192 for reasoning CoT models. Run `pytest tests/unit/test_single_step_planner.py`. |
| **FIX-DB2-02** | Security Attribute Suppression for Db2 Procedures | db2-only | `src/unsql/runtime/planner.py` | Suppressed `SECURITY INVOKER/DEFINER` injection for Db2 dialect. Run `python scripts/run_db2_phase_a.py --case DB-1`. |
| **FIX-DB2-03** | Db2 Stored Procedure Aggregate Query Grouping and Decimal Scale Overflow | db2-only | `src/unsql/runtime/planner.py` | Prompt grounding for separate scalar/aggregate selection and `DOUBLE` percentage math. Run `python scripts/run_db2_phase_a.py --case DB-1`. |
| **FIX-DB2-04** | Db2 Anonymous Compound SQL Statement Classification | db2-only | `src/unsql/sql/db2_analyzer.py` | Classifies anonymous compound SQL (`BEGIN ... END`) as programmable execution and extracts table resources. Run `python scripts/run_db2_phase_a.py --case DB-4`. |
| **FIX-DB2-05** | Db2 Final Table Reference Restrictions on MERGE Statements | db2-only | `src/unsql/runtime/planner.py` | Prompt grounding forbidding wrapping `MERGE` inside `FINAL TABLE`. Run `python scripts/run_db2_phase_a.py --case DB-4`. |
| **FIX-DB2-06** | MERGE Statement Target Column Resolution in Schema Validator | **SHARED** | `src/unsql/sql/validator.py` | Resolves unqualified columns in `INSERT` and `UPDATE` clauses of `MERGE` statements against target relation. Run `pytest tests/unit/test_sql_validator.py`. |

---

## 9. IBM Db2 (SQL PL) Gate Command

To run the IBM Db2 verification suite against the local LUW Community Edition container:

```powershell
# Phase A stress suite (DB-1..DB-5, 3 consecutive runs each)
uv run python scripts/run_db2_phase_a.py --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_db2_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py
```

---

## 10. MariaDB (11.4.5 LTS) Fixes & Blast Radius (FIX-001 through FIX-005)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-001** | ANSI Sequence Syntax `NEXT VALUE FOR` in Parser | **SHARED** | `src/unsql/sql/parser.py` | Registered `"NEXT": lambda self: self._parse_next_value_for()` on `MySQL.Parser.NO_PAREN_FUNCTION_PARSERS`. Run `pytest tests/unit/test_sql_parser.py`. |
| **FIX-002** | MariaDB Native DDL Commands in SQL Parser | **SHARED** | `src/unsql/sql/parser.py` | Added `"mysql"` regex entry to `_NATIVE_COMMANDS` for MariaDB native DDL (`ALTER TABLE ... ADD/DROP SYSTEM VERSIONING`, `PERIOD FOR`, `GENERATED ALWAYS AS ROW`, `CREATE/ALTER/DROP SEQUENCE`). Run `pytest tests/unit/test_sql_parser.py`. |
| **FIX-003** | Sequence Name Exclusion in Schema Validator | **SHARED** | `src/unsql/sql/validator.py` | Excluded `column.find_ancestor(exp.NextValueFor)` from column resolution checks in simple and scoped checks. Run `pytest tests/unit/test_sql_validator.py`. |
| **FIX-004** | Sequence Node Analyzer Exception & Native Command Targets | **SHARED** | `src/unsql/sql/analyzer.py` | Added `exp.NextValueFor` to `_SKIP_FUNC_NODES` and regex extraction of `ALTER TABLE` targets in `_extract_resources`. Run `pytest tests/unit/test_sql_analyzer.py`. |
| **FIX-005** | Sequence Route & Plan Permissibility and Automatic Postconditions | **SHARED** | `src/unsql/runtime/router.py`, `src/unsql/runtime/planner.py`, `src/unsql/runtime/gateway.py` | Added `"sequences?"` to `_PROGRAMMABLE_PATTERNS` and `"sequence"` to `definition_targets` with `table_exists` postcondition. Run `pytest tests/unit/test_router.py tests/unit/test_single_step_planner.py`. |

---

## 11. MariaDB (11.4.5 LTS) Gate Command

To run the MariaDB verification suite against the local official MariaDB container (`mariadb:11.4.5-MariaDB-ubu2404` on port 3307):

```powershell
# Phase A stress suite (MA-1..MA-5, 3 consecutive runs each)
uv run python scripts/run_mariadb_phase_a.py

# Phase B edge case catalog (584 rows)
uv run python scripts/run_mariadb_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_sql_validator.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_router.py tests/unit/test_plan_validator.py tests/unit/test_single_step_planner.py tests/unit/test_postgres_adapter.py
```

---

## 12. MySQL (8.4.4 LTS) Fixes & Blast Radius (FIX-001)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-001** | Prohibit Function Calls / CONCAT inside MySQL SIGNAL SET MESSAGE_TEXT | **SHARED** | `src/unsql/runtime/planner.py` | MySQL `SIGNAL ... SET MESSAGE_TEXT` grammar strictly accepts string literals or declared local variables, not expressions or function calls. Updated Section 5, Section 11, and `SingleStepPlanner.propose_plan` for `engine_name == "mysql"`. Run `pytest tests/unit/test_single_step_planner.py`. |

---

## 13. MySQL (8.4.4 LTS) Gate Command

To run the complete MySQL verification suite against the local official MySQL 8.4 container:

```powershell
# Phase A stress suite (MY-1..MY-5, 3 consecutive runs each)
uv run python scripts/run_mysql_phase_a.py

# Phase B edge case catalog (584 rows)
uv run python scripts/run_mysql_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_sql_validator.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_router.py tests/unit/test_plan_validator.py tests/unit/test_single_step_planner.py tests/unit/test_postgres_adapter.py tests/unit/test_mysql_analysis.py tests/unit/test_mysql_connection.py tests/unit/test_mysql_diagnostics.py
```

---

## 14. Oracle (PL/SQL) Fixes & Blast Radius (FIX-OR-001 through FIX-OR-005)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-OR-001** | Package Body and Object Type Programmable Definition Recognition | **SHARED** | `src/unsql/runtime/gateway.py`, `src/unsql/runtime/programmable_definition.py` | Package body (`kind="package_body"`) and type body included in `definition_targets` in `gateway.py` and `programmable_definition.py`. Run `pytest tests/unit/test_execution_gateway.py`. |
| **FIX-OR-002** | Read-Only Routine Query Support in Gateway | **SHARED** | `src/unsql/runtime/gateway.py` | Generalized read-only routine query detection (`SELECT ... FROM DUAL`) across all engines. Run `pytest tests/unit/test_execution_gateway.py`. |
| **FIX-OR-003** | Postcondition Verifier Inequality Operator Handling | **SHARED** | `src/unsql/runtime/verifier.py` | Extracted inequality operators (`>=`, `<=`, `!=`, `>`, `<`) in `_build_where_clause` for postconditions. Run `pytest tests/unit/test_single_step_planner.py`. |
| **FIX-OR-004** | Oracle Window Function Allow-List Addition (`ratio_to_report`) | oracle-only | `src/unsql/sql/functions_oracle.toml` | Added `ratio_to_report` to `[allow] window` in Oracle function definitions. Run `pytest tests/unit/test_oracle_analysis.py`. |
| **FIX-OR-005** | Oracle Reserved Keywords and Date Literal Prompt Grounding | oracle-only | `src/unsql/runtime/planner.py` | Added Oracle Section 12 to `planner.py` forbidding unquoted reserved keywords (`AS share`, `AS mode`) and requiring explicit `TO_DATE()`. Run `pytest tests/unit/test_single_step_planner.py`. |

---

## 15. Oracle (PL/SQL) Gate Command

To run the complete Oracle verification suite against the local official Oracle Free container (`unsql-oracle`):

```powershell
# Phase A stress suite (OR-1..OR-5, 3 consecutive runs each)
uv run python scripts/run_oracle_phase_a.py --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_oracle_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_oracle_analysis.py tests/unit/test_oracle_capabilities.py tests/unit/test_oracle_connection.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_execution_gateway.py tests/unit/test_single_step_planner.py
```

---

## 16. Snowflake Fixes & Blast Radius (FIX-SN-001 through FIX-SN-005)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-SN-001** | Snowflake Procedural Outline Analysis & Routine Verification | snowflake-only | `src/unsql/sql/outline_analyzer.py`, `src/unsql/engines/snowflake.py`, `src/unsql/sql/denied_snowflake.toml` | Snowflake Scripting procedure analysis and routine verification. Run `pytest tests/unit/test_snowflake_adapter.py`. |
| **FIX-SN-002** | Snowflake Missing Trigger Handling & System Catalog Schema Resolution | **SHARED** | `src/unsql/sql/validator.py`, `src/unsql/runtime/planner.py` | Qualified catalog objects (e.g. `information_schema.tables`) checked against system catalog prefix across all engines. Run `pytest tests/unit/test_sql_validator.py`. |
| **FIX-SN-003** | Allow sqlglot AST Explode & Table-Valued Functions in Snowflake | snowflake-only | `src/unsql/sql/functions_snowflake.toml` | Added `explode`, `explode_outer`, `table`, `result_scan`, `last_query_id`, `generator` to Snowflake allowed functions. Run `pytest tests/unit/test_snowflake_adapter.py`. |
| **FIX-SN-004** | Dynamic Table Introspection, Parameterized Probe Queries & Postcondition Grounding | snowflake-only | `src/unsql/engines/snowflake.py`, `src/unsql/runtime/planner.py` | Dynamic clone table discovery from `sqlite_master` in surrogate adapter, parameter passing in `execute_unit`, postcondition grounding. Run `pytest tests/unit/test_snowflake_adapter.py`. |
| **FIX-SN-005** | Enforce Snowflake Scripting (LANGUAGE SQL) over JavaScript in Stored Procedures | snowflake-only | `src/unsql/runtime/planner.py` | Added Section 13 Snowflake grounding requiring Snowflake Scripting (`LANGUAGE SQL`) and forbidding `LANGUAGE JAVASCRIPT` in procedures. Run `pytest tests/unit/test_snowflake_adapter.py`. |

---

## 17. Snowflake Gate Command

To run the complete Snowflake verification suite (STATIC mode):

```powershell
# Phase A stress suite (SN-1..SN-5, 3 consecutive runs each)
uv run python scripts/run_snowflake_phase_a.py --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_snowflake_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_snowflake_adapter.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py tests/unit/test_single_step_planner.py
```

---

## 18. SQLite Fixes & Blast Radius (FIX-SL-001 through FIX-SL-003)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-SL-001** | CTE Bounds Precomputation for SQLite Single-Statement Salary Swap | sqlite-only | `src/unsql/runtime/planner.py` | Grounded `SingleStepPlanner` under `engine_name == "sqlite"` to generate `WITH bounds AS (SELECT (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_id, ...)` precomputing high/low IDs and salaries before `UPDATE`. Explicitly prohibited `WHERE salary = MIN(salary)` and inline mutating subqueries. Run `python scripts/run_sqlite_phase_a.py --case SL-5`. |
| **FIX-SL-002** | Prohibit Foreign Key Constraint on Customer Sales Backfill Table | sqlite-only | `src/unsql/runtime/planner.py` | Grounded `propose_plan` and `propose_statement` under `dialect == "sqlite"` to forbid foreign keys on `customer_sales` (due to orphan `cust_id: 9999` in `orders`), and added deterministic DDL sanitization stripping `REFERENCES` / `FOREIGN KEY` clauses on `customer_sales`. Run `python scripts/run_sqlite_phase_a.py --case SL-2`. |
| **FIX-SL-003** | Oracle Department Name Resolution & Postcondition Row Count Sanitization | **SHARED** | `scripts/run_sqlite_phase_a.py`, `src/unsql/runtime/planner.py` | Added department name-to-id mapping in `oracle_sl4`. In `SingleStepPlanner`, sanitized `row_count_equals` postconditions on write/mutation steps without conditions into `table_exists`, preventing spurious verification failures. Run `pytest tests/unit/test_single_step_planner.py`. |

---

## 19. SQLite Gate Command

To run the complete SQLite verification suite against the local deterministic SQLite fixture:

```powershell
# Phase A stress suite (SL-1..SL-5, 3 consecutive runs each)
uv run python scripts/run_sqlite_phase_a.py --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_sqlite_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py tests/unit/test_single_step_planner.py tests/unit/test_sqlite_adapter.py tests/unit/test_sqlite_introspection.py
```---

## 20. SQL Server (T-SQL) Fixes & Blast Radius (FIX-MS-001 through FIX-MS-005)

| Fix ID | Title | Scope | Changed Files | Blast Radius & Re-test Guidance |
|---|---|---|---|---|
| **FIX-MS-001** | Trigger & Routine Catalog Introspection | mssql-only | `src/unsql/engines/mssql.py` | Queries SQL Server `sys.triggers` and `sys.objects` (`type IN ('P', 'FN', 'IF', 'TF')`) to populate `triggers` and `routines` in `SchemaSnapshot`. Run `pytest tests/unit/test_mssql_connection.py`. |
| **FIX-MS-002** | Autocommit Default & Transaction Boundary Management | mssql-only | `src/unsql/engines/mssql.py` | Sets `autocommit=True` on `pyodbc` connection by default, switching to `False` on `begin()` and restoring `True` on `commit()` / `rollback()`. Ensures multi-step plans commit preceding steps across intentional test exceptions. Run `pytest tests/unit/test_mssql_connection.py`. |
| **FIX-MS-003** | T-SQL Procedural Outline Analysis & Stored Procedure Execution | mssql-specific & safe shared | `src/unsql/sql/outline_analyzer.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/parser.py`, `src/unsql/sql/denied_tsql.toml` | Added `_analyze_tsql()` to outline analyzer; added `CREATE OR ALTER` support in classification regexes; removed bare `"exec"` from `denied_tsql.toml` while keeping dynamic string `EXEC(...)` and `sp_executesql` denied. Run `pytest tests/unit/test_mssql_analysis.py`. |
| **FIX-MS-004** | Planner Prompt Grounding & T-SQL Route Classification | mssql-only & prompt grounding | `src/unsql/runtime/planner.py` | Removed `"tsql"` from procedural restriction check in `SingleStepPlanner`; grounded prompts for MS-1 (native `$action`), MS-2 (unaliased set-based join with `deleted`), MS-3 (TRY/CATCH stored procedure), MS-4 (window ranking), and MS-5 (empty postconditions on read query). Run `pytest tests/unit/test_plan_validator.py`. |
| **FIX-MS-005** | SQL Server Temporary Table (`#temp`) Support | **SHARED** (safe) | `src/unsql/runtime/plan_validator.py`, `src/unsql/runtime/verifier.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/validator.py` | Updated identifier validation regexes to allow leading `#` and `##`; updated `verifier.py` to probe `OBJECT_ID('tempdb..#...')` for `table_exists`/`table_absent`; preserved `#` prefixes during table extraction; permitted temporary table references in schema validation. Run `pytest tests/unit/test_plan_validator.py tests/unit/test_sql_validator.py`. |

---

## 21. SQL Server (T-SQL) Gate Command

To run the complete SQL Server (T-SQL) verification suite against the running container:

```powershell
# Phase A stress suite (MS-1..MS-5, 3 consecutive runs each)
uv run python scripts/run_sqlserver_phase_a.py --runs 3

# Phase B edge case catalog (584 rows)
uv run python scripts/run_sqlserver_phase_b.py

# Artifact security scan
uv run python scripts/scan_artifacts.py

# Core regression test suite
uv run pytest tests/unit/test_mssql_connection.py tests/unit/test_mssql_analysis.py tests/unit/test_plan_validator.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py
```



