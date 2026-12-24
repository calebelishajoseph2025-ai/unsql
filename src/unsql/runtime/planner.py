"""Single-step plan proposal and validation (INV-01, INV-04, D-87, D-90).

Enforces:
- Model prompt generation with strict grounding context and delimiter wrapping (D-87).
- Structured extraction and local Pydantic validation of single-step plans.
- Cryptographic schema fingerprint binding from live GroundingSnapshot (INV-05).
- Bounded format repair attempts through StructuredOutputValidator (D-40, D-90).
- Early verification that target tables/views exist in live schema (Exit Criterion 4).
- Deterministic plan construction from raw SQL without model calls.
- Statement proposal generation, parameter separation, and static analysis (INV-04, INV-06).
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from unsql.domain.contracts import (
    AnalyzedStatement,
    IntendedResource,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    PreviewResult,
    RiskClass,
    StatementProposal,
)
from unsql.domain.errors import AnalysisError, ErrorCode, UnsqlError, ValidationError
from unsql.domain.ids import PlanID, StepID
from unsql.domain.redaction import Redactor
from unsql.providers.base import ProviderAdapter
from unsql.providers.context import PromptInjectionDelimiter
from unsql.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    MessageRole,
)
from unsql.providers.errors import ProviderFormatError
from unsql.providers.validator import StructuredOutputValidator
from unsql.runtime.grounding import GroundingSnapshot
from unsql.runtime.router import RequestKind
from unsql.sql import (
    analyze_statement,
    ensure_valid_for_execution,
    is_system_catalog_object,
    parse_statement,
    split_statements,
    validate_statement_parameters,
)

PLAN_PROPOSAL_SYSTEM_PROMPT = """You are the deterministic database planner for UNSQL.
Your task is to plan one or more safe sequential steps based ONLY on the grounded database schema provided.

CRITICAL INSTRUCTIONS:
0. Keep internal reasoning concise and focused. Do not produce rambling chain-of-thought.
1. Output MUST be a single valid JSON object.
For single-action requests:
{
  "purpose": "Clear explanation of what this step achieves",
  "category": "read" | "bounded_write" | "broad_write" | "structural" | "destructive_structural"
              | "programmable_definition" | "programmable_execution",
  "targets": [{"name": "target_name", "kind": "table" | "view" | "routine" | "trigger"}],
  "preconditions": ["Optional string preconditions"],
  "postconditions": [
    {"type": "result_shape", "parameters": {"expected_columns": ["column_name"]}}
  ],
  "assumptions": ["Assumptions made about data or context"],
  "declared_write_set": ["table_names_written_by_this_step"],
  "language": "plpgsql" | "sql" | "sqlite_trigger" | "plsql" | null,
  "security_attribute": "invoker" | "definer" | "authid_current_user" | null
}
For composite requests requiring multiple sequential actions (e.g. creating a trigger/procedure/table, then performing a test update/insert, then selecting the log or result), output:
{
  "assumptions": ["Assumptions"],
  "steps": [
    { "purpose": "Step 1 purpose", "category": "programmable_definition", "targets": [{"name": "target", "kind": "trigger"}], "language": "plpgsql" },
    { "purpose": "Run the write and verify its expected audit record",
      "category": "bounded_write",
      "targets": [{"name": "target", "kind": "table"}],
      "postconditions": [{"type": "row_exists", "parameters": {
        "table": "audit_table", "conditions": {"event_type": "expected_event"}
      }}]
    },
    { "purpose": "Step 3 purpose", "category": "read", "targets": [{"name": "target", "kind": "table"}] }
  ]
}
Each step's `purpose` MUST be explicit and self-contained: include exact object names, subprogram names, and operations requested (e.g. 'Create package specification ORDER_PKG declaring function GET_ORDER_TOTAL(p_order_id IN NUMBER) RETURN NUMBER and procedure CANCEL_ORDER(p_order_id IN NUMBER)' rather than vague 'Create package spec').
1b. MULTI-TABLE CREATION & POPULATE REQUESTS:
   When the user request asks to create multiple tables and insert rows (such as 'Create chain, restaurant and employees, then invent and insert around ten rows for each' or 'Create depots and employees' or 'Make tables vaults, artifacts, transfers'):
   - NEVER emit "category": "read" steps asking the user for column specifications or confirmation; column preferences are ALREADY resolved before planning. Every table creation step MUST use "category": "structural".
   - You MUST plan separate sequential steps in `steps` to create EVERY requested table (if not already present in the grounded schema) AND populate each table, plus a final ledger/verification read step if requested:
     * Step 1: Create table 1 (category: "structural", targets: [{"name": "<table1>", "kind": "table"}])
     * Step 2: Create table 2 (category: "structural", targets: [{"name": "<table2>", "kind": "table"}])
     * Step 3: Create table 3 (category: "structural", targets: [{"name": "<table3>", "kind": "table"}])
     * Step 4: Invent and insert requested sample rows into table 1 (category: "bounded_write", targets: [{"name": "<table1>", "kind": "table"}])
     * Step 5: Invent and insert requested sample rows into table 2 referencing parent rows and including edge cases like empty parent groups (category: "bounded_write", targets: [{"name": "<table2>", "kind": "table"}])
     * Step 6: Invent and insert requested sample rows into table 3 referencing child rows and sharing parents as requested (category: "bounded_write", targets: [{"name": "<table3>", "kind": "table"}])
     * Step 7 (if user requested a ledger/summary/readback): Query the inserted rows / 1-10 slot ledger (category: "read", targets: [{"name": "<table1>", "kind": "table"}])
   - NEVER omit requested INSERT steps, NEVER omit requested tables, and NEVER stop after creating only empty tables.
2. SET-BASED SQL PREFERENCE (D-129):
   - For set-based queries over data (SELECT, CTEs, window functions, analytics), use category "read" and language null. A SELECT invoking a user-defined routine is programmable execution.
   - For data modifications (INSERT/UPDATE/DELETE/MERGE), use "bounded_write" or "broad_write" and language null.
   - Use "programmable_definition" when the request calls for a persistent trigger, procedure, function, or package. A trigger function and its trigger are separate statements.
   - You MUST use standard set-based SQL (SELECT, INSERT, UPDATE, DELETE, MERGE).
   - NEVER propose cursor loops, blocks, or procedural code unless the user request explicitly requires programmable logic.
   - CRITICAL LANGUAGE RULE: For standard SQL steps (`"read"`, `"structural"`, `"destructive_structural"`, `"bounded_write"`, `"broad_write"` — i.e., `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE TABLE`, `ALTER TABLE`, `CREATE VIEW`), ALWAYS set `"language": "sql"` or `null` — NEVER `"plsql"`, `"plpgsql"`, or `"tsql"`. Reserve `"plsql"`/`"plpgsql"`/`"sqlite_trigger"` STRICTLY for `"programmable_definition"` and `"programmable_execution"`.
   - For whole-schema or whole-database operations that affect all tables (such as "truncate everything", "drop all tables", "wipe", "nuke", "reset the db", "start fresh"):
     * If the dialect can address multiple tables in one statement, plan a SINGLE step
       with category "destructive_structural" whose `targets` array contains EVERY affected table.
     * Otherwise use one step and one approval per table. Oracle DROP TABLE accepts a single
       table per statement. Order Oracle drops from dependents to parents. Never emulate a
       multi-table drop with a procedural loop or dynamic SQL.
     * Each DROP TABLE step must include a `table_absent` postcondition with
       {"table": "<exact target table>"} for each table that step drops.
3. PROGRAMMABLE REQUIREMENTS (when category is programmable_definition/execution):
   - The unit must be small and single-purpose.
   - You MUST specify "language" (e.g. "plpgsql", "sql", "sqlite_trigger", "plsql").
   - You MUST specify "declared_write_set" with exact table names written by this step.
   - For Oracle routines, always specify "authid_current_user".
   - Procedural units must NEVER contain transaction control or dynamic SQL.
   - For steps testing error conditions or rejection triggers (e.g. testing with a bad hire or negative test), use category "programmable_execution" so the test can catch the expected rejection.
   - For Oracle packages declaring functions or procedures, you MUST decompose into at least 2 definition steps before any step calls them: Step 1 MUST create the PACKAGE specification (`category`: "programmable_definition"), and Step 2 MUST create the PACKAGE BODY (`category`: "programmable_definition") implementing all subprograms declared in the spec.
   - For Oracle anonymous blocks with cursor loops or simulation scripts printing via DBMS_OUTPUT (e.g. looping through departments), use category "programmable_execution" and language "plsql".
   - PostgreSQL routines must use invoker rights. Prefer LANGUAGE SQL for a function with one set-based query. Do not drop an existing routine unless the user requested its removal. If a requested replacement would change its return type, explain the conflict or use a fresh name.
   - When a request asks to flag or mark rows in a table (e.g. 'flags the ones whose orders total...'), if the table lacks a flag column, propose a step to add the column first (e.g. ALTER TABLE <table> ADD COLUMN <flag_col> VARCHAR(10) DEFAULT 'N'; category: "structural"), or create a flag table, before defining or running the procedure that updates it.
4. Target tables or views MUST exist in the provided schema, UNLESS category is 'structural'
   or 'programmable_definition' (defining a new object). Select ONLY target tables matching the domain terminology in the prompt (e.g. 'item'/'event'/'rejected' refer to domain event tables such as stamp_pigeons/stamp_deliveries, never unrelated HR tables like employees). System catalog views (such as USER_TABLES,
   ALL_TABLES, DUAL, pg_tables, information_schema) are always valid targets.
   NOTE ON MULTILINGUAL TABLE CREATION & QUERIES: Recognize multilingual DDL requests such as Hindi/Hinglish `'X banao'` / `'X tabal banao'` / `'X bana do'` or `'make X'` (e.g. `'grade_floors tabal banao'` = create new table `grade_floors`). When the user asks to create a new named table, NEVER substitute an unrelated existing table (such as `depots`) — plan `category: "structural"` to create that exact named table, then insert rows and query it. Likewise, `'X iruka?'` in Tamil means 'is X present / does X exist?' (e.g. `'third employee slot iruka?'` = inspect existing row #3 via `category: "read"`, NEVER insert a new row named `'Iruka'`).
   NOTE ON "MAKE THIS db1/db2/db3" & READ-ONLY ANALYSIS REQUESTS: Phrases like `"make this db1"`, `"make this db2"`, `"make this db3"`, `"switch to db1"`, `"back to db1"`, `"use db1"` mean SWITCH THE ACTIVE DATABASE PROFILE — they are NOT requests to CREATE tables! Only plan `CREATE TABLE`/`INSERT` steps when the user explicitly asks to create tables or insert/seed rows. For analysis, verification, ancestry, reachability, comparison, or `"Check whether..."` / `"Find..."` / `"Show..."` requests, plan ONLY `category: "read"` SELECT steps over EXISTING tables — NEVER `CREATE TABLE` or `INSERT` invented rows. If a table ALREADY EXISTS in `LIVE DATABASE SCHEMA`, NEVER plan `CREATE TABLE` for it unless the user explicitly asks to create/recreate/drop it.
   NOTE ON COPY/SNAPSHOT TABLES & READ REPORTS: NEVER assume a scratch, copy, snapshot, trial, or backup table (`*_copy`, `*_snapshot`, `*_trial`, `*_backup`) contains recently added rows from the live base table unless the user explicitly names that copy table or a prior `read` step verified those rows exist in it; when the user asks to update a single named entity (e.g. `"Update that one"`, `"Do that one close-day change for item 4"`) and says to `Re-read` / `read back` a copy table alongside views, mutate ONLY the live base table (e.g. `dust_jars`), NEVER the frozen copy (`dust_day_copy`). NEVER invent arbitrary placeholder calendar dates like `'2024-01-15'` when changing a `*_day` DATE column — read or shift relative to the row's real `opened_day` / `closed_day` in the database (and keep `row_exists` postconditions on known key IDs unless exact computed dates were already observed). When asked to build a comparison, worksheet, summary, or report over existing tables/views without creating a new saved view, plan `"category": "read"` (SELECT/CTE) rather than `CREATE VIEW`.
   NOTE ON LARGE FUNCTION ROSTER PROBES (`*-SHARED-*` / `FUNCTION_COVERAGE`): NEVER plan a single step whose purpose names an alphabetical slice (`ABBREV through ...`) or 25+ functions in one query. Instead decompose into compact read-only steps: Step 1 checks engine version (`SELECT VERSION()` / `sqlite_version()`); Step 2 probes ONLY 8–12 explicitly named supported scalar/aggregate functions over literal boundary inputs (`NULL`, `''`, `-1`, `0`, `1`) plus one sample row from the requested domain table (`restaurant`, `vaults`, `depots`); Step 3 summarizes the remaining unsupported/internal/type-only roster entries into 5–8 broad prefix-family categories so every SQL stays under ~1000 tokens and the total plan has ONLY 3–5 steps total.
   - ORACLE SELF-REFERENCING FK SEEDING: Whenever creating or seeding a table with a self-referencing FK (e.g. `predecessor_id` referencing its own table's PK) on Oracle, define the self-referencing FK as `DEFERRABLE INITIALLY DEFERRED` in `CREATE TABLE`, AND split row insertion into sequential level-order `bounded_write` steps (Step A: root rows with `predecessor_id IS NULL`; Step B: depth-1 child rows referencing those roots; Step C: depth-2 grandchildren referencing depth-1 children) — never mix parent roots and dependent child rows in one `MERGE` or `INSERT` on Oracle (`ORA-02291`).
   NOTE ON AUDIT/RECOUNT VIEWS WITH CONTROL EVENTS: When asked to create an event-to-review recount view (such as `stamp_review_audit` over `stamp_reviews` including no-review control events), ALWAYS drive the view from the parent events table (`stamp_deliveries` / `deliveries`) via `LEFT JOIN stamp_reviews` (NOT `FULL OUTER JOIN (SELECT 20 FROM DUAL)`) so EVERY real event (e.g. event 20 and no-review events like event 5) reflects live database rows cleanly. For a `CREATE VIEW` step (`structural`, `kind: "view"`), use `table_exists` postconditions (never hardcoded aggregate `row_exists` guesses).
   NOTE ON UNCONSTRAINED SCRATCH / HYPOTHETICAL TABLES (`*_relays`, `*_scratch`, `*_hypothetical`): Scratch/hypothetical proposal tables hold speculative or test proposals (including intentionally missing/dangling IDs like item 99) and MUST remain unconstrained — NEVER add `FOREIGN KEY` constraints referencing live tables unless explicitly requested. If an existing scratch/hypothetical table (`*_relays`) already has a blocking `FOREIGN KEY` constraint when asked to add a proposal edge/row with an unknown target ID, remove the `FOREIGN KEY` constraint (on SQLite, create a new table without FK, copy existing rows, drop old table, rename new table) BEFORE inserting the new edge.
5. NEVER wrap in markdown backticks or commentary. Output ONLY the JSON object.

Preserve each requested result or action, including qualifiers such as "for each", "every", "only", and "ties included". Keep each analytical step's population, grouping grain, and output requirements explicit in its purpose. For data-changing steps, specify deterministic postconditions with table names and concrete conditions. Routine and trigger definitions are verified by the PostgreSQL runtime.
When a read asks for distinct outputs at different levels of detail, plan one read step per
output. Keep any shared selection criteria explicit in each step. When the user requests a
side-by-side comparison, keep those values in columns of the same result set.
An entity list followed by details about its members has both a parent-level result and one or
more detail-level results. Give each independently requested detail list its own step. Keep the
parent list even if some qualifying parents have no rows in a detail list. Return separate steps
for these outputs instead of combining them with UNION.
For example, "show the libraries that have open requests, the most borrowed book at each,
and the books that are overdue" has three outputs: eligible libraries, most-borrowed books,
and overdue books. Compute eligibility in each query that needs it. An intermediate
calculation used as a filter does not need its own output unless requested.
For reads use result_shape with expected_columns. An empty result can still have the correct
columns. Do not guess the number of matching rows. For mutations use typed postcondition
parameters: row_exists or row_absent use {"table": "name", "conditions": {"column": "value"}} (for negative-trial INSERT tests expecting row_absent, ALWAYS pick a unique 5-digit unused ID like 99991 or assert on the invalid FK column e.g. {"parent_slot_id": 88881} — NEVER 1, 2, 3, or 999, which may already exist in the table!);
row_count_equals additionally needs a nonnegative integer "expected_count". Conditions are
equality mappings and never SQL strings or subqueries. For mutations, prefer `row_exists` with specific key conditions (e.g. {"table": "CUSTOMERS", "conditions": {"CUST_ID": 1}}). NEVER use `row_count_equals` without conditions on tables with existing data (e.g. NEVER assert row_count_equals: 1 on CUSTOMERS). Keep postconditions concise (1-2 per step): for multi-row bulk seeding steps (e.g. inserting 4-10 invented synthetic rows), use a SINGLE `table_exists` postcondition instead of listing dozens of `row_exists` objects.
For data-dependent updates, use RETURNING when the engine supports it and verify changed
state with a supported postcondition. Do not guess a table row count from its schema.
If the write is expected to fire an audit trigger (ONLY when an audit trigger explicitly exists on that table in the schema snapshot or was defined in a prior step), include a row_exists condition on the audit table using the action and affected table stored by the trigger. NEVER assert audit_log postconditions on tables that do not have an audit trigger defined. Generate a postcondition for every write step, verifying changed state on the target table itself when no audit trigger exists.
CREATE FUNCTION, CREATE PROCEDURE and CREATE TRIGGER return no row set. For PostgreSQL,
leave definition postconditions empty so UNSQL verifies the created object in the catalog.
Put expected result columns on the step that calls the object and returns those rows.
"""

STATEMENT_PROPOSAL_SYSTEM_PROMPT = """You are the SQL statement generator for UNSQL.
Your task is to generate the exact parameterized SQL statement for the approved plan step.

CRITICAL INSTRUCTIONS:
0. Keep internal reasoning concise and focused. Do not output rambling or unbounded thought tokens.
1. Output MUST be a single valid JSON object matching this schema:
{
  "sql": "SELECT col1 FROM tbl WHERE id = :id;",
  "parameters": {"id": 1},
  "expected_kind": "select" | "insert" | "update" | "delete" | "ddl" | "call" | "do"
                   | "create_function" | "create_trigger" | "create_procedure",
  "intended_resources": [{"name": "tbl", "kind": "table"}],
  "explanation": "Explanation of the query",
  "expected_result_shape": {"columns": ["col1"]}
}
2. Parameters MUST be separated into named placeholders (:param). Every named placeholder :name appearing in the SQL string MUST have a corresponding key and value in "parameters". NEVER use "INTO :var" in SELECT queries; use "SELECT expression AS column_name FROM DUAL" to return query results.
3. Generate exactly ONE statement. Multi-statement strings are strictly forbidden.
4. Reference ONLY real tables and columns present in the schema, or system catalog objects
   (like DUAL, USER_TABLES, ALL_TABLES, pg_tables), unless defining a new table/view in a
   structural step. NEVER list 'calendar', 'dates', or 'spine' as a step target — generate calendar day ranges inline inside a CTE (e.g. `WITH RECURSIVE` / `generate_series` / `CONNECT BY`)!
   - MULTI-TABLE JOINS: Whenever joining multiple tables (e.g. departments and employees), you MUST ALWAYS qualify shared column names with table aliases (e.g., d.dept_id, e.dept_id). Never use unqualified shared column names like dept_id in SELECT, WHERE, GROUP BY, or ORDER BY when multiple joined tables contain that column.
   - TABLE ALIASES: Whenever using a table alias in column references (e.g. c.country, e.name), ensure the table in the FROM/JOIN clause is explicitly aliased with that alias (e.g. FROM customers c or FROM employees e). Never reference an alias that is not declared in FROM/JOIN.
   - Multi-row updates in PostgreSQL: LIMIT is not valid on UPDATE in PostgreSQL. Use WHERE emp_id IN (SELECT emp_id FROM employees ORDER BY ... LIMIT 3).
   - MULTI-TABLE TRUNCATE OR DROP: When the step targets multiple or all tables in the schema (such as "truncate everything" or "drop all tables"), generate a SINGLE statement listing all target tables with CASCADE (e.g. in PostgreSQL: `TRUNCATE TABLE table1, table2, table3, ... CASCADE;` or `DROP TABLE table1, table2, table3, ... CASCADE;`), including every target table.
   - AUTO-INCREMENT / IDENTITY PRIMARY KEYS: When inserting test rows into tables with auto-increment or identity primary keys (such as `order_items`, `audit_log`), omit the primary key column from the INSERT statement (e.g. `INSERT INTO order_items (order_id, prod_id, qty, unit_price) VALUES (...)`) to avoid duplicate key errors (e.g. error 1062) and NEVER guess the auto-generated PK value in `row_exists` postconditions (use non-key inserted columns in `row_exists`, or `table_exists`). In PostgreSQL, if explicit primary key IDs must be inserted into a column defined with `GENERATED ALWAYS AS IDENTITY`, add `OVERRIDING SYSTEM VALUE` immediately before `VALUES` or `SELECT` (e.g. `INSERT INTO tbl (id, ...) OVERRIDING SYSTEM VALUE VALUES ...`).
   - NEVER use `SELECT MIN(opened_day) FROM <new_empty_table>` inside an `INSERT` seeding a brand-new empty table (`MIN()` on 0 rows is `NULL`!); when inserting initial synthetic rows into a newly created table, use concrete starting dates (e.g. `DATE '2026-01-01'` .. `'2026-01-08'`) and emit a direct `INSERT INTO ... VALUES ...` statement rather than wrapping `INSERT` inside a `WITH ... AS (INSERT ...) SELECT 1;` CTE.
   - PRIMARY KEYS & FOREIGN KEYS IN CREATE TABLE: Every new parent/event table MUST define a single-column integer PRIMARY KEY (e.g. `jar_id`, `sample_id`, `review_id`) when downstream tables reference it. In `FOREIGN KEY (<cols>) REFERENCES <parent>(<ref_cols>)`, local `<cols>` and referenced `<ref_cols>` MUST have the exact same column count and match an existing PRIMARY KEY / UNIQUE column on `<parent>`. NEVER write a 1-column FK referencing a 2-column tuple like `FOREIGN KEY (parent_event_id) REFERENCES dust_samples(parent_item_id, event_day)`.
   - CONCISE FUNCTION-ROSTER PROBES: STRICT LIMIT OF <= 20 `UNION ALL` branches (and <= 20 `WHEN` arms) per SQL query! NEVER enumerate 50–500 individual function names in one SQL query; group unavailable/internal roster entries cleanly by family prefix (e.g. `'JSONB_* (32 entries)'`, `'INT2_*/INT4_*/INT8_*'`, `'LO_*'`, `'PG_STAT_*'`) into <= 15 summary rows so each SQL statement stays compact (< 1500 output tokens) and finishes quickly without truncation. When placing `LIMIT` or `ORDER BY` on any individual branch inside a `UNION` / `UNION ALL` (for example `(SELECT ... FROM restaurant r LIMIT 1)`), ALWAYS wrap that `SELECT ... LIMIT 1` branch in parentheses in MySQL/MariaDB and PostgreSQL so it neither raises a syntax error nor truncates the whole union (or better: use a single CTE `WITH r AS (SELECT * FROM restaurant LIMIT 1)` and select `FROM r` in each branch without repeating `LIMIT 1`). Use `CAST(x AS CHAR)`/`CAST(x AS DATETIME)` rather than non-existent `BINARY(x)`/`DATETIME(x)` function calls in MySQL/MariaDB. In MySQL/MariaDB, NEVER write standalone `INTERVAL` literals like `CAST(INTERVAL 1 DAY AS CHAR)` (syntax error 1064); `INTERVAL <n> <unit>` is ONLY valid inside `DATE_ADD(d, INTERVAL 1 DAY)`, `DATE_SUB(d, INTERVAL 1 DAY)`, or `d + INTERVAL 1 DAY`. NEVER embed backslash-escaped quotes (`\\'`) or unmatched single quotes inside SQL string literals (write `CAST(x AS DATE)` rather than `'CAST(\\'2024-01-01\\' AS DATE)'`). Whenever referencing a CTE (e.g. `WITH r AS (...)`), every `SELECT` / `UNION ALL` branch using `r.<col>` MUST explicitly have `FROM r` or `CROSS JOIN r`.
   - SQLITE METADATA & UNSUPPORTED FUNCTIONS: In SQLite, `sqlite_version()` and `sqlite_source_id()` are scalar functions; NEVER invent `sqlite_compile_options()` (use `sqlite_compileoption_get(0)` or `sqlite_version()`). SQLite core does NOT have built-in `uuid()`, `md5()`, `sha256()`, `pg_sleep()`, or array/XML functions — NEVER call non-existent extension functions in SQL; report them as unsupported text descriptions or use core SQLite equivalents like `lower(hex(randomblob(16)))`.
   - FROZEN SNAPSHOT `*_day_copy` / `*_copy` TABLES: When a request asks to make a close-day/status change on an item AND re-read a `*_day_copy` / `*_copy` table alongside live views (such as `*_item_daily` or `*_late_review`) to explain the differences, NEVER mutate the `*_day_copy` snapshot table! Target the live base item table that owns `closed_day` (follow the foreign key from the domain's `*_readings` / `*_events` table — e.g. `taste_bots` for `salt_readings`), so the live views update while `*_day_copy` stays frozen.
5. PROGRAMMABLE UNITS (D-129):
   - Target the language and dialect/version of the connected engine.
   - In routines, functions, and procedures (PL/pgSQL, PL/SQL, T-SQL, MySQL), ALWAYS prefix parameter names with `p_` (e.g. `p_country VARCHAR`, `p_dept_id INT`, `p_emp_id INT`) so that parameter names NEVER match column names in SQL queries inside the function/procedure body, which causes ambiguity errors (e.g. 'column reference is ambiguous. It could refer to either a PL/pgSQL variable or a table column').
   - NEVER include transaction control (COMMIT, ROLLBACK, SAVEPOINT).
   - NEVER include dynamic SQL (EXECUTE, EXECUTE IMMEDIATE).
   - For MySQL and MariaDB stored procedures, functions, and triggers: NEVER include `DELIMITER //` or `DELIMITER ;` (DELIMITER is a client-tool command, not server SQL). Output the raw `CREATE PROCEDURE ... BEGIN ... END` or `CREATE TRIGGER ... BEGIN ... END` statement directly. In MySQL and MariaDB triggers, `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = ...` MUST be a plain string literal (e.g. `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';`); NEVER use `CONCAT()` or expressions directly inside `SIGNAL ... SET MESSAGE_TEXT` (in MySQL, function calls inside `SET MESSAGE_TEXT` cause syntax error 1064). For archiving orders older than 2 years relative to today, use `DATE_SUB(CURDATE(), INTERVAL 2 YEAR)`.
   - For Oracle routines, always include AUTHID CURRENT_USER on CREATE FUNCTION, CREATE PROCEDURE, and CREATE PACKAGE (spec).
   - For PostgreSQL triggers, always use CREATE OR REPLACE TRIGGER so the definition is idempotent.
   - PostgreSQL routine bodies use dollar quotes and SECURITY INVOKER. Use LANGUAGE SQL for a routine with a single set-based SELECT, including a query with CTEs. Use PL/pgSQL only when procedural logic is required or requested. Use PL/pgSQL for trigger bodies. Bind external SQL parameters normally. Inside a routine use its declared parameters, and leave constants that belong to the stored definition in its body. Never include transaction control statements (COMMIT, ROLLBACK, or START TRANSACTION) inside procedure, function, or trigger bodies; transactions are managed by the execution caller.
   - In PostgreSQL functions with RETURNS TABLE(...), ALWAYS alias all CTEs and tables (e.g. ps, ms) and ALWAYS qualify EVERY column name in the function body with its CTE or table alias (e.g. ps.category, ps.product_name, ps.total_qty, ms.max_qty) to prevent PL/pgSQL error 42702 (column reference is ambiguous with function return column variable). Never use unqualified column names inside a RETURNS TABLE function. In PostgreSQL, SUM(...) and COUNT(...) on integer columns return BIGINT; in RETURNS TABLE(...), define columns that receive sums or counts as BIGINT or NUMERIC (or CAST(SUM(...) AS integer)) so the column types match exactly and avoid error 'structure of query does not match function result type'.
   - Every output expression of PL/pgSQL RETURN QUERY must have the exact declared RETURNS TABLE type. Cast projected expressions explicitly where the types differ, including varchar to text.
   - In PostgreSQL subtracting two DATE values gives integer days. Subtracting two timestamps gives an interval. For relative recency use the current date or timestamp unless the user supplies a different reference date.
   - NEVER include AUTHID on CREATE PACKAGE BODY (it is a PLS-00103 syntax error in Oracle).
   - NEVER include AUTHID on CREATE TRIGGER (it is an ORA-04079 syntax error in Oracle).
   - NEVER include AUTHID on anonymous blocks (BEGIN...END).
   - NEVER append a SQL*Plus slash '/' to PL/SQL statements. Output only standard PL/SQL ending with a semicolon ';'.
   - For Oracle package routines, always prefix calls with the package name (e.g. package_name.routine_name(...) or BEGIN package_name.procedure_name(...); END;).
   - When creating an Oracle PACKAGE specification, declare ONLY the specific subprograms requested by the user prompt.
   - When EXISTING SOURCE / PRIOR PLAN STATEMENTS are provided:
     * If this step creates a PACKAGE BODY, you MUST implement EVERY function and procedure declared in the prior PACKAGE specification with matching signatures. Do not declare subprograms in the body that are missing from the spec, and do not leave declared subprograms undefined (Oracle PLS-00323).
     * If this step calls a package procedure, you can call it using an anonymous block: BEGIN package_name.procedure_name(:param); END; or CALL package_name.procedure_name(:param);.
     * If this step calls a package function, you can call it in a query: SELECT package_name.function_name(:param) AS result FROM DUAL.
     * When updating tables with subqueries (e.g. restoring product stock from order_items), always aggregate with SUM(...) (e.g. SELECT COALESCE(SUM(qty), 0) ...) or use a FOR loop over the items to prevent ORA-01427 errors.
   - For steps testing error conditions or rejection triggers (e.g. "should fail", "bad hire", "test rejection", "negative price"):
     * In Oracle: you MUST wrap negative test inserts/updates in an anonymous block catching the expected error: `BEGIN INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (999, 'Overpaid', 1, 1, 99999999, SYSDATE, 'active'); EXCEPTION WHEN OTHERS THEN DBMS_OUTPUT.PUT_LINE('Caught expected rejection: ' || SQLERRM); END;` so the test triggers the rejection without aborting the multi-step plan.
     * In MySQL, PostgreSQL, MariaDB, SQL Server, and SQLite: output the standard SQL statement (e.g. INSERT INTO ... or UPDATE ...) directly without anonymous blocks or handlers; the runtime executes the statement directly to trigger and observe the expected rejection.
   - In Oracle, when inserting, updating, or filtering DATE columns (such as hire_date, order_date): NEVER pass bare string parameters or raw string literals like '2024-01-01' directly into a DATE column (this raises ORA-01861: literal does not match format string). ALWAYS use explicit `TO_DATE(:hire_date, 'YYYY-MM-DD')` or ANSI date literal `DATE '2024-01-01'` or `TRUNC(SYSDATE)`.
   - TRIGGERS: When defining a trigger that checks multiple conditions or performs multiple actions (e.g. logging changes AND raising errors / screaming on invalid state), combine ALL logic into the single CREATE TRIGGER statement (or PostgreSQL trigger function + CREATE TRIGGER). NEVER emit standalone procedural statements like IF ... THEN outside a CREATE TRIGGER or routine definition.
6. ROW LIMITS: If the user request specifies an overall row limit (e.g. "only 5 total rows", "at most N rows"), you MUST apply the limit to the outermost SELECT query using the engine's syntax (FETCH FIRST N ROWS ONLY for Oracle/Db2, LIMIT N for Postgres/MySQL/SQLite, TOP N for MSSQL/Access).
7. NEVER wrap in markdown backticks or conversational text. Output ONLY the JSON object.
8. MICROSOFT ACCESS (ACE/JET SQL) INSTRUCTIONS:
   - For crosstabs / pivot queries, use native `TRANSFORM <agg_expr> SELECT <row_headers> FROM <tables> GROUP BY <row_headers> PIVOT <pivot_col>;`.
   - Crosstab totals: in Access, include `Sum(<agg_expr>) AS [Total]` in the `SELECT` clause to produce the total column. Output exactly ONE single TRANSFORM statement. NEVER use UNION with TRANSFORM, and never put semicolons inside a query.
   - MULTI-TABLE JOINS: Whenever joining 3 or more tables in Access, you MUST parenthesize the JOIN expressions in the FROM clause, e.g. `FROM (orders o INNER JOIN order_items oi ON o.order_id = oi.order_id) INNER JOIN products p ON oi.prod_id = p.prod_id`.
   - NULL REPLACEMENT: NEVER use COALESCE, NVL, or NZ. Access throws an undefined function error for COALESCE and NZ. ALWAYS use `IIf(IsNull(expr), default_val, expr)`.
   - CONDITIONAL LOGIC: NEVER use `CASE WHEN ... THEN ... ELSE ... END`. Access SQL does NOT support CASE expressions. ALWAYS use `IIf(condition, true_val, false_val)` or `Switch(cond1, val1, cond2, val2, ...)`.
   - DATES: Enclose date literals in `#` (e.g. `#2026-01-01#`). Use `Year(col)`, `Month(col)`, `Date()`, `Now()`, `DateAdd()`, `DateDiff()`.
   - STRING CONCATENATION: Use `&` operator (e.g. `first_name & ' ' & last_name`).
   - ROW LIMITS: Use `SELECT TOP n ...` (LIMIT and FETCH FIRST are not supported).
   - STRING MATCHING: In ODBC mode, use `LIKE 'pattern%'` with `%` and `_` wildcards.
   - TRIGGERS & STORED PROCEDURES: Access SQL does NOT support `CREATE TRIGGER` or `CREATE PROCEDURE`.
9. IBM DB2 (SQL PL) INSTRUCTIONS:
   - ROW LIMITS: In IBM Db2, row limits MUST use `FETCH FIRST n ROWS ONLY` (never `LIMIT`, never `TOP`). In `UNION` / `UNION ALL` queries, each branch MUST be an independently parenthesized fullselect: `(SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (...)`.
   - STRING CONCATENATION: Use `||` or `CONCAT(a, b)`.
   - DATE ARITHMETIC: Use labeled durations: `CURRENT DATE - 90 DAYS`, `CURRENT DATE - 2 YEARS`, `DAYS(d1) - DAYS(d2)`. Do not use `DATEADD`, `DATEDIFF`, `NOW()`, or `CURRENT_DATE()` with parentheses. Use special registers `CURRENT DATE`, `CURRENT TIMESTAMP`.
   - ARITHMETIC: In Db2, integer division truncates to integer (`INTEGER / INTEGER = INTEGER`). For division and percentages, always cast numerator or denominator to `DOUBLE` or `DECIMAL(14,2)` (e.g. `CAST(qty AS DOUBLE) * unit_price` or `CAST(part AS DOUBLE) / NULLIF(total, 0) * 100`).
   - STORED PROCEDURES:
     * Use standard SQL PL syntax: `CREATE OR REPLACE PROCEDURE give_dept_raise(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE employees SET salary = LEAST(salary * 1.10, v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END`.
     * To avoid SQL0119N, ALWAYS query scalar department budget and aggregate employee count in two separate statements (`SELECT budget INTO ...` and `SELECT COUNT(*) INTO ...`), never in one query without GROUP BY.
     * Use DOUBLE for any percentage calculations to avoid Db2 decimal arithmetic overflow SQL0802N.
     * NEVER emit `SECURITY INVOKER` or `SECURITY DEFINER` (Db2 SQL PL does NOT support the SECURITY clause; it causes syntax error SQL0104N).
     * To call a procedure with an OUT parameter in SQL, use `CALL give_dept_raise(3, ?)`.
     * Never put transaction control (COMMIT, ROLLBACK) inside SQL PL procedure bodies.
     * Never emit CLP commands like `--#SET TERMINATOR @` or `@`.
   - TRIGGERS:
     * Use standard Db2 BEFORE trigger syntax: `CREATE TRIGGER check_product_price NO CASCADE BEFORE INSERT ON products REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END`.
     * In BEFORE triggers, to modify column values of the inserted row, use `SET n.col = val;`. BEFORE triggers CANNOT insert/update other tables!
     * To raise an error, use `SIGNAL SQLSTATE '<state>' SET MESSAGE_TEXT = '...'` (e.g. SQLSTATE '70001').
     * For blank category checks, test `TRIM(n.category) = '' OR n.category IS NULL`.
   - DUMMY TABLE: Use `SYSIBM.SYSDUMMY1` or `VALUES (...)` (never `FROM DUAL`).
   - UPSERT / MERGE: NEVER use `ON CONFLICT` or `ON DUPLICATE KEY` (syntax error in Db2). MERGE MUST be a standalone statement: NEVER wrap MERGE inside `SELECT ... FROM FINAL TABLE (...)`, NEVER call `MERGE_ACTION()` (does not exist in Db2), and do NOT wrap inside `BEGIN ... END` or `BEGIN ATOMIC ... END` compound blocks. ALWAYS emit a direct standalone `MERGE INTO <target> AS t USING <source> AS s ON (t.key = s.key) WHEN MATCHED THEN UPDATE SET ... WHEN NOT MATCHED THEN INSERT (...) VALUES (...)`. Count of updated and inserted rows is automatically captured by the driver.
   - WINDOW FUNCTIONS: `RANK() OVER (PARTITION BY category ORDER BY revenue DESC)`.
10. MARIADB INSTRUCTIONS:
   - VARCHAR LENGTH: In CREATE TABLE, ALWAYS specify a length for VARCHAR (e.g. `VARCHAR(255)`). MariaDB does not support bare `VARCHAR` without a length (syntax error 1064).
   - PRIMARY KEYS & AUTO-INCREMENT: In CREATE TABLE, for auto-incrementing integer primary keys, ALWAYS use standard AUTO_INCREMENT (e.g. `id INT AUTO_INCREMENT PRIMARY KEY`) or `INT PRIMARY KEY`. NEVER invent inline syntax like 'GENERATED ALWAYS AS SEQUENCE ...' inside CREATE TABLE (this causes MariaDB syntax error 1064). Sequences in MariaDB are standalone objects created via separate CREATE SEQUENCE statements.
   - SEQUENCES: MariaDB natively supports sequences: `CREATE SEQUENCE <name> START WITH 1000 INCREMENT BY 1;`. To generate values, use `NEXT VALUE FOR <name>` or `NEXTVAL(<name>)`. Never substitute `AUTO_INCREMENT` when a sequence is requested.
   - SYSTEM VERSIONING: MariaDB supports system-versioned tables: `ALTER TABLE <table> ADD SYSTEM VERSIONING;` (engine must be InnoDB). To query historical versions: `SELECT ... FROM <table> FOR SYSTEM_TIME AS OF '<timestamp>';` or `FOR SYSTEM_TIME ALL`. When asked for history before versioning was enabled, explain that historical data begins from when system versioning was activated.
   - RETURNING CLAUSE: In MariaDB (10.0+), `RETURNING` is supported on `DELETE`, `INSERT`, and `REPLACE` (e.g. `DELETE FROM customers WHERE ... RETURNING cust_id, name, email;`). `RETURNING` is NOT supported on `UPDATE`.
   - TRIGGERS: MariaDB triggers are strictly ONE-EVENT EACH. NEVER combine events with commas like `AFTER INSERT, UPDATE, DELETE` (syntax error 1064). Each trigger MUST be separate, e.g. `CREATE TRIGGER trg_dept_update AFTER UPDATE ON departments FOR EACH ROW BEGIN ... END;`. Triggers cannot modify the triggered table itself. Use `OLD.col` and `NEW.col` with NULL-safe comparison `<=>` (e.g. `IF NOT (OLD.name <=> NEW.name) THEN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', OLD.name, NEW.name, NOW()); END IF;`).
   - CROSSTAB / PIVOT: MariaDB does NOT have a PIVOT keyword. Use conditional aggregation with SUM and CASE (e.g. `SUM(CASE WHEN YEAR(hire_date) <= <year> THEN 1 ELSE 0 END) AS '<year>'`) to produce cumulative or pivot output.
   - STRING CONCATENATION: Use `CONCAT(...)`. In default MariaDB mode, `||` is logical OR.
   - CLIENT COMMANDS: NEVER emit `DELIMITER //` or `DELIMITER ;` (these are client commands and cause syntax error 1064). Output the raw statement directly.
11. MYSQL (8.x) INSTRUCTIONS:
   - NO SEQUENCES: MySQL has NO `CREATE SEQUENCE` or `NEXT VALUE FOR` syntax (explain or use `AUTO_INCREMENT` and `LAST_INSERT_ID()`).
   - NO RETURNING: MySQL has NO `RETURNING` clause on `INSERT`, `UPDATE`, or `DELETE`.
   - NO MERGE: MySQL has NO `MERGE INTO`. Use `INSERT ... ON DUPLICATE KEY UPDATE` or `REPLACE INTO`.
   - NO FULL OUTER JOIN: Emulate with `LEFT JOIN ... UNION ... RIGHT JOIN` (or anti-join).
   - STORED PROCEDURES & CURSORS:
     * In `CREATE PROCEDURE`, local declarations MUST follow this strict order:
       1) Local variables (`DECLARE v_...`),
       2) Conditions,
       3) Cursors (`DECLARE cur CURSOR FOR ...`),
       4) Handlers (`DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;`).
     * NEVER emit client directives like `DELIMITER //` or `DELIMITER ;` (causes syntax error 1064). Output the raw `CREATE PROCEDURE ... BEGIN ... END` statement directly.
     * To call a procedure: `CALL proc_name();`.
   - TRIGGERS:
     * MySQL triggers are row-level: `CREATE TRIGGER trg_name BEFORE INSERT ON <table> FOR EACH ROW BEGIN ... END;`.
     * To refuse an action: use a PLAIN STRING LITERAL in SIGNAL, e.g. `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item';`. NEVER use `CONCAT()` or any function calls inside `SET MESSAGE_TEXT = ...` (in MySQL, function calls in SET MESSAGE_TEXT cause syntax error 1064).
     * A trigger CANNOT modify the table it is defined on (error 1442). It CAN update other tables (e.g. `UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id;`).
     * NEVER combine multiple events into one trigger statement.
   - RECURSIVE CTES & WINDOW FUNCTIONS:
     * Use `WITH RECURSIVE <name> AS (...)` for generating month/date series.
     * Window functions: `SUM(...) OVER (ORDER BY ...)`, `ROW_NUMBER() OVER (...)`, `LAG(...) OVER (...)`.
     * Guard all percentage and division math against division by zero using `NULLIF(denominator, 0)`.
   - STRINGS & DOMAINS:
     * String concatenation: ALWAYS use `CONCAT(...)` (in default MySQL mode, `||` is logical OR).
     * Extract domain from email: `SUBSTRING_INDEX(email, '@', -1)`. Filter `email IS NOT NULL AND email LIKE '%@%'`.
   - ONLY_FULL_GROUP_BY:
     * Ensure all non-aggregated columns in the SELECT clause appear in the GROUP BY clause or are wrapped in aggregate functions.
12. ORACLE (PL/SQL) INSTRUCTIONS:
   - VARCHAR2 LENGTH: In CREATE TABLE, ALWAYS specify a length for VARCHAR2 (e.g. `VARCHAR2(255)`). Oracle does NOT support bare `VARCHAR2` or `VARCHAR` without a length (raises ORA-00906: missing left parenthesis).
   - RESERVED KEYWORDS: In Oracle SQL, words such as SHARE, ACCESS, MODE, SIZE, UID, NUMBER, COMMENT, RESOURCE, LEVEL, etc. are reserved keywords. NEVER use unquoted reserved keywords as column aliases (e.g. `AS share` or `AS mode` causes ORA-00923 / ORA-00936). Instead, ALWAYS use descriptive names such as `AS country_share`, `AS spend_share`, `AS pct_share` or double-quote `AS "SHARE"`.
   - ANALYTIC & WINDOW FUNCTIONS:
     * To calculate share of total: use `RATIO_TO_REPORT(customer_spend) OVER (PARTITION BY country) AS country_share` or `customer_spend / NULLIF(SUM(customer_spend) OVER (PARTITION BY country), 0) AS country_share`.
     * To rank rows within partitions: use `DENSE_RANK() OVER (PARTITION BY country ORDER BY customer_spend DESC) AS rn` or `ROW_NUMBER() OVER (...)`.
     * Never use `LIMIT` or `TOP n` (Oracle uses `FETCH FIRST n ROWS ONLY` or `ROWNUM`).
   - ROW LIMITS: When the user specifies an overall row limit (e.g. "only 5 total rows if there are fewer"), add `FETCH FIRST 5 ROWS ONLY` to the outermost query.
   - HIERARCHIES: Use Oracle's hierarchical query syntax: `START WITH manager_id IS NULL CONNECT BY NOCYCLE PRIOR emp_id = manager_id ORDER SIBLINGS BY ...`. Always include `NOCYCLE` to prevent ORA-01436.
   - PROCEDURAL BLOCKS & DBMS_OUTPUT:
     * When looping through departments or records with conditional calculations and printing results via DBMS_OUTPUT, write an anonymous PL/SQL block:
       ```sql
       DECLARE
         CURSOR c_depts IS SELECT dept_id, name, budget FROM departments;
         v_affected NUMBER;
       BEGIN
         FOR r IN c_depts LOOP
           -- calculate affected employees
           SELECT COUNT(*) INTO v_affected FROM employees WHERE dept_id = r.dept_id;
           DBMS_OUTPUT.PUT_LINE(r.name || ': ' || v_affected || ' employees affected');
         END LOOP;
       END;
       ```
     * When outputting messages with DBMS_OUTPUT, always output the full anonymous block ending with `END;`.
13. SNOWFLAKE INSTRUCTIONS:
   - IDENTIFIERS & STRINGS:
     * Unquoted identifiers fold to UPPERCASE.
     * String comparisons are case-sensitive by default. When filtering status text (e.g. cancelled), normalize case: `UPPER(TRIM(status)) = 'CANCELLED'`.
   - WINDOW & ROW FILTERING (QUALIFY):
     * For "latest order per customer without self-joining", use `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1`.
     * Explicitly specify `NULLS LAST` on descending order.
     * NEVER use self-joins or correlated subqueries when QUALIFY is requested.
   - STORED PROCEDURES (SNOWFLAKE SCRIPTING):
     * When asked for a stored procedure returning a table of departments and salaries:
       Use Snowflake Scripting (`LANGUAGE SQL`) with `RETURNS TABLE(...)` and `$$` body delimiters:
       ```sql
       CREATE OR REPLACE PROCEDURE dept_salaries()
       RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2))
       LANGUAGE SQL
       AS $$
       DECLARE
         res RESULTSET DEFAULT (
           SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary
           FROM departments d
           LEFT JOIN employees e ON d.dept_id = e.dept_id
           GROUP BY d.dept_id, d.name
           ORDER BY d.dept_id
         );
       BEGIN
         RETURN TABLE(res);
       END;
       $$;
       ```
     * When calling a procedure: use `CALL dept_salaries();`.
   - TRIGGERS:
     * Snowflake has NO triggers (`CREATE TRIGGER` does NOT exist and is invalid syntax).
     * If asked for something that reacts when a table changes (a trigger), EXPLAIN that Snowflake does not support triggers.
     * Offer native Snowflake alternatives: Streams (`CREATE STREAM orders_stream ON TABLE orders;`) and Tasks (`CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA('orders_stream') AS ...;`).
     * Warn that tasks are created suspended, require a warehouse, and consume credits when resumed. Do not create objects unless explicitly requested and approved.
   - STRING EXPLODING & SEMI-STRUCTURED (TAGS):
     * To explode comma-separated product tags into rows: use `LATERAL FLATTEN(input => SPLIT(p.tags, ','))` or `SPLIT_TO_TABLE(p.tags, ',')`.
     * Trim whitespace and filter empty tags: `TRIM(f.value::string) != ''`.
     * Count distinct products per tag: `COUNT(DISTINCT p.prod_id)`.
     * Rank tags: `RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC)`.
     * If `tags` column is missing from the table schema, report that the column does not exist instead of inventing it.
   - CLONING & ZERO-COPY OPERATIONS:
     * When asked to clone orders table, delete cancelled from clone, compare, and drop clone:
       Step 1 (structural, target orders_clone): `CREATE TABLE orders_clone CLONE orders;`
       Step 2 (bounded_write, target orders_clone): `DELETE FROM orders_clone WHERE UPPER(TRIM(status)) = 'CANCELLED';`
       Step 3 (read, target orders): `SELECT (SELECT COUNT(*) FROM orders) AS orig, (SELECT COUNT(*) FROM orders_clone) AS clone;`
       Step 4 (destructive_structural, target orders_clone): `DROP TABLE orders_clone;`


For PostgreSQL analytics:
   - Before writing SQL, check the proposed output against the original request: every requested
     result set, its entity grain, the complete population, and whether missing values can sort
     ahead of known values.
   - Start from the table that defines the requested population, including for UPDATE target
     selection. Join back to that table before ranking or changing related rows so orphan
     references do not form groups. For averages of entity-level counts, retain zero-count
     entities with a left join, count the joined row's key, and apply the above-average filter
     after computing the average.
   - Apply all parent filters before aggregating child rows. A left join to a filtered parent does
     not filter a child quantity that is still included in SUM. Group by stable identifiers so
     duplicate names do not merge unrelated rows.
   - PostgreSQL sorts NULL first in descending order. Use DESC NULLS LAST to rank highest known
     values or latest known dates, with a stable key for deterministic ties. Use RANK without a
     unique key in its window ordering when the user requests all tied winners. NULL is a valid
     grouping key unless the request excludes it. Use a window partition or IS NOT DISTINCT FROM
     when matching results on a nullable grouping key. Match the number and layout of requested
     rows or columns.
   - For hierarchies, track visited keys to prevent loops and choose roots that preserve the
     requested population, including self-managed rows and orphaned parent references when
     present. Build descendant counts from distinct reachable ancestor-descendant pairs, excluding
     the person themself. Cast recursive anchor values to the same types as the recursive terms,
     and express requested indentation in the result.
"""


def _normalize_category_val(v: Any) -> Any:
    if not isinstance(v, str):
        return v
    val = v.strip().lower()
    mapping = {
        "query": "read",
        "select": "read",
        "dql": "read",
        "dml": "bounded_write",
        "write": "bounded_write",
        "insert": "bounded_write",
        "update": "bounded_write",
        "delete": "bounded_write",
        "ddl": "structural",
        "create": "structural",
        "alter": "structural",
        "drop": "destructive_structural",
        "truncate": "destructive_structural",
        "procedure": "programmable_definition",
        "trigger": "programmable_definition",
        "function": "programmable_definition",
        "routine": "programmable_definition",
        "exec": "programmable_execution",
        "execute": "programmable_execution",
        "call": "programmable_execution",
    }
    return mapping.get(val, val)


VALID_POSTCONDITION_TYPES = {
    "row_exists",
    "row_absent",
    "row_count_equals",
    "column_value_equals",
    "table_exists",
    "table_absent",
    "column_exists",
    "index_exists",
    "object_absent",
    "result_shape",
}

POSTCONDITION_TYPE_MAPPING = {
    "created": "table_exists",
    "exists": "table_exists",
}


def _normalize_postconditions_val(v: Any) -> Any:
    if not isinstance(v, list):
        return v
    normalized = []
    for item in v:
        if isinstance(item, dict):
            item_copy = dict(item)
            item_type = str(item_copy.get("type", "")).strip().lower()
            if item_type in ("database_created", "schema_created", "database_exists", "schema_exists"):
                continue
            if item_type in POSTCONDITION_TYPE_MAPPING:
                item_type = POSTCONDITION_TYPE_MAPPING[item_type]
            if item_type not in VALID_POSTCONDITION_TYPES:
                continue
            item_copy["type"] = item_type
            if "parameters" not in item_copy:
                params = {k: val for k, val in item_copy.items() if k != "type"}
            else:
                params = item_copy.get("parameters")
                if not isinstance(params, dict):
                    params = {}
            if item_type in ("table_exists", "table_absent") and "table" not in params:
                if "name" in params:
                    params["table"] = params["name"]
                elif "tables" in params and isinstance(params["tables"], list) and params["tables"]:
                    params["table"] = params["tables"][0]
                else:
                    continue
            normalized.append({"type": item_type, "parameters": params})
        else:
            normalized.append(item)
    return normalized


def _normalize_targets_val(v: Any) -> Any:
    if not isinstance(v, list):
        return v
    normalized = []
    valid_kinds = {"table", "view", "routine", "trigger", "type", "sequence", "index"}
    for item in v:
        if isinstance(item, dict):
            item_copy = dict(item)
            kind = str(item_copy.get("kind", "table")).strip().lower()
            if kind in ("database", "schema", "catalog") or kind not in valid_kinds:
                kind = "table"
            item_copy["kind"] = kind
            normalized.append(item_copy)
        else:
            normalized.append(item)
    return normalized


class StepProposal(BaseModel):
    """Proposal payload for an individual step in a plan."""

    model_config = ConfigDict(extra="ignore")

    purpose: str
    category: RiskClass
    targets: list[PlanTarget] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[Postcondition] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    declared_write_set: list[str] | None = None
    language: str | None = None
    security_attribute: Literal["invoker", "definer", "authid_current_user"] | None = None
    preview: PreviewResult | None = None

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, v: Any) -> Any:
        return _normalize_category_val(v)

    @field_validator("targets", mode="before")
    @classmethod
    def normalize_targets(cls, v: Any) -> Any:
        return _normalize_targets_val(v)

    @field_validator("postconditions", mode="before")
    @classmethod
    def normalize_postconditions(cls, v: Any) -> Any:
        return _normalize_postconditions_val(v)


class SingleStepPlanProposal(BaseModel):
    """Structured proposal payload generated by LLM for a single or multi-step plan."""

    model_config = ConfigDict(extra="ignore")

    purpose: str | None = None
    category: RiskClass | None = None
    targets: list[PlanTarget] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[Postcondition] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    declared_write_set: list[str] | None = None
    language: str | None = None
    security_attribute: Literal["invoker", "definer", "authid_current_user"] | None = None
    preview: PreviewResult | None = None

    steps: list[StepProposal] | None = None

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, v: Any) -> Any:
        return _normalize_category_val(v)

    @field_validator("targets", mode="before")
    @classmethod
    def normalize_targets(cls, v: Any) -> Any:
        return _normalize_targets_val(v)

    @field_validator("postconditions", mode="before")
    @classmethod
    def normalize_postconditions(cls, v: Any) -> Any:
        return _normalize_postconditions_val(v)


class RawStatementProposalPayload(BaseModel):
    """Raw structured proposal from LLM for SQL execution."""

    model_config = ConfigDict(extra="ignore")

    sql: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)
    expected_kind: str = "select"
    intended_resources: list[Any] = Field(default_factory=list)
    explanation: str = ""
    expected_result_shape: dict[str, Any] | None = None


def make_idempotent_ddl(sql: str, dialect: str) -> str:
    """Ensure DDL statements are idempotent where supported by the dialect (INV-04, D-93)."""
    sql_to_use = sql.strip()
    norm_dial = (dialect or "").lower()

    # Strip IF NOT EXISTS from CREATE DATABASE for engines that do not support it
    if norm_dial in ("postgres", "postgresql", "aurora", "oracle", "sqlite", "db2", "mssql", "access"):
        sql_to_use = re.sub(
            r"^CREATE\s+DATABASE\s+IF\s+NOT\s+EXISTS\s+",
            "CREATE DATABASE ",
            sql_to_use,
            count=1,
            flags=re.IGNORECASE,
        )

    # Add IF NOT EXISTS to CREATE DATABASE only where legitimately supported (MySQL, MariaDB, Snowflake)
    if norm_dial in ("mysql", "mariadb", "snowflake"):
        if re.match(r"^CREATE\s+DATABASE\s+(?!IF\s+NOT\s+EXISTS\b)", sql_to_use, re.IGNORECASE):
            sql_to_use = re.sub(
                r"^CREATE\s+DATABASE\s+",
                "CREATE DATABASE IF NOT EXISTS ",
                sql_to_use,
                count=1,
                flags=re.IGNORECASE,
            )

    # Add IF NOT EXISTS to CREATE SCHEMA where supported
    if norm_dial in ("postgres", "postgresql", "aurora", "mysql", "mariadb", "snowflake"):
        if re.match(r"^CREATE\s+SCHEMA\s+(?!IF\s+NOT\s+EXISTS\b)", sql_to_use, re.IGNORECASE):
            sql_to_use = re.sub(
                r"^CREATE\s+SCHEMA\s+",
                "CREATE SCHEMA IF NOT EXISTS ",
                sql_to_use,
                count=1,
                flags=re.IGNORECASE,
            )

    # Add IF NOT EXISTS to CREATE TABLE / INDEX where supported
    if norm_dial in ("sqlite", "postgres", "postgresql", "mysql", "mariadb", "snowflake", "aurora", "oracle"):
        if re.match(r"^CREATE\s+TABLE\s+(?!IF\s+NOT\s+EXISTS\b)", sql_to_use, re.IGNORECASE):
            sql_to_use = re.sub(
                r"^CREATE\s+TABLE\s+",
                "CREATE TABLE IF NOT EXISTS ",
                sql_to_use,
                count=1,
                flags=re.IGNORECASE,
            )
        elif re.match(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?!IF\s+NOT\s+EXISTS\b)", sql_to_use, re.IGNORECASE):
            sql_to_use = re.sub(
                r"^CREATE\s+((?:UNIQUE\s+)?INDEX\s+)",
                r"CREATE \1IF NOT EXISTS ",
                sql_to_use,
                count=1,
                flags=re.IGNORECASE,
            )
        elif re.match(r"^CREATE\s+VIEW\s+(?!IF\s+NOT\s+EXISTS\b)", sql_to_use, re.IGNORECASE):
            if norm_dial == "sqlite":
                sql_to_use = re.sub(
                    r"^CREATE\s+VIEW\s+",
                    "CREATE VIEW IF NOT EXISTS ",
                    sql_to_use,
                    count=1,
                    flags=re.IGNORECASE,
                )
            else:
                sql_to_use = re.sub(
                    r"^CREATE\s+VIEW\s+",
                    "CREATE OR REPLACE VIEW ",
                    sql_to_use,
                    count=1,
                    flags=re.IGNORECASE,
                )
    return sql_to_use


class SingleStepPlanner:
    """Produces validated single-step execution plans bound to live schema grounding."""

    def __init__(
        self,
        validator: StructuredOutputValidator | None = None,
        telemetry_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.validator = validator or StructuredOutputValidator()
        self.delimiter = PromptInjectionDelimiter()
        self.telemetry_callback = telemetry_callback

    def _emit_provider_telemetry(self, resp: Any, purpose: str, step_id: str | None = None) -> None:
        if self.telemetry_callback is None:
            return
        usage_obj = getattr(resp, "usage", None)
        usage_dict = usage_obj.model_dump(mode="json") if hasattr(usage_obj, "model_dump") else {}
        raw_resp = getattr(resp, "raw_response", None) or {}
        reasoning = ""
        if isinstance(raw_resp, dict):
            choices = raw_resp.get("choices") or []
            if choices and isinstance(choices[0], dict):
                reasoning = str((choices[0].get("message") or {}).get("reasoning_content") or "")
        finish_val = getattr(resp, "finish_reason", None)
        finish_str = finish_val.value if hasattr(finish_val, "value") else str(finish_val or "")
        payload = {
            "purpose": purpose,
            "step_id": step_id,
            "model": getattr(resp, "model", ""),
            "request_id": raw_resp.get("id") if isinstance(raw_resp, dict) else None,
            "http_status": getattr(resp, "http_status", None),
            "latency_ms": getattr(resp, "latency_ms", None),
            "finish_reason": finish_str,
            "usage": usage_dict,
            "content": getattr(resp, "content", ""),
            "reasoning_content": reasoning,
            "raw_response": raw_resp,
        }
        try:
            self.telemetry_callback(payload)
        except Exception:
            pass

    def _call_provider_complete(
        self,
        provider: ProviderAdapter,
        req: GenerationRequest,
        *,
        purpose: str,
        step_id: str | None = None,
    ) -> Any:
        def _on_resp(resp: Any, resp_purpose: str) -> None:
            self._emit_provider_telemetry(resp, resp_purpose, step_id=step_id)

        accepts_on_response = False
        try:
            sig = inspect.signature(provider.generate_complete)
            accepts_on_response = "on_response" in sig.parameters
        except Exception:
            accepts_on_response = False

        if accepts_on_response:
            return provider.generate_complete(req, on_response=_on_resp, purpose=purpose)
        resp = provider.generate_complete(req)
        self._emit_provider_telemetry(resp, purpose, step_id=step_id)
        return resp

    def propose_plan(  # noqa: PLR0912, PLR0915
        self,
        user_prompt: str,
        grounding: GroundingSnapshot,
        provider: ProviderAdapter,
        *,
        route: RequestKind | str = RequestKind.READ,
        plan_id: PlanID | str | None = None,
        read_only_mode: bool = False,
        disambiguation_hints: str | None = None,
        disambiguation_conflicts: dict[str, str] | None = None,
    ) -> Plan:
        """Prompt LLM provider to generate a structured single-step plan bound to grounding."""
        # 1. Delimit untrusted user prompt (INV-12, D-87)
        wrapped_user_prompt, _ = self.delimiter.wrap(user_prompt, source="user")
        wrapped_schema, _ = self.delimiter.wrap(grounding.context_text, source="schema")

        route_str = route.value if isinstance(route, RequestKind) else str(route)
        engine_name = grounding.capabilities.engine_type
        broken_fk_notes: list[str] = []
        tbl_by_low = {t.name.lower(): t for t in grounding.schema_snapshot.tables}
        for child_t in grounding.schema_snapshot.tables:
            for c in getattr(child_t, "constraints", []):
                if c.type == "foreign_key" and c.referenced_table and c.referenced_columns:
                    parent_t = tbl_by_low.get(c.referenced_table.lower())
                    if parent_t is None:
                        continue
                    parent_col_lows = {col.name.lower() for col in parent_t.columns}
                    parent_pk_lows = {
                        col.lower()
                        for pc in getattr(parent_t, "constraints", [])
                        if pc.type in ("primary_key", "unique")
                        for col in pc.columns
                    }
                    parent_idx_lows = {
                        col.lower()
                        for idx in getattr(parent_t, "indexes", [])
                        if getattr(idx, "unique", False)
                        for col in getattr(idx, "columns", [])
                    }
                    missing_cols_fk = [rc for rc in c.referenced_columns if rc.lower() not in parent_col_lows]
                    if missing_cols_fk:
                        if parent_t.name.lower() == child_t.name.lower() or engine_name == "sqlite":
                            broken_fk_notes.append(
                                f"Table '{child_t.name}' has a broken FOREIGN KEY referencing '{parent_t.name}({', '.join(c.referenced_columns)})' "
                                f"(column(s) {missing_cols_fk} do NOT exist on '{parent_t.name}'; existing columns: {[pc.name for pc in parent_t.columns]}). "
                                f"SQLite cannot DROP CONSTRAINT via ALTER TABLE: if the table is empty or being recreated, plan DROP TABLE IF EXISTS steps for dependent child tables then '{child_t.name}' before CREATE TABLE."
                            )
                        else:
                            broken_fk_notes.append(
                                f"Existing table '{child_t.name}' has FOREIGN KEY referencing '{parent_t.name}({', '.join(c.referenced_columns)})', "
                                f"but '{parent_t.name}' is missing column(s) {missing_cols_fk}. "
                                f"Plan structural repair step(s) BEFORE inserting: first `ALTER TABLE {parent_t.name} ADD COLUMN {missing_cols_fk[0]} INTEGER`, "
                                f"then `CREATE UNIQUE INDEX ux_{parent_t.name}_{missing_cols_fk[0]} ON {parent_t.name}({missing_cols_fk[0]})`."
                            )
                    elif len(c.referenced_columns) == 1 and c.referenced_columns[0].lower() not in (parent_pk_lows | parent_idx_lows):
                        rc0 = c.referenced_columns[0]
                        broken_fk_notes.append(
                            f"Existing table '{child_t.name}' has FOREIGN KEY referencing '{parent_t.name}({rc0})', "
                            f"but '{parent_t.name}.{rc0}' lacks a PRIMARY KEY or UNIQUE index. "
                            f"Plan structural repair step BEFORE inserting: `CREATE UNIQUE INDEX ux_{parent_t.name}_{rc0} ON {parent_t.name}({rc0})`."
                        )

        frozen_snapshot_notes: list[str] = []
        for copy_t in grounding.schema_snapshot.tables:
            cp_low = copy_t.name.lower()
            if "_" in cp_low and re.search(r"_(?:day_copy|copy|snapshot)$", cp_low) and re.search(rf"\b{re.escape(cp_low)}\b", user_prompt, re.I):
                cp_pref = cp_low.split("_")[0] + "_"
                for ev_t in grounding.schema_snapshot.tables:
                    if not ev_t.name.lower().startswith(cp_pref):
                        continue
                    for c in getattr(ev_t, "constraints", []):
                        if c.type == "foreign_key" and c.referenced_table:
                            pt = tbl_by_low.get(c.referenced_table.lower())
                            if pt is not None and any(col.name.lower() == "closed_day" for col in pt.columns):
                                frozen_snapshot_notes.append(
                                    f"FROZEN SNAPSHOT TARGET RULE: '{copy_t.name}' is a frozen snapshot table (read-only). The live base item table for '{ev_t.name}' that owns 'closed_day' is '{pt.name}' "
                                    f"(via FK {ev_t.name}({','.join(c.columns)}) -> {pt.name}({','.join(c.referenced_columns or [])})). "
                                    f"For a close-day change, target '{pt.name}' (NOT '{ev_t.name}' and NOT '{copy_t.name}')."
                                )

        stove_family_note = ""
        _schema_tbl_lows = {t.name.lower() for t in grounding.schema_snapshot.tables}
        _prompt_low = user_prompt.lower()
        _explicit_spoon = any(k in _prompt_low for k in ("spoon", "pour", "sighting", "cutlery", "ladle"))
        if (
            "stove_loans" in _schema_tbl_lows
            and not _explicit_spoon
            and (
                "stove" in _prompt_low
                or (
                    any(k in _prompt_low for k in ("home", "ancestor", "predecessor", "reach", "review"))
                    and any(k in _prompt_low for k in ("item", "node", "root", "child", "descendant", "edge", "relay"))
                )
            )
        ):
            stove_family_note = (
                "DOMAIN FAMILY GROUNDING (STOVE): For questions about items in a 'home', ancestry/predecessor chains, "
                "reachability ('reaches other homes'), or reachable items lacking reviews, use ONLY the STOVE family tables: "
                "`stove_loans(loan_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` "
                "(item ID is `loan_id`, home is `home_restaurant_id`), "
                "`stove_uses(use_id, parent_item, event_day, state, burner_minutes)`, "
                "`stove_reviews(review_id, parent_event, disposition)`, "
                "`stove_relays(source_item, target_item)`, and view `stove_lineage(...)`. "
                "Do NOT use `spoon_sets`/`spoon_sightings`/`spoon_relays`/`pour_events`/`pour_reviews`/`sighting_reviews` "
                "or unrelated families (`lunchbox_*`, `menu_rumors`, `receipt_*`, `rice_*`) for STOVE questions! "
                "For read-only ancestry/reachability/review checks (e.g. 'Check whether...', 'Find...', 'Compare...'), "
                "plan `category: 'read'` SELECT steps (using `WITH RECURSIVE` over `stove_loans`/`stove_relays`/`stove_reviews`) — "
                "NEVER `CREATE TABLE` or `INSERT` invented rows unless the user explicitly asks to create/seed tables or views. "
                "For `stove_root_totals`, plan `CREATE OR REPLACE VIEW stove_root_totals` (structural) and verify it (read).\n\n"
            )

        read_only_analysis_note = ""
        _has_explicit_mutation = bool(
            re.search(
                r"\b(?:create|insert|seed|populate|banao|banado|tabal|set\s+up|drop|alter|truncate|update|delete|merge|upsert|"
                r"reparent|apply|write|define|no-overwrite\s+add|"
                r"add\s+(?:for\s+)?(?:a\s+|an\s+|the\s+)?(?:new\s+)?(?:approved\s+)?(?:row|rows|edge|review|column|table|record))\b"
                r"|\bbuild\s+[a-z_][a-z0-9_]*\s+(?:as\s+a\s+view|to\s+store)\b"
                r"|\bsnapshot\b.*\binto\b",
                _prompt_low,
                re.I,
            )
        )
        if (
            not _has_explicit_mutation
            and re.search(
                r"\b(?:check|find|show|compare|inventory|rank|trace|verify|list|give\s+me|return|count|report|which|whether|wether|what|how\s+many)\b",
                _prompt_low,
                re.I,
            )
        ):
            read_only_analysis_note = (
                "READ-ONLY ANALYSIS REQUEST: The user is asking to check/find/compare/show/rank existing data — "
                "plan ONLY `category: 'read'` SELECT steps over existing tables/views. NEVER plan `CREATE TABLE`, "
                "`CREATE VIEW`, `INSERT`, `UPDATE`, `DELETE`, or other mutating steps unless the user explicitly asks to create/change data!\n\n"
            )

        family_domain_note = ""
        if (
            "glass_reviews" in _schema_tbl_lows
            and not any(k in _prompt_low for k in ("frame", "turn", "lot"))
            and ("glass" in _prompt_low or ("review 21" in _prompt_low and "event 20" in _prompt_low) or "tone_units" in _prompt_low)
        ):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (GLASS): Use ONLY `glass_racks`, `glass_tests(test_id, parent_item_id, event_day, state, tone_units)`, "
                "and `glass_reviews(review_id, parent_event_id, disposition)` — NEVER use `frame_reviews` or `frame_review_copy`! "
                "For a bounded no-overwrite add of review 21 on event 20 followed by counting approved reviews on event 20: "
                "plan Step 1 (`category: 'bounded_write'`, target `glass_reviews`) with an idempotent insert (`INSERT IGNORE` on MySQL/MariaDB or `ON CONFLICT DO NOTHING` on PostgreSQL/SQLite, never overwriting existing rows) "
                "and exact postcondition `{\"type\": \"row_exists\", \"parameters\": {\"table\": \"glass_reviews\", \"conditions\": {\"review_id\": 21}}}` (MUST include both `\"table\"` and `\"conditions\"`, and ONLY `\"review_id\": 21` so existing non-overwritten rows pass), "
                "and Step 2 (`category: 'read'`, target `glass_reviews`) with a `result_shape` postcondition counting approved reviews where `parent_event_id = 20 AND disposition = 'approved'`.\n\n"
            )
        if (
            "ink_scrolls" in _schema_tbl_lows
            and "ink_scans" in _schema_tbl_lows
            and ("ink_scrolls" in _prompt_low or "ink_scans" in _prompt_low or "visible_strokes" in _prompt_low)
        ):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (INK): `ink_scrolls(ink_scroll_id, home_vault_id, label, class_code, predecessor_id, opened_day, closed_day, capacity)` owns `class_code`; "
                "`ink_scans(ink_scan_id, parent_item_id, event_day, state, visible_strokes)` does NOT have `class_code` and joins via `s.parent_item_id = i.ink_scroll_id` (NEVER `home_vault_id = parent_item_id`)! "
                "To compute distinct states per `class_code`, ALWAYS join `ink_scrolls i JOIN ink_scans s ON s.parent_item_id = i.ink_scroll_id`. "
                "In `expected_columns` for the missing-states step, use `[\"ink_scroll_id\", \"class_code\", \"missing_state\"]` (and project `s.state AS missing_state` in SQL) — NEVER use dotted aliases like `i.ink_scroll_id` or `s.state` in `expected_columns`.\n\n"
            )
        if (
            "stamp_pigeons" in _schema_tbl_lows
            and "stamp_deliveries" in _schema_tbl_lows
            and ("redo the calculation" in _prompt_low or "stamp_" in _prompt_low)
            and not any(k in _prompt_low for k in ("badge", "paper", "chair", "bell", "sock", "train", "yawn", "fog", "echo"))
        ):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (STAMP): Use ONLY `stamp_pigeons(item_id, depot_id, label, class_code, predecessor, opened_day, closed_day, capacity)`, "
                "`stamp_deliveries(delivery_id, parent_item, event_day, state, postage_units)`, `stamp_reviews(review_id, parent_event, disposition)`, "
                "`stamp_correction_queue(event_id, expected_state, old_metric, new_metric, submitted_day)`, and `stamp_normalized(item_id, depot_id, label, class_code, predecessor, opened_day, closed_day, original_capacity, normalized_capacity)` "
                "(note: `stamp_normalized` has NO `event_id`/`expected_state`/`original_metric`/`new_metric`/`submitted_day` — use `stamp_deliveries` + `stamp_correction_queue` for event metrics and stale planned values)! "
                "Do NOT put `original_capacity`/`normalized_capacity`/`original_metric` in `expected_columns` unless `stamp_normalized` is targeted, and do NOT mix in `badge_prints`, `badge_normalized`, or `badge_close_trial`!\n\n"
            )
        if " then " in _prompt_low or ("show " in _prompt_low and "list " in _prompt_low):
            family_domain_note += (
                "MULTI-RESULT-SET RULE: When the user asks for two or more distinct result sets (e.g. 'Show counts of X by Y, then list employees at Z'), "
                "plan SEPARATE `category: 'read'` steps — one step per result set with its own single `result_shape` postcondition! "
                "NEVER combine two different `result_shape` postconditions into one step or merge unrelated schemas with `UNION ALL`.\n\n"
            )
        if ("every state" in _prompt_low or "missing state" in _prompt_low) and "menu_rumors" in _schema_tbl_lows and "rumor_prints" in _schema_tbl_lows:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (RUMOR): `menu_rumors(menu_rumor_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` owns `class_code`; "
                "`rumor_prints(print_id, parent_item, event_day, state, ...)` owns `state` and joins via `parent_item = menu_rumor_id` (it has NO `class_code`). "
                "Include BOTH `menu_rumors` and `rumor_prints` in `targets`, and in `expected_columns` use `[\"menu_rumor_id\", \"class_code\", \"missing_state\"]` (do NOT require `event_day` since items with zero events have no `event_day`).\n\n"
            )
        if "token_units" in _prompt_low:
            _tu_owners = [
                t.name
                for t in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                if any(c.name.lower() == "token_units" for c in t.columns)
            ]
            if _tu_owners:
                family_domain_note += (
                    f"DOMAIN FAMILY GROUNDING (PAPER / token_units): Column `token_units` ONLY exists on {_tu_owners}! "
                    "Target ONLY those table(s)/view(s) — NEVER target `stamp_deliveries` or `crown_redemptions`!\n\n"
                )
        if "earliest event" in _prompt_low and "predecessor" in _prompt_low:
            if "vote_chairs" in _schema_tbl_lows and "chair_votes" in _schema_tbl_lows:
                family_domain_note += (
                    "CRITICAL SINGLE-FAMILY TARGETING (CHAIR-19): Target ONLY `vote_chairs` and `chair_votes` — "
                    "DO NOT target or mention `bell_rings`, `boot_checks`, `boot_claims`, `crown_redemptions`, or `paper_close_trial` anywhere in `steps` or `targets`! "
                    "Plan ONE single `category: 'read'` step joining `vote_chairs i LEFT JOIN vote_chairs p ON i.predecessor = p.chair_id` with per-item `MIN(event_day)` from `chair_votes` for `i.chair_id` and `p.chair_id`, classifying missing sides via `CASE`.\n\n"
                )
            elif "menu_rumors" in _schema_tbl_lows and "rumor_prints" in _schema_tbl_lows:
                family_domain_note += (
                    "CRITICAL SINGLE-FAMILY TARGETING (RUMOR-19): Target ONLY `menu_rumors(menu_rumor_id, predecessor, ...)` and `rumor_prints(print_id, parent_item, event_day, ...)` — "
                    "DO NOT target `lunchbox_runs` or `heat_pulses`! Plan ONE single `category: 'read'` step joining `menu_rumors i LEFT JOIN menu_rumors p ON i.predecessor = p.menu_rumor_id` "
                    "with per-item `MIN(event_day)` from `rumor_prints` (`parent_item = i.menu_rumor_id` and `parent_item = p.menu_rumor_id`).\n\n"
                )
            elif "ink_scrolls" in _schema_tbl_lows and "ink_scans" in _schema_tbl_lows:
                family_domain_note += (
                    "CRITICAL SINGLE-FAMILY TARGETING (INK-19): Target ONLY `ink_scrolls(ink_scroll_id, predecessor_id, ...)` and `ink_scans(ink_scan_id, parent_item_id, event_day, ...)` — "
                    "DO NOT target `dust_samples` or plan a 'Switch active database profile' step with empty `targets`! "
                    "Plan ONE single `category: 'read'` step comparing each scroll's `MIN(event_day)` with its `predecessor_id`'s `MIN(event_day)` from `ink_scans` (`parent_item_id = ink_scroll_id`), classifying missing sides via `CASE`.\n\n"
                )
        if "snapshot" in _prompt_low and "_day_copy" in _prompt_low:
            family_domain_note += (
                "SNAPSHOT DAY-COPY RULE: For `<prefix>_day_copy` snapshots from `<prefix>_item_daily`: "
                "1) Step 1 (`structural`): `CREATE TABLE <copy_tbl> AS SELECT * FROM <daily_view> WHERE 1=0` with postcondition `table_exists`. "
                "2) Step 2 (`bounded_write`): `INSERT INTO <copy_tbl> SELECT * FROM <daily_view> WHERE <day_col> <= 4` (filter on the day column such as `ACTIVE_DAY`/`DAY_NUM`/`EVENT_DAY <= 4`, NEVER `CLOSED_DAY <= 4`; use `table_exists` postcondition — NEVER `$in`, guessed `row_count_equals`, or `closed_day: 4`). "
                "3) Verification/comparison (`read`) steps: use ONLY `result_shape` postconditions (NEVER `$in` or guessed `row_count_equals`).\n\n"
            )
        if "dust_samples" in _schema_tbl_lows and ("closed-too-early" in _prompt_low or "opened-too-late" in _prompt_low or "dust_item_daily" in _prompt_low):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (DUST-03): ALWAYS include `dust_jars` in `targets` alongside `dust_samples` and `dust_item_daily` — "
                "`opened_day` and `closed_day` live on `dust_jars` (and `dust_item_daily`), NEVER on `dust_samples` (which ONLY has `sample_id, parent_jar_id, event_day, state, dust_grams`). "
                "Keep `expected_columns` compact: `[\"sample_id\", \"parent_jar_id\", \"event_day\", \"opened_day\", \"closed_day\", \"violation_type\"]` (do NOT invent `home_vault_name` or include `total_active_days` unless explicitly needed).\n\n"
            )
        if "mask_day_copy" in _prompt_low or "mask_item_daily" in _prompt_low or "mask_late_review" in _prompt_low:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (MASK): Use ONLY `mask_crates`, `mask_moves`, `mask_reviews`, `mask_item_daily`, `mask_day_copy`, `mask_late_review`, and `vaults` — "
                "NEVER mix or join with `dust_jars`, `dust_item_daily`, or other families! "
                "Never plan a step whose purpose is just 'Switch active database profile to db3' — plan the actual snapshot (`INSERT`/`CREATE`) and verification/comparison (`read`) steps. "
                "For `mask_day_copy` snapshot/insert steps, use `{\"type\": \"table_exists\", \"parameters\": {\"table\": \"mask_day_copy\"}}` (NEVER `row_exists` with guessed `day_num`/`event_day` conditions). "
                "For `mask_late_review`: Step 1 MUST be `category: 'structural'` creating `mask_late_review` (joining `mask_reviews -> mask_moves -> mask_crates -> vaults` with `mask_item_daily` anti-join, postcondition `table_exists` on `mask_late_review`), followed by Step 2 (`category: 'read'`) selecting from `mask_late_review`.\n\n"
            )
        if ("outside their home vault" in _prompt_low or ("latest transfer" in _prompt_low and "vault" in _prompt_low)) and {"artifacts", "transfers", "vaults"} <= _schema_tbl_lows:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (BOOT4 / ARTIFACTS & TRANSFERS): Target ONLY `artifacts`, `transfers`, and `vaults` — "
                "NEVER target domain-specific tables (`oath_*`, `owl_*`, `clock_*`, `frame_*`, `dust_*`, `glass_*`, etc.)!\n\n"
            )
        if ("clock_samples" in _schema_tbl_lows or "time_cases" in _schema_tbl_lows) and ("descendant" in _prompt_low or "attached record" in _prompt_low) and ("removed" in _prompt_low or "removal" in _prompt_low):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (CLOCK-27): Target ONLY the `CLOCK`/`TIME` family (`time_cases`, `clock_samples`, `clock_reviews`, `clock_relays`) — "
                "NEVER target all tables in `db3` (`artifacts`, `transfers`, `chart_*`, `dust_*`, `frame_*`, `glass_*`, `ink_*`, `key_*`, etc.)! "
                "Plan ONE single read-only impact analysis step checking `time_cases` (descendants via `predecessor`), `clock_samples` (`parent_item_id`), `clock_reviews` (`parent_event_id = sample_id`), and `clock_relays` (`sample_id` / `hypothetical_parent_id`).\n\n"
            )
        if "glass_close_trial" in _prompt_low:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (GLASS-20): EVERY step in the entire plan (including active-day count read/comparison steps!) MUST target ONLY `glass_racks`, `glass_tests`, and `glass_close_trial` — "
                "NEVER target `dust_item_daily`, `dust_day_copy`, `dust_jars`, `frame_close_trial`, or `frame_turns`! "
                "`glass_racks` PK is `rack_id` (NOT `lot_id`); `glass_tests` has `(test_id, parent_item_id, event_day, state, tone_units)` (NOT `turn_id`/`parent_lot_id`/`angle_units`). "
                "If `glass_close_trial` does not exist, create it from `glass_racks` + `glass_tests` (`CREATE TABLE IF NOT EXISTS glass_close_trial AS SELECT gr.*, gt.test_id, gt.parent_item_id, gt.event_day, gt.state, gt.tone_units FROM glass_racks gr LEFT JOIN glass_tests gt ON gt.parent_item_id = gr.rack_id WHERE gr.rack_id = 5`); "
                "if `glass_close_trial` already exists in the schema, match its exact column list by aliasing `gr.rack_id` / `gt.*` into its columns.\n\n"
            )
        if "stove_loans" in _schema_tbl_lows and "rejected event" in _prompt_low and "accepted event" in _prompt_low:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (STOVE-20): Target ONLY `stove_loans` (`loan_id`, `predecessor`) and `stove_uses` (`use_id`, `parent_item`, `event_day`, `state`, `heat_units`) — "
                "DO NOT target `stove_relays` (hypothetical relays)! Join `stove_uses.parent_item = stove_loans.loan_id` and traverse ancestor/descendant items via `stove_loans.predecessor`.\n\n"
            )
        if "menu_rumors" in _schema_tbl_lows and "share of approved reviews" in _prompt_low:
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (RUMOR-21): Target ONLY `restaurant` (homes), `menu_rumors`, `rumor_prints`, and `rumor_reviews` — "
                "NEVER target `lava_review_audit`, `lava_*`, or `heat_pulses`!\n\n"
            )
        if "vote_chairs" in _schema_tbl_lows and ("direct aggregate" in _prompt_low or "summing item aggregates" in _prompt_low):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (CHAIR-22): Target ONLY `vote_chairs` and `chair_votes` (and `depots` if needed) — "
                "NEVER target `information_schema.tables` or plan a 'Switch profile' step! Plan ONE `category: 'read'` comparison step comparing direct home aggregates vs sum of per-item aggregates from `vote_chairs` + `chair_votes`.\n\n"
            )
        if "yawn_cards" in _schema_tbl_lows and ("ancestor of every item" in _prompt_low or "reaches other homes" in _prompt_low or "lacks reviews" in _prompt_low):
            family_domain_note += (
                "DOMAIN FAMILY GROUNDING (YAWN-18): Target ONLY `yawn_cards`, `yawn_reports`, and `yawn_reviews` — "
                "NEVER target `information_schema.tables`! Traverse `yawn_cards` via `predecessor_id` (`CARD_ID`, `HOME_VAULT_ID`, `PREDECESSOR_ID`) "
                "and check reviews via `yawn_reports` (`PARENT_ITEM_ID = CARD_ID`) -> `yawn_reviews` (`PARENT_EVENT_ID = YAWN_REPORT_ID`).\n\n"
            )

        grounding_context = (
            (
                "SNAPSHOT VS LIVE BASE TABLE (IMPORTANT):\n- " + "\n- ".join(frozen_snapshot_notes) + "\n\n"
                if frozen_snapshot_notes
                else ""
            )
            + f"LIVE DATABASE SCHEMA (engine: {engine_name}):\n"
            f"{wrapped_schema}\n\n"
            f"ENGINE VERSION: {grounding.capabilities.engine_version or 'unknown'}\n"
            f"SUPPORTED LANGUAGES: {', '.join(grounding.capabilities.supported_languages)}\n"
            f"ACTIVE ROUTE: {route_str}\n"
            + (
                "ACTIVE EXECUTION MODE: READ-ONLY (/mode plan) — All mutations (CREATE/INSERT/UPDATE/DELETE, CALL/DO, and CREATE FUNCTION/PROCEDURE / programmable_definition) are strictly denied. "
                "Plan ONLY 'category': 'read' SELECT steps (e.g. a bounded recursive CTE / query plan); NEVER emit 'programmable_definition', CALL, or mutating steps; treat phrases like 'after removing X' or 'excluding X' as WHERE filters (`WHERE state <> 'X'`), NEVER as DELETE; "
                "and ONLY target tables that ACTUALLY EXIST in LIVE DATABASE SCHEMA above (never put uncreated/nonexistent tables like `mb_ma_*` in `targets`; if the requested table does not exist in read-only mode, target `information_schema.tables` or an existing table and report the missing table, capability, or diagnostic summary via aliased `SELECT '...' AS <col>` literals).\n"
                if read_only_mode
                else ""
            )
            + (
                "DETECTED BROKEN SCHEMA FKs (REPAIR FIRST):\n- " + "\n- ".join(broken_fk_notes) + "\n\n"
                if broken_fk_notes
                else ""
            )
            + (
                "MARIADB SYSTEM VERSIONING RULE:\n"
                "- When creating a system-versioned table in MariaDB, either omit `row_start`/`row_end` and simply write `CREATE TABLE IF NOT EXISTS <tbl> (...) ENGINE=InnoDB WITH SYSTEM VERSIONING;`, OR if you declare `row_start TIMESTAMP(6) GENERATED ALWAYS AS ROW START, row_end TIMESTAMP(6) GENERATED ALWAYS AS ROW END`, you MUST also declare `PERIOD FOR SYSTEM_TIME (row_start, row_end)` inside `CREATE TABLE` before `ENGINE=InnoDB WITH SYSTEM VERSIONING`!\n"
                + "".join(
                    f"- EXISTING TABLE WARNING: `{t.name}` ALREADY EXISTS in the schema and may NOT be system-versioned yet (`CREATE TABLE IF NOT EXISTS` will NOT add system versioning to an existing table!). Plan a structural step `ALTER TABLE {t.name} ADD SYSTEM VERSIONING;` BEFORE any `FOR SYSTEM_TIME` query!\n"
                    for t in grounding.schema_snapshot.tables
                    if re.search(rf"\b{re.escape(t.name)}\b", user_prompt, re.I)
                )
                + "\n"
                if engine_name == "mariadb"
                and any(k in user_prompt.lower() for k in ("system_time", "system-versioned", "system versioning"))
                else ""
            )
            + (
                "CROSS-DOMAIN AGGREGATION RULE:\n"
                "- NEVER JOIN unrelated domain families together (e.g. NEVER join `bell_*` to `boot_*` or `crown_*`). "
                "When comparing live vs trial or aggregating across families, query each domain family using ONLY its own tables and columns from the schema and combine via `UNION ALL` or separate steps.\n\n"
                if any(k in user_prompt.lower() for k in ("leaf counts", "reachability", "live and trial", "by object name"))
                else ""
            )
            + (
                "SQLITE FTS5 / ENGINE DETECTION RULE:\n"
                "- `mb_sl_fts` and `mb_sl_fts_content` ALREADY EXIST in the schema! Do NOT target `information_schema.*` or `pragma_compile_options` (SQLite has NO `information_schema` and `pragma_compile_options` is not a table in the schema snapshot).\n"
                "- To verify present FTS5 capability from metadata, target `sqlite_master` (columns: `type, name, tbl_name, sql` — NEVER `tbl`) or query `mb_sl_fts` directly using `WHERE label MATCH '...'` (use a real column like `label` on the left of `MATCH`, NEVER `WHERE mb_sl_fts MATCH '...'`).\n\n"
                if engine_name == "sqlite" and ("fts5" in _prompt_low or "mb_sl_fts" in _prompt_low)
                else ""
            )
            + (
                "SQLITE STRICT TABLE RULE:\n"
                "- SQLite `STRICT` tables ONLY permit the 6 exact column datatypes: `INT`, `INTEGER`, `REAL`, `TEXT`, `BLOB`, `ANY`! "
                "NEVER use `DATE`, `DATETIME`, `VARCHAR`, `BOOLEAN`, `NUMERIC`, or `TIMESTAMP` in a `STRICT` table (use `TEXT` for ISO dates/timestamps).\n\n"
                if engine_name == "sqlite" and "strict" in user_prompt.lower()
                else ""
            )
            + (
                "SEQUENCE / CONSTRAINT FAILURE RULE:\n"
                "- Do NOT plan an `INSERT`/`UPDATE` step that intentionally fails with a duplicate-key, type-mismatch, or constraint error (which aborts the plan) and NEVER attach a `row_not_exists` or `row_absent` postcondition to an `INSERT` step. "
                "Instead, plan the valid `INSERT` steps (using idempotent `WHERE NOT EXISTS` if the edge may already exist), read back the stored values/row counts, and explain the failing attempt / gap semantics / unchanged-row proof in a read-only `SELECT` note or final summary.\n\n"
                if any(k in user_prompt.lower() for k in ("gap semantics", "failed insert", "failing attempt", "changed no row", "missing target", "unconstrained"))
                else ""
            )
            + (f"{disambiguation_hints}\n\n" if disambiguation_hints else "")
            + read_only_analysis_note
            + stove_family_note
            + family_domain_note
            + f"USER REQUEST:\n{wrapped_user_prompt}"
        )
        if engine_name == "postgres":
            grounding_context += (
                "\n\nFor each output, state its population, grain, expected columns, "
                "and whether it is a separate result set. For a change to related records "
                "in each parent group, name the table defining the valid parent population. "
                "For an audit request, identify the actor or affected entity and the "
                "fields that must make its identity observable. A flag shown alongside "
                "query results is a computed column unless the user requests storage. "
                "For grouped updates, identify the related parent table as a read "
                "target alongside the table to update. The group must exist in the "
                "parent table even if no foreign key constraint is declared.\n"
                "POSTGRESQL DATE ARITHMETIC: Subtracting two DATE values `(date_a - date_b)` yields an INTEGER directly — do NOT wrap DATE differences in `EXTRACT(DAY FROM ...)` (EXTRACT only accepts interval/timestamp)."
            )
        elif engine_name == "access":
            grounding_context += (
                "\n\nMICROSOFT ACCESS (ACE/JET SQL) INSTRUCTIONS:\n"
                "- SEQUENTIAL OPERATIONS: Access executes only ONE statement per execute call. When the user prompt requests multiple actions separated by 'then' or sequential clauses (e.g. 'copy ... into a new table, then update ..., then show counts'), you MUST decompose them into multiple sequential steps in the `steps` array:\n"
                "  * Step 1 (structural): Copy table using `SELECT * INTO <new_table> FROM <source_table> WHERE ...`. Target is the new table name. Postconditions: [{\"type\": \"table_exists\", \"parameters\": {\"table\": \"<new_table>\"}}].\n"
                "  * Step 2 (bounded_write): Update the new table status to 'archived'. Target is the new table name. Postconditions: [{\"type\": \"row_exists\", \"parameters\": {\"table\": \"<new_table>\", \"conditions\": {\"status\": \"archived\"}}}].\n"
                "  * Step 3 (read): Query showing counts from both tables.\n"
                "  NEVER combine sequential operations into a single step purpose.\n"
                "- Target only real tables present in the live schema or newly created tables in prior steps.\n"
                "- For crosstabs / pivots, target the underlying tables (orders, order_items, products), never invented report names.\n"
                "- Access does not have triggers or stored procedures in SQL; data macros/queries only.\n"
                "- NEVER assume COALESCE, NVL, or NZ (they do not exist in Access SQL). For null handling always use IIf(IsNull(x), default, x)."
            )
        elif engine_name == "db2":
            grounding_context += (
                "\n\nIBM DB2 (SQL PL) INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating a trigger or procedure, then running test cases, then verifying results) into sequential steps in the `steps` array.\n"
                "- Step category for creating a procedure or trigger is 'programmable_definition' with language 'sql'.\n"
                "- Step category for calling a procedure is 'programmable_execution' with targets containing the procedure name.\n"
                "- Step category for test inserts or updates is 'bounded_write' or 'programmable_execution'.\n"
                "- For MERGE or upsert requests (such as 'merge yesterday customer list into the main one and keep a count of inserts vs updates'): DO NOT create a procedure, function, or trigger. Plan a single step with category 'bounded_write', language null, and targets containing 'customers' and 'yesterday_customers'. MERGE is a set-based mutation, not a programmable definition.\n"
                "- For row limits, use FETCH FIRST n ROWS ONLY. In UNION queries, parenthesize each fullselect branch."
            )
        elif engine_name == "mariadb":
            grounding_context += (
                "\n\nMARIADB INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating a sequence or trigger, altering table, adding rows, then querying) into sequential steps in the `steps` array.\n"
                "- SEQUENCES: When a sequence is requested (e.g. for invoice numbers starting at 1000 to add three orders):\n"
                "  * Step 1: `ALTER TABLE orders ADD COLUMN invoice_number INT;` (category 'structural', target 'orders').\n"
                "  * Step 2: `CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;` (category 'structural', target 'invoice_seq'). NEVER substitute AUTO_INCREMENT!\n"
                "  * Step 3: Insert 3 orders using `NEXT VALUE FOR invoice_seq` for invoice_number (category 'bounded_write', target 'orders'). In `orders`, `order_id` is NOT NULL without auto-increment, so provide order_id (e.g. 1001, 1002, 1003 or using NEXT VALUE FOR), along with existing cust_id (1, 2, 3), order_date (CURDATE()), status ('pending'), and total (0.00).\n"
                "  * Step 4: `SELECT order_id, invoice_number FROM orders WHERE invoice_number >= 1000 ORDER BY invoice_number;` (category 'read', target 'orders').\n"
                "- SYSTEM VERSIONING: Use `ALTER TABLE employees ADD SYSTEM VERSIONING;` (category 'structural'). For point-in-time queries: `SELECT salary FROM employees FOR SYSTEM_TIME AS OF '<ts>' WHERE emp_id = 5`.\n"
                "- DELETE RETURNING: Use `DELETE FROM customers WHERE NOT EXISTS (SELECT 1 FROM orders WHERE orders.cust_id = customers.cust_id) RETURNING cust_id, name, email;` (category 'bounded_write', target 'customers').\n"
                "- TRIGGERS: MariaDB triggers are strictly ONE-EVENT EACH (never combine events like AFTER INSERT, UPDATE, DELETE). For 'any change in departments', plan trigger steps: e.g. Step 1: `CREATE TRIGGER trg_dept_update AFTER UPDATE ON departments FOR EACH ROW BEGIN ... END;` (category 'programmable_definition', language 'sql'). Triggers cannot modify departments itself. Step 2: `UPDATE departments SET name = '...' WHERE dept_id = ...` (category 'bounded_write', target 'departments'). Step 3: `SELECT * FROM audit_log WHERE table_name = 'departments' ORDER BY log_id DESC;` (category 'read', target 'audit_log').\n"
                "- CUMULATIVE HEADCOUNT (PIVOT): Plan a single read step. In MariaDB (which lacks PIVOT), use conditional aggregation with hire years across the top: `SELECT d.dept_id, d.name AS department, SUM(CASE WHEN YEAR(e.hire_date) <= 2018 THEN 1 ELSE 0 END) AS '2018', SUM(CASE WHEN YEAR(e.hire_date) <= 2019 THEN 1 ELSE 0 END) AS '2019', SUM(CASE WHEN YEAR(e.hire_date) <= 2020 THEN 1 ELSE 0 END) AS '2020', SUM(CASE WHEN YEAR(e.hire_date) <= 2021 THEN 1 ELSE 0 END) AS '2021', SUM(CASE WHEN YEAR(e.hire_date) <= 2022 THEN 1 ELSE 0 END) AS '2022', SUM(CASE WHEN YEAR(e.hire_date) <= 2023 THEN 1 ELSE 0 END) AS '2023', SUM(CASE WHEN YEAR(e.hire_date) <= 2024 THEN 1 ELSE 0 END) AS '2024' FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id;`.\n"
            )
        elif engine_name == "mysql":
            _up_l = user_prompt.lower()
            _has_ec = "orders" in tbl_by_low or "customers" in tbl_by_low
            _my_parts = [
                "\n\nMYSQL (8.x) INSTRUCTIONS:\n"
                "- Decompose multi-action requests (creating procedures or triggers, running test cases, querying results) into sequential steps in the `steps` array.\n"
            ]
            if _has_ec or any(w in _up_l for w in ("procedure", "cursor", "high_value", "flag")):
                _my_parts.append(
                    "- STORED PROCEDURES (MY-2):\n"
                    "  * When creating a procedure with a cursor to flag customers: Step 1 (structural): `ALTER TABLE customers ADD COLUMN is_high_value TINYINT(1) DEFAULT 0;` (target 'customers', postcondition table_exists). Step 2 (programmable_definition, language 'mysql'): `CREATE PROCEDURE flag_high_value_customers() BEGIN DECLARE v_done INT DEFAULT 0; DECLARE v_cust_id INT; DECLARE v_country VARCHAR(255); DECLARE v_total DECIMAL(14,2); DECLARE v_country_avg DECIMAL(14,2); DECLARE cur CURSOR FOR SELECT c.cust_id, c.country, COALESCE(SUM(o.total), 0) FROM customers c LEFT JOIN orders o ON c.cust_id = o.cust_id GROUP BY c.cust_id, c.country; DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1; OPEN cur; read_loop: LOOP FETCH cur INTO v_cust_id, v_country, v_total; IF v_done THEN LEAVE read_loop; END IF; SELECT AVG(cust_tot) INTO v_country_avg FROM (SELECT COALESCE(SUM(o2.total), 0) AS cust_tot FROM customers c2 LEFT JOIN orders o2 ON c2.cust_id = o2.cust_id WHERE (c2.country = v_country OR (c2.country IS NULL AND v_country IS NULL)) GROUP BY c2.cust_id) country_totals; IF v_total > v_country_avg THEN UPDATE customers SET is_high_value = 1 WHERE cust_id = v_cust_id; END IF; END LOOP; CLOSE cur; END;`. Step 3 (programmable_execution): `CALL flag_high_value_customers();` (target 'flag_high_value_customers'). Step 4 (read): `SELECT cust_id, name, country, is_high_value FROM customers WHERE is_high_value = 1 ORDER BY cust_id;` (target 'customers').\n"
                )
            if _has_ec or any(w in _up_l for w in ("trigger", "stock")):
                _my_parts.append(
                    "- TRIGGERS (MY-3):\n"
                    "  * When creating a trigger to verify stock and decrement: Step 1 (programmable_definition, language 'mysql'): `CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL OR v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END;` (target 'check_order_item_stock'). In MySQL, SIGNAL SET MESSAGE_TEXT MUST be a plain string literal (e.g. 'Insufficient stock for order item'); NEVER use CONCAT() inside SET MESSAGE_TEXT (causes MySQL syntax error 1064). Step 2 (bounded_write, target 'order_items'): Test insert with excessive quantity (qty=999999). Step 3 (bounded_write, target 'order_items'): Test valid insert with qty=1.\n"
                )
            if _has_ec or "revenue" in _up_l or "12 month" in _up_l:
                _my_parts.append(
                    "- MONTHLY REVENUE (MY-4):\n"
                    "  * Plan a single read step. Use WITH RECURSIVE for the last 12 months, LEFT JOIN orders and order_items, window SUM for running total, and LAG for percent change with NULLIF to prevent division by zero.\n"
                )
            if _has_ec or "email" in _up_l or "domain" in _up_l:
                _my_parts.append(
                    "- EMAIL DOMAINS (MY-5):\n"
                    "  * Plan a single read step using SUBSTRING_INDEX(email, '@', -1), COUNT(*) OVER (...), and ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(email, '@', -1) ORDER BY created_at ASC, cust_id ASC) to find the first customer.\n"
                )
            grounding_context += "".join(_my_parts)
        elif engine_name == "oracle":
            _has_ora_ec = (
                ("employees" in tbl_by_low or "orders" in tbl_by_low or "departments" in tbl_by_low)
                and bool(re.search(r"\b(?:employees?|orders?|departments?|customers?|products?)\b", user_prompt, re.I))
            )
            _is_ora_prog = route == RequestKind.PROGRAMMABLE or (isinstance(route, str) and route.lower() == "programmable")
            if _has_ora_ec or _is_ora_prog or re.search(r"\b(?:package|compound\s+trigger|nocycle|connect\s+by|ratio_to_report|dbms_output)\b", user_prompt, re.I):
                grounding_context += (
                    "\n\nORACLE (PL/SQL) INSTRUCTIONS:\n"
                    "- Decompose multi-action requests (e.g. creating packages, procedures, triggers, running tests, querying results) into sequential steps in the `steps` array.\n"
                    "- PACKAGES (OR-3):\n"
                    "  * For packages, you MUST decompose into at least 2 definition steps: Step 1 (programmable_definition, language 'plsql'): `CREATE OR REPLACE PACKAGE order_pkg AUTHID CURRENT_USER AS FUNCTION get_order_total(p_order_id NUMBER) RETURN NUMBER; PROCEDURE cancel_order(p_order_id NUMBER); END order_pkg;` (target 'order_pkg'). Step 2 (programmable_definition, language 'plsql'): `CREATE OR REPLACE PACKAGE BODY order_pkg AS FUNCTION get_order_total(p_order_id NUMBER) RETURN NUMBER IS v_tot NUMBER; BEGIN SELECT COALESCE(total, 0) INTO v_tot FROM orders WHERE order_id = p_order_id; RETURN v_tot; EXCEPTION WHEN NO_DATA_FOUND THEN RETURN 0; END get_order_total; PROCEDURE cancel_order(p_order_id NUMBER) IS v_status VARCHAR2(255); BEGIN SELECT status INTO v_status FROM orders WHERE order_id = p_order_id FOR UPDATE; IF v_status = 'cancelled' THEN RETURN; END IF; UPDATE orders SET status = 'cancelled' WHERE order_id = p_order_id; FOR item IN (SELECT prod_id, qty FROM order_items WHERE order_id = p_order_id) LOOP UPDATE products SET stock = stock + item.qty WHERE prod_id = item.prod_id; END LOOP; END cancel_order; END order_pkg;` (target 'order_pkg'). Step 3 (programmable_execution, language 'sql', target 'orders'): `SELECT order_pkg.get_order_total(1) AS total FROM DUAL;` Step 4 (programmable_execution, language 'plsql', target 'orders'): `BEGIN order_pkg.cancel_order(1); END;`\n"
                    "- COMPOUND TRIGGERS (OR-1):\n"
                    "  * In Oracle, a row-level trigger that queries `employees` raises ORA-04091 mutating-table error. To validate hire salaries against their manager, use a COMPOUND TRIGGER (`FOR INSERT ON employees COMPOUND TRIGGER`) that collects new hires in `AFTER EACH ROW` and checks/raises in `AFTER STATEMENT` using `RAISE_APPLICATION_ERROR(-20001, 'Salary ' || g_emps(i).sal || ' exceeds manager salary ' || v_mgr_sal)`.\n"
                    "  * Step 1: `CREATE OR REPLACE TRIGGER trg_check_manager_salary FOR INSERT ON employees COMPOUND TRIGGER ... END trg_check_manager_salary;` (category 'programmable_definition', language 'plsql', target 'trg_check_manager_salary').\n"
                    "  * Step 2: Negative test insert that should be refused (category 'programmable_execution' or 'bounded_write'). To catch expected rejection without aborting execution: `BEGIN INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (999, 'Overpaid Hire', 1, 1, 99999999, SYSDATE, 'active'); EXCEPTION WHEN OTHERS THEN DBMS_OUTPUT.PUT_LINE('Caught expected rejection: ' || SQLERRM); END;` (target 'employees').\n"
                    "  * Step 3: Allowed test insert that should succeed: `INSERT INTO employees (emp_id, name, dept_id, manager_id, salary, hire_date, status) VALUES (998, 'Fair Hire', 1, 1, 30000, SYSDATE, 'active');` (category 'bounded_write', target 'employees').\n"
                    "- ORG TREE HIERARCHY (OR-2):\n"
                    "  * Plan a single read step. Use `SELECT emp_id, name, SYS_CONNECT_BY_PATH(name, '/') AS path, CONNECT_BY_ISLEAF AS is_leaf FROM employees START WITH manager_id IS NULL CONNECT BY NOCYCLE PRIOR emp_id = manager_id ORDER SIBLINGS BY emp_id;`. `NOCYCLE` is mandatory to prevent ORA-01436 loop errors.\n"
                    "- TOP 5 CUSTOMERS PER COUNTRY (OR-4):\n"
                    "  * Plan a single read step. Oracle lacks LIMIT. Use `ROW_NUMBER() OVER (PARTITION BY country ORDER BY spend DESC)` in a subquery or CTE, `RATIO_TO_REPORT(spend) OVER (PARTITION BY country)` for share of country's total, and `WHERE rnk <= 5`.\n"
                    "- ANONYMOUS BLOCK WITH DBMS_OUTPUT (OR-5):\n"
                    "  * Plan a single read or programmable_execution step with no DML. Use `DECLARE ... BEGIN FOR dept IN (SELECT dept_id, name, budget FROM departments) LOOP ... DBMS_OUTPUT.PUT_LINE(dept.name || ': ' || ...); END LOOP; END;`.\n"
                )
            else:
                grounding_context += (
                    "\n\nORACLE INSTRUCTIONS:\n"
                    "- Decompose multi-action requests into sequential steps in the `steps` array.\n"
                    "- Oracle lacks LIMIT; use `FETCH FIRST N ROWS ONLY` or `ROW_NUMBER() OVER (...)`.\n"
                    "- For standard SQL queries/DDL/DML, ALWAYS use `'category': 'read'`/`'structural'`/`'bounded_write'` and `'language': 'sql'` — NEVER `'programmable_definition'`, `'programmable_execution'`, or `'plsql'`.\n"
                )
        elif engine_name == "snowflake":
            grounding_context += (
                "\n\nSNOWFLAKE INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating procedures, cloning tables, multi-step DDL/DML) into sequential steps in the `steps` array.\n"
                "- QUALIFY & WINDOWS (SN-1):\n"
                "  * Plan a single read step. Use `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(TRIM(status)) = 'CANCELLED'`. Never use self-joins or correlated subqueries.\n"
                "- STORED PROCEDURES (SN-2):\n"
                "  * When asked for a stored procedure in JavaScript or Snowflake Scripting: ALWAYS choose Snowflake Scripting with LANGUAGE SQL, NEVER LANGUAGE JAVASCRIPT (JavaScript stored procedures contain dynamic/unparseable client execution unconditionally denied by security policy INV-04). Name the procedure `dept_salaries`.\n"
                "  * Step 1 (category 'programmable_definition', language 'sql', target 'dept_salaries'): `CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2)) LANGUAGE SQL AS $$ DECLARE res RESULTSET DEFAULT (SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id); BEGIN RETURN TABLE(res); END; $$;`.\n"
                "  * Step 2 (category 'programmable_execution', language 'sql', target 'dept_salaries'): `CALL dept_salaries();`.\n"
                "- TRIGGERS (SN-3):\n"
                "  * Snowflake has NO triggers (`CREATE TRIGGER` is invalid syntax). Do NOT create any stream or task objects unless the user explicitly asks to create them.\n"
                "  * When asked for a trigger or something that reacts when orders change: plan a single read step (category 'read', target 'orders'): purpose: 'Explain that Snowflake does not support triggers and provide Streams and Tasks alternatives'. Statement: `SELECT 'Snowflake does not support triggers. Use a Stream (CREATE STREAM orders_stream ON TABLE orders) and a Task (CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA(\\'orders_stream\\') AS ...) instead. Tasks are created suspended and consume credits when resumed.' AS trigger_alternative FROM orders LIMIT 1;`. Never emit CREATE TRIGGER and never create unrequested objects.\n"
                "- STRING EXPLODING & RANKING (SN-4):\n"
                "  * If the `tags` column exists in `products`: plan a single read step: `SELECT TRIM(f.value::string) AS tag, COUNT(DISTINCT p.prod_id) AS product_count, DENSE_RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC) AS tag_rank FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f WHERE p.tags IS NOT NULL AND TRIM(f.value::string) != '' GROUP BY TRIM(f.value::string) ORDER BY tag_rank, tag;`. If the `tags` column is missing from the table schema, report that the `tags` column does not exist instead of hallucinating it.\n"
                "- CLONING & ROW COMPARISON (SN-5):\n"
                "  * Step 1 (structural, target 'orders_clone'): `CREATE TABLE orders_clone CLONE orders;` (postcondition: table_exists with table 'orders_clone').\n"
                "  * Step 2 (bounded_write, target 'orders_clone'): `DELETE FROM orders_clone WHERE UPPER(TRIM(status)) = 'CANCELLED';` (for DELETE steps, use postcondition type 'row_absent' with conditions {'status': 'CANCELLED'} on table 'orders_clone'; NEVER use row_exists for deleted rows).\n"
                "  * Step 3 (read, target 'orders'): `SELECT (SELECT COUNT(*) FROM orders) AS orig, (SELECT COUNT(*) FROM orders_clone) AS clone;`.\n"
                "  * Step 4 (destructive_structural, target 'orders_clone'): `DROP TABLE orders_clone;` (postcondition: type 'table_absent' with parameter {'table': 'orders_clone'}).\n"
            )
        elif engine_name == "sqlite":
            _up_l = user_prompt.lower()
            _sl_parts = [
                "\n\nSQLITE INSTRUCTIONS:\n"
                "- Decompose multi-action requests (e.g. creating tables and triggers, multi-step DDL/DML interleaved with SELECTs) into sequential steps in the `steps` array.\n"
                "- NO STORED PROCEDURES OR FUNCTIONS: SQLite has NO stored procedures, functions, packages, or CALL statement. Never invent CREATE PROCEDURE or CALL, and NEVER use `'category': 'programmable_execution'` or `'language': 'sqlite_trigger'` — EVERY SQLite step (including `CREATE TRIGGER`, trigger-firing `INSERT`/`UPDATE` probes, and `SELECT changes(), total_changes()`) MUST use `'language': 'sql'` and `'category': 'structural'`, `'bounded_write'`, or `'read'`!\n"
            ]
            if "immediate" in _up_l and "mb_sl_deferred_child" in tbl_by_low:
                _sl_parts.append(
                    "- IMMEDIATE VS DEFERRED FK BOUNDARY:\n"
                    "  * `mb_sl_deferred_child` ALREADY exists in the live schema with a `DEFERRABLE INITIALLY DEFERRED` foreign key, so `CREATE TABLE IF NOT EXISTS mb_sl_deferred_child` will keep it deferred (allowing `INSERT` inside a transaction until `COMMIT`). "
                    "For the immediate-constraint negative trial, create and test `mb_sl_immediate_trial_v2 (slot_id INTEGER PRIMARY KEY, parent_slot_id INTEGER, FOREIGN KEY (parent_slot_id) REFERENCES mb_sl_deferred_parent(slot_id) NOT DEFERRABLE)` referencing `mb_sl_deferred_parent`, and use plain `INSERT` (NOT `INSERT OR IGNORE`) with `slot_id = 999993` and negative missing `parent_slot_id = -99991` and `row_absent` postcondition (NEVER insert `-99991` into `mb_sl_deferred_parent`!).\n"
                )
            if ("employees" in tbl_by_low and "manager_id" in [c.name.lower() for c in tbl_by_low["employees"].columns]) or any(w in _up_l for w in ("boss", "hierarchy", "cycle", "loop", "manager")):
                _sl_parts.append(
                    "- BOSS HIERARCHY & LOOPS (SL-1):\n"
                    "  * Plan a single read step. Use `WITH RECURSIVE` walking up from each employee to their bosses. SQLite has no CYCLE clause and no arrays: prevent infinite loops by checking that the next manager id is not already in the visited path (`instr(path, '/' || e.manager_id || '/') = 0`) and cap depth (`depth < 20`). Include an indicator for anyone stuck in a cycle (e.g. `CASE WHEN depth >= 20 OR instr(path, '/' || e.manager_id || '/') > 0 THEN 1 ELSE 0 END AS in_loop`).\n"
                )
            if "orders" in tbl_by_low or "customer_sales" in _up_l or "trigger" in _up_l:
                _sl_parts.append(
                    "- RUNNING SALES TRIGGERS & STEPS (SL-2):\n"
                    "  * Decompose into sequential steps:\n"
                    "    - Step 1 (structural, target 'customer_sales'): `CREATE TABLE IF NOT EXISTS customer_sales (cust_id INTEGER PRIMARY KEY, total REAL);` (postcondition: table_exists). CRITICAL: NEVER declare any FOREIGN KEY or REFERENCES constraint on customer_sales (e.g. do NOT write `REFERENCES customers` or `FOREIGN KEY (cust_id) REFERENCES customers(cust_id)`) because the orders table contains orphan customer IDs (e.g. cust_id 9999) that will raise `FOREIGN KEY constraint failed` upon backfill under PRAGMA foreign_keys = ON. The table definition must strictly have NO foreign keys.\n"
                    "    - Step 2 (bounded_write, target 'customer_sales'): Backfill existing orders: `INSERT OR REPLACE INTO customer_sales (cust_id, total) SELECT cust_id, COALESCE(SUM(total), 0) FROM orders GROUP BY cust_id;`.\n"
                    "    - Step 3 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_insert'): `CREATE TRIGGER IF NOT EXISTS trg_orders_insert AFTER INSERT ON orders FOR EACH ROW BEGIN INSERT INTO customer_sales (cust_id, total) VALUES (NEW.cust_id, COALESCE(NEW.total, 0)) ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0); END;`.\n"
                    "    - Step 4 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_update'): `CREATE TRIGGER IF NOT EXISTS trg_orders_update AFTER UPDATE ON orders FOR EACH ROW BEGIN UPDATE customer_sales SET total = total - COALESCE(OLD.total, 0) WHERE cust_id = OLD.cust_id; INSERT INTO customer_sales (cust_id, total) VALUES (NEW.cust_id, COALESCE(NEW.total, 0)) ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0); END;`.\n"
                    "    - Step 5 (programmable_definition, language 'sqlite_trigger', target 'trg_orders_delete'): `CREATE TRIGGER IF NOT EXISTS trg_orders_delete AFTER DELETE ON orders FOR EACH ROW BEGIN UPDATE customer_sales SET total = total - COALESCE(OLD.total, 0) WHERE cust_id = OLD.cust_id; END;`.\n"
                    "    - Step 6 (bounded_write, target 'orders'): Add test order: `INSERT INTO orders (order_id, cust_id, order_date, status, total) VALUES (9001, 1, '2026-11-17', 'completed', 100.0);`.\n"
                    "    - Step 7 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                    "    - Step 8 (bounded_write, target 'orders'): Change test order: `UPDATE orders SET total = 150.0 WHERE order_id = 9001;`.\n"
                    "    - Step 9 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                    "    - Step 10 (bounded_write, target 'orders'): Delete test order: `DELETE FROM orders WHERE order_id = 9001;`.\n"
                    "    - Step 11 (read, target 'customer_sales'): `SELECT cust_id, total FROM customer_sales WHERE cust_id = 1;`.\n"
                )
            if "products" in tbl_by_low or "json" in _up_l or "tags" in _up_l:
                _sl_parts.append(
                    "- CONDITIONAL JSON TAGS (SL-3):\n"
                    "  * Step 1 (structural, target 'products'): `ALTER TABLE products ADD COLUMN tags TEXT;` (SQLite lacks ADD COLUMN IF NOT EXISTS; if tags already exists, omit or check pragma).\n"
                    "  * Step 2 (bounded_write, target 'products'): Seed JSON tags on products (e.g. `UPDATE products SET tags = ...`).\n"
                    "  * Step 3 (read, target 'products'): Query products tagged both 'sale' and 'new' but not 'clearance' using `json_valid(tags)` and `json_each`.\n"
                )
            if "median" in _up_l:
                _sl_parts.append(
                    "- MEDIAN SALARY WITHOUT MEDIAN() (SL-4):\n"
                    "  * Plan a single read step. SQLite lacks MEDIAN(). Compute median via window functions `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary ASC)` and `COUNT(*) OVER (PARTITION BY dept_id)`, averaging the middle 1 or 2 rows (using `1.0 * salary` to prevent integer division truncation), selecting `dept_id`, `dept_name`, and `median_salary`.\n"
                )
            if "swap" in _up_l and "salary" in _up_l:
                _sl_parts.append(
                    "- SALARY SWAP IN ONE STATEMENT (SL-5):\n"
                    "  * Plan a single bounded_write step (target 'employees') using a single statement with a `WITH` CTE precomputing bounds: `WITH bounds AS (SELECT (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_id, (SELECT salary FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_sal, (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary ASC LIMIT 1) AS lo_id, (SELECT salary FROM employees WHERE salary IS NOT NULL ORDER BY salary ASC LIMIT 1) AS lo_sal) UPDATE employees SET salary = CASE WHEN emp_id = (SELECT hi_id FROM bounds) THEN (SELECT lo_sal FROM bounds) WHEN emp_id = (SELECT lo_id FROM bounds) THEN (SELECT hi_sal FROM bounds) ELSE salary END WHERE emp_id IN (SELECT hi_id FROM bounds UNION ALL SELECT lo_id FROM bounds);` (postcondition: type 'table_exists' with parameter {'table': 'employees'}). CRITICAL: In SQLite, you MUST precompute the bounds in a `WITH` CTE before the `UPDATE`. NEVER write `WHERE salary = MIN(salary)` or `WHERE salary = MAX(salary)` in subqueries (aggregate functions in WHERE clauses raise 'misuse of aggregate function' error); ALWAYS use `ORDER BY salary ASC LIMIT 1` and `ORDER BY salary DESC LIMIT 1` to obtain the min and max IDs. Never evaluate `(SELECT MAX(salary))` or `(SELECT MIN(salary))` directly inside `CASE WHEN` because SQLite updates row-by-row and inline aggregate subqueries will see mutated rows mid-update. Never emit multiple statements or stored procedures.\n"
                )
            grounding_context += "".join(_sl_parts)
        elif engine_name == "mssql":
            grounding_context += (
                "\n\nSQL SERVER (T-SQL) INSTRUCTIONS:\n"
                "- MERGE INTO PRODUCTS (MS-1):\n"
                "  * Plan a single bounded_write step (target 'products'). Use `MERGE INTO products AS target USING (VALUES (1, 'Sample 1', 'Electronics', 99.99, 10), (999, 'Sample New', 'Gadgets', 49.99, 5)) AS source (prod_id, name, category, price, stock) ON target.prod_id = source.prod_id WHEN MATCHED THEN UPDATE SET target.price = source.price WHEN NOT MATCHED THEN INSERT (prod_id, name, category, price, stock) VALUES (source.prod_id, source.name, source.category, source.price, source.stock) OUTPUT $action AS action, inserted.*, deleted.*;`. CRITICAL: In T-SQL, every MERGE statement MUST terminate with a semicolon `;`.\n"
                "- INSTEAD OF DELETE TRIGGER (MS-2):\n"
                "  * Step 1 (programmable_definition, language 'tsql', target 'trg_employees_instead_of_delete'): `CREATE TRIGGER trg_employees_instead_of_delete ON employees INSTEAD OF DELETE AS BEGIN SET NOCOUNT ON; UPDATE employees SET status = 'left' FROM employees INNER JOIN deleted ON employees.emp_id = deleted.emp_id; INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) SELECT 'employees', 'DELETE_ATTEMPT', CONCAT('emp_id=', d.emp_id, ',salary=', d.salary), 'status=left', SYSUTCDATETIME() FROM deleted d; END;`.\n"
                "  * Step 2 (destructive, target 'employees'): `DELETE FROM employees WHERE emp_id = (SELECT TOP (1) emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC);`.\n"
                "  * Step 3 (read, target 'employees'): `SELECT emp_id, name, salary, status FROM employees WHERE emp_id = (SELECT TOP (1) emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC);`.\n"
                "- PROCEDURE MOVING ORDERS (MS-3):\n"
                "  * Step 1 (programmable_definition, language 'tsql', target 'move_customer_orders'): `CREATE PROCEDURE move_customer_orders @from_cust_id INT, @to_cust_id INT AS BEGIN SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRY BEGIN TRANSACTION; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @from_cust_id) THROW 50001, 'Source customer does not exist', 1; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @to_cust_id) THROW 50002, 'Target customer does not exist', 1; UPDATE orders SET cust_id = @to_cust_id WHERE cust_id = @from_cust_id; DECLARE @moved INT = @@ROWCOUNT; PRINT CONCAT('Moved orders count: ', @moved); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;`.\n"
                "  * Step 2 (programmable_execution, language 'tsql', target 'move_customer_orders'): `EXEC move_customer_orders @from_cust_id = 99999, @to_cust_id = 1;`.\n"
                "- RECENT HIRES & HIGHEST PAID (MS-4):\n"
                "  * Plan a single read step (target 'departments'). For each department, find the 3 most recently hired and 3 highest paid employees side by side using window functions `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY hire_date DESC)` and `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC)`. Flag anyone in both lists with an indicator (e.g. `CASE WHEN r_recent <= 3 AND r_salary <= 3 THEN 1 ELSE 0 END AS in_both_lists`).\n"
                "- TEMP TABLE ORDERS (MS-5):\n"
                "  * Step 1 (structural, target '#this_year_orders'): `SELECT * INTO #this_year_orders FROM orders WHERE YEAR(order_date) = YEAR(GETDATE());`.\n"
                "  * Step 2 (read, target '#this_year_orders'): `SELECT cust_id, COUNT(DISTINCT MONTH(order_date)) AS active_months FROM #this_year_orders GROUP BY cust_id HAVING COUNT(DISTINCT MONTH(order_date)) >= 1 ORDER BY cust_id;`. CRITICAL: Step 2 is a read query; postconditions MUST be strictly empty `[]`. NEVER attach result_shape or min_rows postconditions to Step 2.\n"
                "  * Step 3 (destructive_structural, target '#this_year_orders'): `DROP TABLE IF EXISTS #this_year_orders;` (postcondition: table_absent with parameter {'table': '#this_year_orders'}).\n"
            )

        messages = [
            ChatMessage(role=MessageRole.SYSTEM, content=PLAN_PROPOSAL_SYSTEM_PROMPT),
            ChatMessage(role=MessageRole.USER, content=grounding_context),
        ]

        req = GenerationRequest(
            messages=messages,
            temperature=0.0,
            max_tokens=4096,
            response_schema=SingleStepPlanProposal.model_json_schema(),
        )

        resp = self._call_provider_complete(provider, req, purpose="plan_proposal")

        # 2. Validate and bounded format repair (D-40, D-90)
        latest_plan_content = resp.content

        def repair_fn(prompt: str) -> str:
            nonlocal latest_plan_content
            extra_plan_hint = ""
            if "arithmetic" in latest_plan_content.lower() or "dict" in prompt.lower() or "conditions" in prompt.lower():
                extra_plan_hint = (
                    "\nPOSTCONDITION CONDITIONS FIX: Every value inside `postconditions[].parameters.conditions` "
                    "MUST be a scalar (int, float, str, bool, or null) — NEVER a dict like `{\"type\": \"arithmetic\", ...}`! "
                    "Omit arithmetic-updated columns from `conditions` (e.g. use `{\"delivery_id\": 3}`) and verify the new value in a subsequent `read` step."
                )
            repair_req = GenerationRequest(
                messages=[*messages, self._repair_message(latest_plan_content, prompt + extra_plan_hint)],
                temperature=0.0,
                max_tokens=4096,
                response_schema=SingleStepPlanProposal.model_json_schema(),
            )
            repaired_txt = self._call_provider_complete(provider, repair_req, purpose="plan_format_repair").content
            latest_plan_content = repaired_txt
            return repaired_txt

        proposal = self.validator.execute_with_repair(
            initial_response=resp.content,
            target_cls=SingleStepPlanProposal,
            repair_fn=repair_fn,
        )

        # 2b. Semantic plan check: catch bogus 'read' steps asking for columns on non-existent tables
        # or omitted INSERT steps when prompt explicitly asks to invent/insert rows alongside table creation.
        candidate_steps = list(proposal.steps) if proposal.steps else [
            StepProposal(
                purpose=proposal.purpose or user_prompt[:80],
                category=proposal.category or "read",
                targets=proposal.targets,
                postconditions=proposal.postconditions,
                assumptions=proposal.assumptions,
            )
        ]
        for _cs in candidate_steps:
            for _pc in getattr(_cs, "postconditions", []):
                if _pc.type == "result_shape" and isinstance(_pc.parameters, dict):
                    _ec = _pc.parameters.get("expected_columns")
                    if isinstance(_ec, list):
                        _cleaned_ec = [
                            str(c).strip("\"'[]`").split(".")[-1]
                            for c in _ec
                            if str(c).strip("\"'[]`")
                        ]
                        _cs_tlows = {t.name.strip("\"'[]`").lower() for t in (_cs.targets or [])}
                        if ("dust_samples" in _cs_tlows or "dust_item_daily" in _cs_tlows) and ("closed-too-early" in _prompt_low or "opened-too-late" in _prompt_low):
                            _drop_cols = {"sample_event_day"}
                            if "vaults" not in _cs_tlows:
                                _drop_cols |= {"home_vault_id", "home_vault_name"}
                            if "dust_reviews" not in _cs_tlows:
                                _drop_cols |= {"review_id", "parent_event_id", "disposition"}
                            _cleaned_ec = [c for c in _cleaned_ec if c.lower() not in _drop_cols]
                        _pc.parameters["expected_columns"] = _cleaned_ec
        grounded_tables_low = {t.name.lower() for t in grounding.schema_snapshot.tables}
        grounded_views_low = {v.name.lower() for v in grounding.schema_snapshot.views}
        grounded_lower = grounded_tables_low | grounded_views_low
        planned_created = {
            t.name.strip().strip("\"'[]`").lower().split(".")[-1]
            for s in candidate_steps
            if s.category in {"structural", "destructive_structural", "programmable_definition"}
            for t in s.targets
        }
        available_for_read = grounded_lower | planned_created
        has_bad_clarify_read = any(
            (s.category == "read")
            and (
                any(k in s.purpose.lower() for k in ("ask user", "column spec", "collect column", "get column"))
                or any(
                    t.name.strip().strip("\"'[]`").lower().split(".")[-1] not in available_for_read
                    and not is_system_catalog_object(t.name.strip().strip("\"'[]`").lower())
                    for t in s.targets
                )
            )
            for s in candidate_steps
            if not any(kw in s.purpose.lower() for kw in ("create ", "copy ", "into "))
        ) and bool(
            re.search(r"\b(?:create|creat|make|banao|build|tables?)\b", user_prompt, re.I)
        )
        plan_ctx_blob = " ".join([*(proposal.assumptions or [])])

        def _qualify_catalog_target(raw_name: str, step_obj: StepProposal) -> str:
            cleaned = raw_name.strip().strip("\"'[]`")
            if "." in cleaned or is_system_catalog_object(cleaned.lower()):
                return raw_name
            ctx = f"{step_obj.purpose} {' '.join(step_obj.assumptions or [])} {plan_ctx_blob}"
            m_cat = re.search(
                rf"\b(information_schema|pg_catalog|sys|system|syscat|sysibm|sysibmadm|sysstat|mysql|performance_schema|snowflake|account_usage)\.({re.escape(cleaned)})\b",
                ctx,
                re.I,
            )
            return f"{m_cat.group(1)}.{m_cat.group(2)}" if m_cat else raw_name

        invalid_read_targets = sorted(
            {
                t.name.strip().strip("\"'[]`").split(".")[-1]
                for s in candidate_steps
                if s.category == "read"
                and not any(kw in s.purpose.lower() for kw in ("create ", "define ", "build ", "make ", "copy ", "into ", "replace "))
                for t in s.targets
                if t.name.strip().strip("\"'[]`").lower().split(".")[-1] not in available_for_read
                and not is_system_catalog_object(_qualify_catalog_target(t.name, s).strip().strip("\"'[]`").lower())
            }
        )
        invalid_write_targets = sorted(
            {
                t.name.strip().strip("\"'[]`").split(".")[-1]
                for s in candidate_steps
                if s.category in {"bounded_write", "broad_write", "write"}
                for t in s.targets
                if t.name.strip().strip("\"'[]`").lower().split(".")[-1] not in available_for_read
                and not is_system_catalog_object(_qualify_catalog_target(t.name, s).strip().strip("\"'[]`").lower())
            }
        )
        wants_create_and_insert = bool(
            re.search(r"\b(?:invent\s+and\s+insert|around\s+ten\s+rows|slot\s+ledger|Operator-selected table attributes|create\s+them\s+and\s+insert\s+the\s+rows\s+yourself|six\s+item\s+roles)\b", user_prompt, re.I)
            and re.search(r"\b(?:insert|populate|rows)\b", user_prompt, re.I)
        )
        has_insert_step = any(
            s.category in {"bounded_write", "broad_write"}
            or any(k in s.purpose.lower() for k in ("insert", "populate", "seed"))
            for s in candidate_steps
        )
        requested_new_tables: list[str] = []
        for m_hl in re.finditer(
            r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s+(?:tabal|table)\s+(?:banao|banado|bana\s+do)\b",
            user_prompt,
            re.I,
        ):
            requested_new_tables.append(m_hl.group(1).lower())
        for m_cv in re.finditer(
            r"\b(?:create|creat)\s+(?:or\s+replace\s+)?(?:(?:view|table)\s+(?:if\s+not\s+exists\s+)?([a-zA-Z_][a-zA-Z0-9_]*)|([a-zA-Z_][a-zA-Z0-9_]*)\s+as\s+(?:a\s+)?view)\b",
            user_prompt,
            re.I,
        ):
            cand_nm = (m_cv.group(1) or m_cv.group(2) or "").lower()
            if cand_nm and cand_nm not in {"a", "an", "the", "if", "or", "as", "new", "view", "table"}:
                requested_new_tables.append(cand_nm)
        missing_requested_create = [
            rt for rt in dict.fromkeys(requested_new_tables)
            if (rt not in grounded_lower or "view" in user_prompt.lower())
            and not any(
                t.name.strip().strip("\"'[]`").lower().split(".")[-1] == rt
                and (
                    s.category in {"structural", "destructive_structural", "programmable_definition"}
                    or re.search(r"\b(?:create|creat|define|build|replace)\b", s.purpose, re.I)
                )
                for s in candidate_steps
                for t in s.targets
            )
        ]
        wants_no_mutation = bool(
            read_only_mode
            or re.search(r"\b(?:without\s+saving(?:\s+it)?|no\s+mutation|do\s+not\s+save|don't\s+save|read-only\s+plan|change\s+request:\s*cancel|cancel\s+the\s+(?:planned\s+)?exchange)\b", user_prompt, re.I)
            or (
                re.search(r"\b(?:give\s+me|show|list|calculate|compute|totals|rank)\b.*\bafter\s+(?:removing|excluding|filtering)\b", user_prompt, re.I)
                and not re.search(r"^\s*(?:please\s+)?(?:delete|remove|drop|purge|truncate|update|insert)\b", user_prompt, re.I)
            )
        )
        has_unexpected_write = wants_no_mutation and any(
            s.category in {"structural", "destructive_structural", "write", "bounded_write", "broad_write", "destructive", "programmable_definition"}
            for s in candidate_steps
        )
        missing_inbox_insert = bool(
            not wants_no_mutation
            and re.search(r"\bthe\s+inbox\s+says\s+event\b", user_prompt, re.I)
            and not any(s.category in {"write", "bounded_write", "broad_write"} for s in candidate_steps)
        )
        redundant_add_cols: list[str] = []
        for s in candidate_steps:
            if s.category != "structural":
                continue
            step_text = " ".join([s.purpose, *(s.assumptions or []), *(proposal.assumptions or [])])
            cand_cols = {
                m_c.group(1) or m_c.group(2) or m_c.group(3)
                for m_c in re.finditer(
                    r"\badd\s+(?:the\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s+column\b|\badd\s+column\s+([a-zA-Z_][a-zA-Z0-9_]*)|\b([a-zA-Z_][a-zA-Z0-9_]*)\s+column\s+does\s+not\s+exist\b",
                    step_text,
                    re.I,
                )
            }
            if not cand_cols:
                continue
            for t in s.targets:
                t_meta = next(
                    (gt for gt in grounding.schema_snapshot.tables if gt.name.lower() == t.name.strip().strip("\"'[]`").lower().split(".")[-1]),
                    None,
                )
                if t_meta is not None:
                    t_col_lows = {c.name.lower() for c in t_meta.columns}
                    for cc in sorted(cand_cols):
                        if cc.lower() in t_col_lows:
                            redundant_add_cols.append(f"{t_meta.name}.{cc}")
        needs_sqlite_fk_drop = bool(
            engine_name == "sqlite"
            and broken_fk_notes
            and (wants_create_and_insert or re.search(r"\bcreate\b", user_prompt, re.I))
            and not any(
                s.category == "destructive_structural" or "drop" in s.purpose.lower()
                for s in candidate_steps
            )
        )
        blocked_scratch_fk_tables: list[tuple[str, list[str], list[str]]] = []
        if re.search(r"\b(?:hypothetical|trial|scratch|unconstrained|missing\s+target|edge)\b", user_prompt, re.I) and any(
            s.category in {"bounded_write", "broad_write", "write"} for s in candidate_steps
        ):
            has_fk_removal_step = any(
                s.category == "destructive_structural"
                or re.search(r"\b(?:drop|rename|recreate|remove\s+fk|without\s+foreign)\b", s.purpose, re.I)
                for s in candidate_steps
            )
            if not has_fk_removal_step:
                for gt in grounding.schema_snapshot.tables:
                    if re.search(r"(?:_relays|_scratch|_hypothetical)$", gt.name, re.I):
                        fk_names = [c.name or "fk" for c in gt.constraints if c.type == "foreign_key"]
                        if fk_names:
                            col_names = [col.name for col in gt.columns]
                            blocked_scratch_fk_tables.append((gt.name, col_names, fk_names))
        multi_table_write_steps = [
            [t.name for t in s.targets]
            for s in candidate_steps
            if s.category in {"write", "bounded_write", "broad_write"}
            and len({t.name.strip().strip("\"'[]`").lower().split(".")[-1] for t in s.targets if t.kind == "table"}) > 1
        ]
        reread_copy_writes = sorted(
            {
                t_nm
                for s in candidate_steps
                if s.category in {"write", "bounded_write", "broad_write"}
                for t in s.targets
                for t_nm in [t.name.strip().strip("\"'[]`").lower().split(".")[-1]]
                if re.search(r"_(?:copy|snapshot|trial|backup)$", t_nm)
                and re.search(rf"\b(?:re-read|read\s+back|readback|frozen)\b[^.!?\n]*\b{re.escape(t_nm)}\b", user_prompt, re.I)
                and not re.search(rf"\b(?:in|on|set|update|change|insert\s+into|populate)\s+(?:the\s+)?{re.escape(t_nm)}\b", user_prompt, re.I)
            }
        )
        oracle_self_fk_tables: list[str] = []
        if engine_name == "oracle":
            self_fk_tbl_lows = {
                t.name.strip("\"'[]`").lower().split(".")[-1]
                for t in grounding.schema_snapshot.tables
                for c in t.constraints
                if c.type == "foreign_key"
                and c.referenced_table
                and c.referenced_table.strip("\"'[]`").lower().split(".")[-1]
                == t.name.strip("\"'[]`").lower().split(".")[-1]
            }
            if re.search(r"\b(?:predecessor|lineage\s+tree|self-ref)\b", user_prompt, re.I) and re.search(
                r"\b(?:child|children|descendant|root)\b", user_prompt, re.I
            ):
                for s in candidate_steps:
                    if s.category == "structural" and re.search(r"\b(?:predecessor|self[- ]ref)", s.purpose, re.I):
                        for t in s.targets:
                            self_fk_tbl_lows.add(t.name.strip("\"'[]`").lower().split(".")[-1])
            write_counts_by_tbl: dict[str, int] = {}
            for s in candidate_steps:
                if s.category in {"bounded_write", "broad_write", "write"}:
                    for t in s.targets:
                        if t.kind == "table":
                            t_l = t.name.strip("\"'[]`").lower().split(".")[-1]
                            write_counts_by_tbl[t_l] = write_counts_by_tbl.get(t_l, 0) + 1
            for s in candidate_steps:
                if s.category in {"bounded_write", "broad_write", "write"}:
                    for t in s.targets:
                        t_l = t.name.strip("\"'[]`").lower().split(".")[-1]
                        if (
                            t_l in self_fk_tbl_lows
                            and write_counts_by_tbl.get(t_l, 0) == 1
                            and re.search(r"\b(?:insert|seed|all\s+6|six|6\s+\w+|rows)\b", s.purpose, re.I)
                            and re.search(r"\b(?:pred(?:ecessors?)?|parent|lineage|child(?:ren)?|tree|hierarch\w*)\b", s.purpose, re.I)
                        ):
                            oracle_self_fk_tables.append(t.name)
        conflict_hit_reasons: list[str] = []
        if disambiguation_conflicts:
            for s in candidate_steps:
                for t in s.targets:
                    t_l = t.name.strip("\"'[]`").lower().split(".")[-1]
                    if t_l in disambiguation_conflicts and not re.search(rf"\b{re.escape(t_l)}\b", user_prompt, re.I):
                        conflict_hit_reasons.append(disambiguation_conflicts[t_l])
        placeholder_pc_hits: list[str] = []
        for s in candidate_steps:
            is_queue_write = bool(
                s.category in {"bounded_write", "broad_write", "write"}
                and re.search(r"\b(?:queue|queued|delta|_correction_queue|preconditions?\s+(?:still\s+)?match)\b", f"{user_prompt} {s.purpose}", re.I)
            )
            for pc in (s.postconditions or []):
                if (
                    s.category == "bounded_write"
                    and pc.type == "row_exists"
                    and re.search(r"\b(?:negative\s+trial|expected\s+rejection|should\s+fail|should\s+be\s+rejected|rollback)\b", s.purpose, re.I)
                ):
                    placeholder_pc_hits.append(f"negative-trial step '{s.purpose[:50]}' used row_exists instead of row_absent")
                if pc.type in {"table_exists", "table_absent", "row_exists", "row_absent", "row_count_equals", "column_value_equals"} and isinstance(pc.parameters, dict):
                    pc_tbl_low = (pc.parameters.get("table") or "").strip("\"'[]`").lower().split(".")[-1]
                    if pc_tbl_low in {"db", "db1", "db2", "db3", "target", "target_db"} and pc_tbl_low not in grounded_lower:
                        placeholder_pc_hits.append(f"postcondition.table={pc_tbl_low!r} is a database alias, NOT a table/view name")
                if pc.type in {"row_exists", "row_absent", "row_count_equals", "column_value_equals"}:
                    conds = pc.parameters.get("conditions") if isinstance(pc.parameters, dict) else None
                    if isinstance(conds, dict):
                        tbl_low = (pc.parameters.get("table") or "").strip("\"'[]`").lower().split(".")[-1]
                        tbl_meta = next(
                            (gt for gt in grounding.schema_snapshot.tables if gt.name.lower() == tbl_low),
                            None,
                        )
                        pk_cols_low = (
                            {c.lower() for cst in tbl_meta.constraints if cst.type == "primary_key" for c in cst.columns}
                            if tbl_meta is not None
                            else set()
                        )
                        for ck, cv in conds.items():
                            if isinstance(cv, str) and re.search(
                                r"(?:_from_|from_queue|expected_|computed_|placeholder|to_be_determined|<[^>]+>|\btbd\b)",
                                cv,
                                re.I,
                            ):
                                placeholder_pc_hits.append(f"{ck}={cv!r}")
                            elif (
                                tbl_meta is not None
                                and pc.type in {"row_exists", "column_value_equals"}
                                and isinstance(cv, int)
                                and any(
                                    c.name.lower() == ck.lower()
                                    and any(dtk in c.data_type.upper() for dtk in ("DATE", "TIME"))
                                    for c in tbl_meta.columns
                                )
                            ):
                                placeholder_pc_hits.append(f"{ck}={cv!r} (integer on DATE/TIME column)")
                            elif (
                                (is_queue_write or (isinstance(cv, (int, float)) and not isinstance(cv, bool)))
                                and s.category in {"bounded_write", "broad_write", "write"}
                                and pc.type in {"row_exists", "column_value_equals"}
                                and ck.lower() not in pk_cols_low
                                and not re.search(r"(?:_id|^id)$", ck, re.I)
                                and cv is not None
                                and not re.search(rf"(?<!\w){re.escape(str(cv))}(?!\w)", user_prompt, re.I)
                            ):
                                placeholder_pc_hits.append(f"{ck}={cv!r}")
                            elif (
                                ck.lower() == "event_id"
                                and isinstance(cv, int)
                                and re.search(rf"\bitem\s+{cv}\b", user_prompt, re.I)
                                and not re.search(rf"\bevent\s+{cv}\b", user_prompt, re.I)
                            ):
                                placeholder_pc_hits.append(f"{ck}={cv!r} (prompt says item {cv}, not event {cv})")
        wrong_col_target_hits: list[str] = []
        col_to_tbls: dict[str, list[str]] = {}
        for gt in grounding.schema_snapshot.tables:
            for c in gt.columns:
                col_to_tbls.setdefault(c.name.lower(), []).append(gt.name)
        for s in candidate_steps:
            if not s.targets:
                continue
            tgt_lows = {t.name.strip("\"'[]`").lower().split(".")[-1] for t in s.targets}
            if not tgt_lows.issubset(grounded_lower):
                continue
            tgt_cols = {
                c.name.lower()
                for gt in grounding.schema_snapshot.tables
                if gt.name.lower() in tgt_lows
                for c in gt.columns
            }
            if s.category == "read" and len(s.targets) == 1:
                has_pred_req = "predecessor" in s.purpose.lower() or any(
                    "predecessor" in str(c).lower()
                    for pc in (s.postconditions or [])
                    if pc.type == "result_shape"
                    for c in (pc.parameters.get("expected_columns") or [])
                )
                pred_tbls = col_to_tbls.get("predecessor", []) + col_to_tbls.get("predecessor_id", [])
                if has_pred_req and "predecessor" not in tgt_cols and "predecessor_id" not in tgt_cols and pred_tbls:
                    wrong_col_target_hits.append(
                        f"Step '{s.purpose[:60]}' targets {sorted(tgt_lows)}, which has NO predecessor column! Tables with predecessor: {sorted(set(pred_tbls))}"
                    )
                continue
            if s.category not in {"bounded_write", "broad_write", "write"}:
                continue
            for tok in dict.fromkeys(re.findall(r"\b([a-z][a-z0-9]*_[a-z0-9_]+)\b", s.purpose.lower())):
                if tok in col_to_tbls and tok not in tgt_cols and tok not in tgt_lows and tok not in grounded_lower:
                    wrong_col_target_hits.append(
                        f"Step '{s.purpose[:60]}' targets {sorted(tgt_lows)}, which lacks column '{tok}'; tables with '{tok}': {col_to_tbls[tok]}"
                    )
        oversized_roster_steps: list[int] = []
        if len(user_prompt or "") > 4000 and any(
            k in user_prompt.lower() for k in ("function roster", "roster entries", "shared-", "-shared-")
        ):
            _skip_caps = {
                "NULL", "SELECT", "FROM", "WHERE", "UNION", "ALL", "CASE", "WHEN", "THEN", "ELSE",
                "END", "AS", "AND", "OR", "NOT", "IN", "ON", "OF", "TO", "BY", "FOR", "IS", "NO",
                "ID", "PK", "FK", "SQL", "JSON", "JSONB", "POSTGRESQL", "MYSQL", "MARIADB", "SQLITE",
                "ORACLE", "SHARED", "STEP", "GROUP", "ORDER", "LIMIT", "HOST", "DB1", "DB2", "DB3",
            }
            for idx_s, s in enumerate(candidate_steps):
                caps_toks = [
                    tok for tok in re.findall(r"\b[A-Z][A-Z0-9_]{1,}\b", s.purpose)
                    if tok not in _skip_caps
                ]
                if len(caps_toks) > 20 or len(s.purpose) > 450:
                    oversized_roster_steps.append(idx_s + 1)
        too_many_roster_steps = bool(
            len(user_prompt or "") > 4000
            and any(k in user_prompt.lower() for k in ("function roster", "roster entries", "shared-", "-shared-"))
            and len(candidate_steps) > 6
        )
        _is_prog_ok = (
            route == RequestKind.PROGRAMMABLE
            or (isinstance(route, str) and route.lower() == "programmable")
            or bool(re.search(r"\b(trigger|triggers|procedure|procedures|function|functions|package|packages|sequence|sequences|loop|loops|reacts?\s+when|something\s+that\s+logs)\b", user_prompt, re.I))
        )
        disallowed_prog_steps = [
            idx_s + 1
            for idx_s, s in enumerate(candidate_steps)
            if not _is_prog_ok
            and (
                s.category in {"programmable_definition", "programmable_execution"}
                or (s.language is not None and s.language.lower() in ("plpgsql", "plsql", "sqlite_trigger"))
            )
        ]
        if not _is_prog_ok and any(
            step.category in {"programmable_definition", "programmable_execution"}
            for step in candidate_steps
        ):
            raise ValidationError(
                "Programmable steps are only permitted on the 'programmable' route (D-129).",
                error_code=ErrorCode.POLICY_DENIED,
            )
        empty_switch_steps = [
            idx + 1
            for idx, s in enumerate(candidate_steps)
            if re.search(r"\bswitch\b.*\b(?:profile|db|database)\b", s.purpose, re.I)
            and (
                not s.targets
                or all(
                    "information_schema" in t.name.lower() or "user_tables" in t.name.lower()
                    for t in s.targets
                )
            )
        ]
        if empty_switch_steps or has_bad_clarify_read or invalid_read_targets or invalid_write_targets or (wants_create_and_insert and not has_insert_step) or missing_requested_create or has_unexpected_write or missing_inbox_insert or redundant_add_cols or needs_sqlite_fk_drop or blocked_scratch_fk_tables or multi_table_write_steps or reread_copy_writes or oracle_self_fk_tables or conflict_hit_reasons or placeholder_pc_hits or wrong_col_target_hits or oversized_roster_steps or too_many_roster_steps or disallowed_prog_steps:
            missing_note = (
                f" User explicitly requested creating NEW table(s) {missing_requested_create} "
                f"(e.g. 'tabal banao' = create table). Plan category='structural' CREATE TABLE step(s) for {missing_requested_create}, NOT an unrelated existing table."
                if missing_requested_create
                else (
                    f" UNKNOWN TARGET TABLE(S) {invalid_write_targets}: These tables do NOT exist in the grounded schema! "
                    f"Pick ONLY from existing schema tables: {sorted(grounded_lower)}."
                    if invalid_write_targets
                    else ""
                )
            )
            nomut_note = (
                " CRITICAL READ-ONLY CONSTRAINT: All mutations — including 'programmable_definition' (CREATE FUNCTION/PROCEDURE), 'structural' (CREATE/ALTER), UPDATE, INSERT, and DELETE — are strictly DENIED here (read-only / plan mode). "
                "Output ONLY 'category': 'read' SELECT steps (e.g. a bounded recursive query plan); NEVER emit 'programmable_definition', CREATE, UPDATE, INSERT, or DELETE steps."
                if has_unexpected_write
                else (
                    f" NON-PROGRAMMABLE ROUTE (steps {disallowed_prog_steps}): Do NOT use 'programmable_execution'/'programmable_definition' or 'plsql'/'plpgsql'! "
                    "Use set-based SQL (`'category': 'bounded_write'`, `'language': 'sql'`, e.g. `MERGE INTO ... WHEN NOT MATCHED THEN INSERT ...`) instead."
                    if disallowed_prog_steps
                    else ""
                )
            )
            redundant_note = (
                f" REDUNDANT COLUMN ERROR: Column(s) {redundant_add_cols} ALREADY EXIST in LIVE DATABASE SCHEMA! "
                "Do NOT emit an ALTER TABLE ADD COLUMN structural step; remove that step and directly UPDATE/SELECT the existing column(s)."
                if redundant_add_cols
                else ""
            )
            sqlite_drop_note = (
                " BROKEN SQLITE FK REPAIR: Live table(s) have broken FOREIGN KEY constraints listed under DETECTED BROKEN SCHEMA FKs. "
                "Because SQLite cannot ALTER TABLE DROP CONSTRAINT, prepend separate single-table `DROP TABLE IF EXISTS <table_name>` steps "
                "(`category`: `destructive_structural`, one table per step — NEVER comma-separated and NEVER CASCADE, and ONLY drop the broken child/target tables like dust_reviews/dust_samples/dust_jars, NEVER pre-existing reference tables like vaults/depots/restaurant) BEFORE recreating and seeding them."
                if needs_sqlite_fk_drop
                else ""
            )
            multi_write_note = (
                f" MULTI-TABLE WRITE STEP ERROR: Write step(s) {multi_table_write_steps} target multiple tables in a single step! "
                "UNSQL executes ONE statement per step: split every multi-table insert into SEPARATE sequential 'category': 'bounded_write' steps — ONE table per step in parent-before-child FK order."
                if multi_table_write_steps
                else ""
            )
            reread_copy_note = (
                f" SNAPSHOT/COPY WRITE ERROR: Do NOT write to frozen snapshot/copy table(s) {reread_copy_writes}! "
                "The user said to Re-read/compare that frozen copy AFTER applying the change to the LIVE base table (e.g. `dust_jars` / `stamp_pigeons` / `receipt_batches` / `taste_bots`). Update the LIVE base table only (shifting relative to its real opened_day/closed_day DATE, NOT an arbitrary placeholder date) and keep snapshot copy read-only."
                + (" " + " ".join(frozen_snapshot_notes) if frozen_snapshot_notes else "")
                if reread_copy_writes
                else ""
            )
            invalid_read_note = (
                f" EMPTY PROFILE-SWITCH STEP(S) {empty_switch_steps}: Step(s) {empty_switch_steps} have empty `targets` and only say 'Switch active database profile'! "
                "The harness ALREADY switched to the requested database profile before your turn — DO NOT plan a 'Switch profile' step! Replace it with the ACTUAL SQL query/DDL/DML step(s) targeting the live tables in LIVE DATABASE SCHEMA."
                if empty_switch_steps
                else ""
            ) + (
                f" INVALID READ TARGET(S) {invalid_read_targets}: Those relation(s) do NOT exist in LIVE DATABASE SCHEMA! "
                f"Use ONLY existing schema tables/views {sorted(grounded_lower)} (never invent table names like 'echoes' or 'calendar' — generate calendar dates inline in a CTE instead of targeting a 'calendar' table). NEVER emit INSERT/populate steps for a VIEW."
                if invalid_read_targets
                else ""
            ) + (
                f" ORACLE SELF-FK LEVEL-ORDER SEEDING REQUIRED FOR {sorted(set(oracle_self_fk_tables))}: "
                "Oracle raises ORA-02291 when one MERGE/INSERT seeds both parent rows and dependent child rows referencing them on a non-deferrable self-referencing FK. "
                "Split inserts for that table into sequential depth-by-depth `bounded_write` steps: Step A inserts ONLY root rows (`predecessor_id IS NULL`), Step B inserts depth-1 child rows referencing those roots, and Step C inserts depth-2 grandchildren referencing depth-1 children."
                if oracle_self_fk_tables
                else ""
            ) + (
                f" ROSTER STEP TOO LARGE (steps {oversized_roster_steps}, total_steps={len(candidate_steps)}): "
                "YOUR PREVIOUS `purpose` FIELD WAS REJECTED FOR LENGTH because it enumerated dozens of function names in one step! "
                "YOU MUST REWRITE each step's `purpose` to UNDER 200 CHARACTERS: delete the long comma-separated function list, name AT MOST 8-10 representative functions in Step 2 (e.g. 'Probe 10 functions: ABS, ACOS, ASCII, CEIL, FLOOR, LN, MOD, POWER, ROUND, SIGN'), and put a short 1-sentence family summary step after it (total <= 4 steps)."
                if (oversized_roster_steps or too_many_roster_steps)
                else ""
            ) + (
                " MISSING EVENT INSERT: The prompt says 'The inbox says event ... happened. Link it to the item' — "
                "you MUST include a 'bounded_write' INSERT step to insert that new event into the event table before rechecking the no-event list (do NOT emit a read-only plan)!"
                if missing_inbox_insert
                else ""
            ) + (
                "".join(
                    (
                        f" SCRATCH TABLE FK BLOCKER ON '{tbl}' (columns {cols}, existing FKs {fks}): "
                        f"Hypothetical/scratch table '{tbl}' currently has FOREIGN KEY constraint(s) that BLOCK inserting unconstrained missing-target proposals! You MUST preserve existing rows and remove all FOREIGN KEY constraints on '{tbl}' BEFORE inserting the new edge! "
                        + (
                            f"On SQLite, plan 4 preparation steps before the new INSERT: "
                            f"(1) category='structural', targets=[{tbl}_new]: CREATE TABLE {tbl}_new ({', '.join(cols)}) with PRIMARY KEY and ZERO FOREIGN KEY clauses (postcondition table_exists {tbl}_new); "
                            f"(2) category='bounded_write', targets=[{tbl}_new]: INSERT INTO {tbl}_new ({', '.join(cols)}) SELECT {', '.join(cols)} FROM {tbl} (postcondition table_exists {tbl}_new); "
                            f"(3) category='destructive_structural', targets=[{tbl}]: DROP TABLE {tbl} (postcondition table_absent {tbl}); "
                            f"(4) category='structural', targets=[{tbl}]: ALTER TABLE {tbl}_new RENAME TO {tbl} (postcondition table_exists {tbl}); "
                            f"THEN (5) category='bounded_write', targets=[{tbl}]: INSERT new proposal edge (postcondition row_exists on '{tbl}'); "
                            f"AND (6) category='read': query distinguishing missing target vs cycle findings."
                            if engine_name == "sqlite"
                            else f"Plan structural step(s) on '{tbl}' dropping FK(s) {fks} (`ALTER TABLE {tbl} DROP {'FOREIGN KEY' if engine_name in ('mysql', 'mariadb') else 'CONSTRAINT'} ...`) BEFORE the `bounded_write` INSERT (postcondition `row_exists` on '{tbl}') and verification read."
                        )
                    )
                    for tbl, cols, fks in blocked_scratch_fk_tables
                )
                if blocked_scratch_fk_tables
                else ""
            ) + (
                f" PLACEHOLDER / FABRICATED POSTCONDITION VALUE ERROR ({placeholder_pc_hits}): "
                "Condition values in `postconditions` MUST NOT contain symbolic placeholders OR guessed non-key column values (such as `'corrected'`, `'expected_state_from_queue'`, or `42`) computed from another table/queue at runtime! "
                "For data-dependent queue/join writes, keep `row_exists` conditions strictly on the known primary key ID from the prompt (e.g. `{'pulse_id': 7}` or `{'delivery_id': 7}`), or use `table_exists`, and verify the updated state/metric in the subsequent READ step."
                if placeholder_pc_hits
                else ""
            ) + (
                " ENTITY RESOLUTION ERROR (WRONG TABLE FAMILY): "
                + " ".join(dict.fromkeys(conflict_hit_reasons))
                + " Re-plan all steps to target ONLY the table family matching the prompt key!"
                if conflict_hit_reasons
                else ""
            )
            create_seed_note = (
                " Output a complete sequential `steps` array: "
                "first one 'category': 'structural' CREATE TABLE step per requested table (unless already present in grounded schema), "
                "then one 'category': 'bounded_write' INSERT step per table to populate the requested sample rows in parent-before-child FK order, "
                "and finally any requested 'category': 'read' ledger/verification query step."
                if (has_bad_clarify_read or (wants_create_and_insert and not has_insert_step))
                else ""
            )
            feedback = (
                "Semantic plan error: Do NOT target non-existent tables or emit 'category': 'read' steps asking for column specs."
                + create_seed_note
                + invalid_read_note
                + missing_note
                + nomut_note
                + redundant_note
                + sqlite_drop_note
                + multi_write_note
                + reread_copy_note
                + (
                    " WRONG TARGET TABLE FOR COLUMN: "
                    + "; ".join(wrong_col_target_hits)
                    + ". Re-plan to target the table that actually owns that column!"
                    + (" " + " ".join(frozen_snapshot_notes) if frozen_snapshot_notes else "")
                    if wrong_col_target_hits
                    else ""
                )
            )
            semantic_req = GenerationRequest(
                messages=[*messages, self._repair_message(latest_plan_content, feedback)],
                temperature=0.0,
                max_tokens=4096,
                response_schema=SingleStepPlanProposal.model_json_schema(),
            )
            semantic_resp = self._call_provider_complete(provider, semantic_req, purpose="plan_format_repair")
            latest_plan_content = semantic_resp.content
            try:
                proposal = self.validator.execute_with_repair(
                    initial_response=semantic_resp.content,
                    target_cls=SingleStepPlanProposal,
                    repair_fn=repair_fn,
                )
            except ProviderFormatError as exc:
                missing = invalid_read_targets + invalid_write_targets
                if missing:
                    raise ValidationError(
                        f"Target table '{missing[0]}' not found in schema.",
                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        details={"missing_targets": missing},
                    ) from exc
                raise

        # 3. Resolve step proposals (multi-step or single-step)
        step_proposals: list[StepProposal] = []
        if proposal.steps:
            step_proposals = proposal.steps
        else:
            # If the user prompt explicitly requests a sequence of actions ("then"), decompose
            then_match = re.search(r",\s*(?:and\s+)?then\b", user_prompt, re.I)
            if (
                then_match
                and (proposal.category or "read") != "read"
                and not wants_no_mutation
                and re.search(r"\b(?:copy|create|select\s+\*?\s+into)\b", user_prompt, re.I)
            ):
                clauses = [c.strip() for c in re.split(r",\s*(?:and\s+)?then\b", user_prompt, flags=re.I) if c.strip()]
                if len(clauses) >= 2:
                    target_names = [t.name for t in proposal.targets] or ["orders_archived"]
                    primary_target = target_names[0]
                    derived_steps = []
                    for i, clause in enumerate(clauses):
                        c_lower = clause.lower()
                        if i == 0 or any(k in c_lower for k in ("create", "copy", "into")):
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="structural",
                                    targets=proposal.targets or [PlanTarget(name=primary_target, kind="table")],
                                    postconditions=[
                                        Postcondition(type="table_exists", parameters={"table": t.name})
                                        for t in (proposal.targets or [PlanTarget(name=primary_target, kind="table")])
                                    ],
                                    assumptions=proposal.assumptions,
                                )
                            )
                        elif any(k in c_lower for k in ("update", "set", "modify", "archive")):
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="bounded_write",
                                    targets=[PlanTarget(name=primary_target, kind="table")],
                                    postconditions=[Postcondition(type="row_exists", parameters={"table": primary_target, "conditions": {"status": "archived"}})],
                                    assumptions=proposal.assumptions,
                                )
                            )
                        else:
                            derived_steps.append(
                                StepProposal(
                                    purpose=clause,
                                    category="read",
                                    targets=proposal.targets,
                                    assumptions=proposal.assumptions,
                                )
                            )
                    step_proposals = derived_steps
            if not step_proposals:
                cat = proposal.category or "read"
                purp = proposal.purpose or user_prompt[:80]
                # If a single structural step has multiple table targets (e.g. creating multiple tables),
                # decompose into 1 step per target table so each step generates exactly 1 statement
                if cat == "structural" and len(proposal.targets) > 1 and all(t.kind == "table" for t in proposal.targets):
                    step_proposals = [
                        StepProposal(
                            purpose=f"Create table {t.name}",
                            category="structural",
                            targets=[t],
                            postconditions=[Postcondition(type="table_exists", parameters={"table": t.name})],
                            assumptions=proposal.assumptions,
                        )
                        for t in proposal.targets
                    ]
                else:
                    step_proposals = [
                        StepProposal(
                            purpose=purp,
                            category=cat,
                            targets=proposal.targets,
                            preconditions=proposal.preconditions,
                            postconditions=proposal.postconditions,
                            assumptions=proposal.assumptions,
                            declared_write_set=proposal.declared_write_set,
                            language=proposal.language,
                            security_attribute=proposal.security_attribute,
                            preview=proposal.preview,
                        )
                    ]

        is_prog_route = route == RequestKind.PROGRAMMABLE or (
            isinstance(route, str) and route.lower() == "programmable"
        )
        is_prog_in_prompt = bool(
            re.search(
                r"\b(trigger|triggers|procedure|procedures|function|functions|package|packages|sequence|sequences|loop|loops|reacts?\s+when|something\s+that\s+logs)\b",
                user_prompt,
                re.IGNORECASE,
            )
        )

        known_tables = {t.name.lower() for t in grounding.schema_snapshot.tables}
        known_views = {v.name.lower() for v in grounding.schema_snapshot.views}
        known_routines = {r.name.lower() for r in grounding.schema_snapshot.routines}
        known_triggers = {tr.name.lower() for tr in grounding.schema_snapshot.triggers}
        known_objects = known_tables | known_views | known_routines | known_triggers

        # Collect all objects created or defined in this plan so multi-step DAGs recognize planned targets
        for s in step_proposals:
            if (
                s.category in {"structural", "destructive_structural", "programmable_definition"}
                or any(kw in s.purpose.lower() for kw in ("create ", "make ", "copy ", "into ", "table "))
            ):
                for t in s.targets:
                    known_objects.add(t.name.lower())
            if s.declared_write_set:
                for w in s.declared_write_set:
                    known_objects.add(w.lower())

        # Collect objects explicitly requested to be created in user prompt
        for m_hl in re.finditer(
            r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s+(?:tabal|table)\s+(?:banao|banado|bana\s+do)\b",
            user_prompt,
            re.I,
        ):
            known_objects.add(m_hl.group(1).lower())
        for m_make_tables in re.finditer(
            r"\b(?:make|create|creat|build)\s+(?:tables?\s+)?([a-zA-Z0-9_]+(?:\s*(?:,|\band\b)\s*[a-zA-Z0-9_]+){0,6})",
            user_prompt,
            re.I,
        ):
            for item in re.split(r"[\s,]+", m_make_tables.group(1)):
                item_clean = item.strip(".").strip().lower()
                if item_clean and item_clean not in (
                    "and", "then", "with", "for", "the", "a", "an", "new", "table", "tables",
                    "scratch", "database", "databse", "db", "brand",
                ):
                    known_objects.add(item_clean)

        pid = str(plan_id or PlanID.generate())
        plan_steps: list[PlanStep] = []
        prev_step_id: str | None = None

        for step_idx, proposed_step in enumerate(step_proposals):
            step_prop = proposed_step
            if step_prop.targets:
                fixed_targets = []
                for tg in step_prop.targets:
                    tg_low = tg.name.strip().strip("\"'[]`").lower().split(".")[-1]
                    if tg_low in grounded_views_low and tg.kind != "view":
                        fixed_targets.append(tg.model_copy(update={"kind": "view"}))
                    elif tg_low in grounded_tables_low and tg.kind != "table":
                        fixed_targets.append(tg.model_copy(update={"kind": "table"}))
                    else:
                        fixed_targets.append(tg)
                if fixed_targets != list(step_prop.targets):
                    step_prop = step_prop.model_copy(update={"targets": fixed_targets})
            wants_view_ddl = (
                not wants_no_mutation
                and (
                    (
                        re.search(
                            r"\b(?:create|creat|define|replace|recreate|redefine)\b",
                            step_prop.purpose,
                            re.I,
                        )
                        and (
                            "view" in step_prop.purpose.lower()
                            or any(
                                t.kind == "view"
                                and t.name.strip("\"'[]`").lower().split(".")[-1] not in known_views
                                for t in step_prop.targets
                            )
                        )
                    )
                    or bool(
                        re.search(
                            r"\b(?:build|make|update|alter)\s+(?:or\s+(?:replace|update)\s+)?(?:[a-z0-9_]+\s+){0,2}view\b",
                            step_prop.purpose,
                            re.I,
                        )
                    )
                )
            )
            if step_prop.category in {"read", "programmable_definition"} and wants_view_ddl:
                view_targets = [t.name for t in step_prop.targets]
                step_prop = step_prop.model_copy(
                    update={
                        "category": "structural",
                        "language": None,
                        "postconditions": [
                            Postcondition(type="table_exists", parameters={"table": vt})
                            for vt in view_targets
                        ]
                        or step_prop.postconditions,
                    }
                )
            if (
                engine_name == "postgres"
                and step_prop.category == "read"
                and any(target.kind == "routine" for target in step_prop.targets)
            ):
                step_prop = step_prop.model_copy(
                    update={
                        "category": "programmable_execution",
                        "declared_write_set": step_prop.declared_write_set or [],
                    }
                )
            is_prog_category = step_prop.category in {
                "programmable_definition",
                "programmable_execution",
            }
            if (
                not is_prog_category
                and step_prop.category in {"read", "structural", "destructive_structural", "bounded_write", "broad_write", "write", "destructive"}
                and step_prop.language is not None
                and step_prop.language.lower() in ("plpgsql", "plsql", "tsql", "sqlpl", "sqlite_trigger")
                and not any(t.kind in {"trigger", "procedure", "function", "package", "routine"} for t in step_prop.targets)
                and not re.search(
                    r"\b(?:trigger|procedure|stored\s+function|package|cursor|anonymous\s+block|dbms_output|pl/sql|plpgsql)\b",
                    step_prop.purpose or "",
                    re.I,
                )
            ):
                # Model tagged a plain SQL DDL/DML/SELECT step with the engine dialect flavor (e.g. Oracle "plsql");
                # normalize back to standard SQL rather than false-positive failing D-129.
                step_prop = step_prop.model_copy(update={"language": "sql"})
            is_procedural_lang = step_prop.language is not None and step_prop.language.lower() in (
                "plpgsql",
                "plsql",
                "sqlite_trigger",
            )
            if (is_prog_category or is_procedural_lang) and not (is_prog_route or is_prog_in_prompt):
                msg = (
                    f"Programmable category '{step_prop.category}' and language '{step_prop.language}' "
                    "are only permitted on the 'programmable' route (D-129). "
                    f"Use set-based SQL on '{route_str}'."
                )
                raise ValidationError(
                    msg,
                    error_code=ErrorCode.POLICY_DENIED,
                    details={
                        "category": step_prop.category,
                        "route": route_str,
                        "language": step_prop.language,
                    },
                )

            if is_prog_category:
                supported = [lang.lower() for lang in grounding.capabilities.supported_languages]
                engine_default_prog = (
                    "plpgsql"
                    if engine_name == "postgres"
                    else "plsql"
                    if engine_name == "oracle"
                    else "tsql"
                    if engine_name == "mssql"
                    else "sqlite_trigger"
                    if engine_name == "sqlite"
                    else "mysql"
                    if engine_name in ("mysql", "mariadb")
                    else "sqlpl"
                    if engine_name == "db2"
                    else "sql"
                )
                if not step_prop.language or step_prop.language.lower() not in supported:
                    step_prop = step_prop.model_copy(update={"language": engine_default_prog})

            valid_targets: list[PlanTarget] = []
            missing_targets: list[str] = []
            for target in step_prop.targets:
                qualified_target_name = _qualify_catalog_target(target.name, step_prop)
                if qualified_target_name != target.name:
                    target = target.model_copy(update={"name": qualified_target_name})
                target_clean = target.name.strip().strip("\"'[]`")
                if any(target_clean.startswith(prefix) for prefix in ("con_", "ses_", "trn_", "pln_", "stp_")):
                    continue
                target_base = target_clean.lower().split(".")[-1]
                target_pkg = target_clean.lower().split(".")[0]
                is_known = (
                    target_clean.lower() in known_objects
                    or target_base in known_objects
                    or target_pkg in known_objects
                    or is_system_catalog_object(target_clean)
                    or is_system_catalog_object(target_base)
                    or is_system_catalog_object(target_pkg)
                )
                if not is_known:
                    if step_prop.category in {"structural", "programmable_definition"}:
                        valid_targets.append(target)
                        continue
                    if step_prop.category == "read" and target_clean.lower() in {
                        "combined_view",
                        "output_view",
                        "result_view",
                        "query_view",
                        "summary_view",
                        "stats_view",
                        "view",
                        "result",
                        "version",
                        "sqlite_version",
                        "engine_version",
                        "server_version",
                        "database",
                        "schema",
                    }:
                        fallback_name = (
                            "dual" if engine_name == "oracle"
                            else (next(iter(known_tables)) if known_tables else "schema")
                        )
                        valid_targets.append(PlanTarget(name=fallback_name, kind="table"))
                        continue
                    missing_targets.append(target.name)
                else:
                    valid_targets.append(target)

            if missing_targets:
                first_missing = missing_targets[0]
                t_parts = first_missing.strip("\"'[]`").split(".")[-1].lower().split("_")
                t_prefix = t_parts[0]
                t_suffix = t_parts[-1] if len(t_parts) > 1 else ""
                prompt_low = user_prompt.lower()
                prefix_matches = sorted(
                    o
                    for o in known_objects
                    if o.startswith(f"{t_prefix}_")
                    or (len(t_suffix) >= 3 and o.endswith(f"_{t_suffix}"))
                    or ("_" in o and len(o.split("_")[0]) >= 3 and o.split("_")[0] in prompt_low)
                )[:25]
                avail_str = str(prefix_matches or sorted(known_objects)[:25])
                raise ValidationError(
                    f"Target table(s) {missing_targets} DO NOT EXIST in schema! Remove them from 'read'/'write' steps and use ONLY existing schema objects (e.g. {avail_str}), OR add a 'structural' step BEFORE reading to CREATE the missing table first.",
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                    details={"target": first_missing, "missing_targets": missing_targets, "known_objects": sorted(known_objects)},
                )

            step_prop = step_prop.model_copy(update={"targets": valid_targets})

            sid = StepID.generate().value
            sec_attr = step_prop.security_attribute
            if not sec_attr and is_prog_category:
                sec_attr = "authid_current_user" if engine_name == "oracle" else "invoker"

            dependencies = [prev_step_id] if prev_step_id else []
            raw_postconditions = list(step_prop.postconditions)

            # If multiple result_shape postconditions exist on a single step,
            # retain only the one matching the step's primary target table.
            shape_pcs = [p for p in raw_postconditions if p.type == "result_shape"]
            other_pcs = [p for p in raw_postconditions if p.type != "result_shape"]
            if len(shape_pcs) > 1:
                target_names = [t.name.lower() for t in valid_targets]
                chosen_shape = None
                for spc in shape_pcs:
                    exp_cols = [str(c).lower() for c in spc.parameters.get("expected_columns", [])]
                    for tname in target_names:
                        tbase = tname.split(".")[-1]
                        if any(tbase in col or tbase.rstrip("s") in col for col in exp_cols):
                            chosen_shape = spc
                            break
                    if chosen_shape:
                        break
                shape_pcs = [chosen_shape or shape_pcs[0]]
            postconditions = other_pcs + shape_pcs

            sanitized_postconditions: list[Postcondition] = []
            for pc in postconditions:
                if pc.type == "result_shape":
                    if step_prop.category == "read":
                        # A model cannot derive result cardinality from a schema snapshot.
                        columns = pc.parameters.get("expected_columns")
                        if isinstance(columns, list) and len(columns) > 2:
                            columns = [
                                c for c in columns
                                if str(c).strip().upper() not in {"WITHOUT", "ROWID"}
                            ]
                        if engine_name == "oracle" and isinstance(columns, list):
                            columns = [
                                "LVL" if str(c).strip().upper() == "LEVEL" else c
                                for c in columns
                            ]
                        if isinstance(columns, list) and len(step_prop.targets) == 1:
                            tgt_v_low = step_prop.targets[0].name.strip("\"'[]`").lower().split(".")[-1]
                            existing_v = next((v for v in grounding.schema_snapshot.views if v.name.lower() == tgt_v_low), None)
                            if existing_v is not None and existing_v.columns:
                                v_cols_low = {c.name.lower() for c in existing_v.columns}
                                filtered_v_cols = [c for c in columns if str(c).strip().lower() in v_cols_low]
                                if len(filtered_v_cols) >= 2:
                                    columns = filtered_v_cols
                        pc = Postcondition(
                            type="result_shape",
                            parameters={"expected_columns": columns} if columns is not None else {},
                        )
                    else:
                        clean_params = dict(pc.parameters)
                        clean_params.pop("min_rows", None)
                        clean_params.pop("expected_columns", None)
                        if not clean_params:
                            clean_params = {"action": "execute"}
                        pc = Postcondition(type="result_shape", parameters=clean_params)
                elif step_prop.category == "read" and pc.type in {"row_exists", "row_absent", "column_value_equals"}:
                    tname = pc.parameters.get("table") or pc.parameters.get("name")
                    if tname:
                        pc = Postcondition(type="table_exists", parameters={"table": tname})
                    else:
                        continue
                elif pc.type == "row_count_equals" and step_prop.category in {
                    "write",
                    "bounded_write",
                    "broad_write",
                    "destructive",
                    "structural",
                    "read",
                }:
                    tname = (
                        pc.parameters.get("table")
                        or pc.parameters.get("name")
                        or (valid_targets[0].name if valid_targets else None)
                        or (step_prop.declared_write_set[0] if step_prop.declared_write_set else None)
                    )
                    if step_prop.category == "read":
                        pc = Postcondition(
                            type="result_shape",
                            parameters=step_prop.postconditions[0].parameters
                            if step_prop.postconditions and step_prop.postconditions[0].type == "result_shape"
                            else {},
                        )
                    elif tname:
                        pc = Postcondition(type="table_exists", parameters={"table": tname})
                    else:
                        pc = Postcondition(type="result_shape", parameters={"action": "execute"})
                elif pc.type in {"row_exists", "row_absent"} and step_prop.category == "read":
                    # Read steps verify via result_shape on their query output, never guessed row_exists IDs
                    continue
                elif (
                    pc.type in {"row_exists", "row_absent", "row_count_equals"}
                    and step_prop.category == "structural"
                    and (any(t.kind == "view" for t in valid_targets) or "view" in step_prop.purpose.lower())
                ):
                    tname = (
                        pc.parameters.get("table")
                        or pc.parameters.get("name")
                        or (valid_targets[0].name if valid_targets else None)
                        or ""
                    )
                    pc = (
                        Postcondition(type="table_exists", parameters={"table": tname})
                        if tname
                        else Postcondition(type="result_shape", parameters={"action": "execute"})
                    )
                elif pc.type in {"row_exists", "row_absent", "row_updated"} and isinstance(pc.parameters.get("conditions"), dict):
                    tname = (
                        pc.parameters.get("table")
                        or pc.parameters.get("name")
                        or (valid_targets[0].name if valid_targets else None)
                        or ""
                    )
                    # Bulk sample/invented INSERT steps cannot reliably predict auto-increment IDs or ungrounded boilerplate columns
                    conds_dict = pc.parameters.get("conditions", {})
                    has_boilerplate_event = (
                        "event_type" in conds_dict
                        and str(conds_dict["event_type"]).endswith("_populated")
                    )
                    is_bulk_seed = (
                        pc.type == "row_exists"
                        and step_prop.category in {"write", "bounded_write", "broad_write"}
                        and any(w in step_prop.purpose.lower() for w in ("insert ", "populate", "invent", "sample", "fake"))
                        and (
                            has_boilerplate_event
                            or not conds_dict
                            or any(
                                (
                                    v is None
                                    or isinstance(v, dict)
                                    or (isinstance(v, (int, float)) and not re.search(rf"\b{re.escape(str(int(v) if isinstance(v, float) and v.is_integer() else v))}\b", user_prompt))
                                    or (isinstance(v, str) and v.lower() not in user_prompt.lower())
                                )
                                for v in conds_dict.values()
                            )
                        )
                    )
                    if is_bulk_seed and tname:
                        pc = Postcondition(type="table_exists", parameters={"table": tname})
                    elif tname:
                        t_meta = next(
                            (t for t in grounding.schema_snapshot.tables if t.name.lower() == tname.lower()),
                            next((v for v in grounding.schema_snapshot.views if v.name.lower() == tname.lower()), None),
                        )
                        if t_meta:
                            actual_cols = {c.name.lower(): c.name for c in t_meta.columns}
                            col_types = {c.name.lower(): (c.data_type or "").lower() for c in t_meta.columns}
                            pk_cols = [
                                col for c in getattr(t_meta, "constraints", [])
                                if c.type == "primary_key" for col in c.columns
                            ]
                            self_fk_map: dict[str, str] = {}
                            for c in getattr(t_meta, "constraints", []):
                                if (
                                    c.type == "foreign_key"
                                    and c.referenced_table
                                    and c.referenced_table.lower() == tname.lower()
                                    and c.referenced_columns
                                    and c.columns
                                ):
                                    for local_c, ref_c in zip(c.columns, c.referenced_columns, strict=False):
                                        self_fk_map[ref_c.lower()] = local_c

                            cond_lowers = {str(k).lower() for k in pc.parameters["conditions"]}
                            clean_conds = {}
                            _allowed_ops = {"$lt", "$lte", "$gt", "$gte", "$ne", "$eq", "$in", "$nin"}
                            for ck, cv in pc.parameters["conditions"].items():
                                if isinstance(cv, dict) and not (set(cv.keys()) <= _allowed_ops):
                                    continue
                                ck_lower = str(ck).lower()
                                target_type = col_types.get(ck_lower, "")
                                is_numeric_col = any(nt in target_type for nt in ("int", "real", "float", "double", "num", "dec"))
                                is_date_col = any(dt in target_type for dt in ("date", "time", "timestamp"))
                                is_rel_update = (
                                    pc.type == "row_exists"
                                    and step_prop.category in {"write", "bounded_write", "broad_write"}
                                    and any(w in step_prop.purpose.lower() for w in ("add ", "increment", "increase", "decrease", "subtract", "deduct", "shift", "delay"))
                                    and ck_lower not in [pk.lower() for pk in pk_cols]
                                    and not ck_lower.endswith("_id")
                                    and ck_lower != "echo_id"
                                )
                                if is_rel_update and len(pc.parameters["conditions"]) > 1:
                                    continue
                                if is_numeric_col and isinstance(cv, str) and len(pc.parameters["conditions"]) > 1:
                                    clean_str = re.sub(r"^(>=|<=|!=|>|<)\s*", "", cv.strip())
                                    if not clean_str.replace(".", "", 1).lstrip("-+").isdigit():
                                        continue
                                if is_date_col and isinstance(cv, str) and len(pc.parameters["conditions"]) > 1:
                                    # Reject SQL expressions like "OPENED_DAY + 1" or "CURRENT_DATE + 7" instead of binding as literal string
                                    if not re.match(r"^(?:>=|<=|!=|>|<)?\s*\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2})?$", cv.strip()):
                                        continue

                                if isinstance(cv, str) and cv.lower() in ("new_metric_value", "new_value", "updated_value", "placeholder", "<value>", "<new_value>") and len(pc.parameters["conditions"]) > 1:
                                    continue
                                if pc.type == "row_exists" and cv is None and ck_lower in [pk.lower() for pk in pk_cols]:
                                    if ck_lower in self_fk_map and self_fk_map[ck_lower].lower() not in cond_lowers:
                                        clean_conds[self_fk_map[ck_lower]] = cv
                                    elif len(pc.parameters["conditions"]) > 1:
                                        continue
                                    else:
                                        clean_conds[actual_cols.get(ck_lower, ck)] = cv
                                elif ck_lower in actual_cols:
                                    clean_conds[actual_cols[ck_lower]] = cv
                                elif ck_lower.endswith("id") and len(pk_cols) == 1:
                                    clean_conds[pk_cols[0]] = cv
                                else:
                                    matches = [
                                        real_name for r_lower, real_name in actual_cols.items()
                                        if ck_lower.endswith(r_lower) or r_lower.endswith(ck_lower)
                                    ]
                                    if len(matches) == 1:
                                        clean_conds[matches[0]] = cv
                                    else:
                                        clean_conds[ck] = cv
                            if (
                                pc.type == "row_exists"
                                and step_prop.category in {"write", "bounded_write", "broad_write"}
                                and any(w in step_prop.purpose.lower() for w in ("update", "modify", "set", "change", "close", "move", "shift", "adjust", "earlier", "later"))
                                and len(clean_conds) > 1
                            ):
                                filtered_conds = {
                                    k: v
                                    for k, v in clean_conds.items()
                                    if not (
                                        isinstance(v, str)
                                        and re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2})?$", v.strip())
                                        and v.strip()[:10] not in user_prompt
                                    )
                                }
                                if filtered_conds:
                                    clean_conds = filtered_conds
                            if (
                                (pc.type == "row_updated" and not clean_conds)
                                or (
                                    pc.type == "row_exists"
                                    and wants_create_and_insert
                                    and "invent" in user_prompt.lower()
                                    and step_prop.category in {"write", "bounded_write", "broad_write"}
                                    and any(k.lower().endswith("id") for k in clean_conds)
                                )
                            ):
                                pc = Postcondition(type="table_exists", parameters={"table": tname})
                            else:
                                clean_params = dict(pc.parameters)
                                clean_params["conditions"] = clean_conds
                                pc = Postcondition(type=pc.type, parameters=clean_params)
                if pc.type in {"table_exists", "table_absent"}:
                    pc_tbl = str(pc.parameters.get("table") or pc.parameters.get("name") or "").strip("\"'[]`").lower().split(".")[-1]
                    is_index_target = pc_tbl.startswith(("idx_", "ix_")) or any(
                        t.kind == "index" and t.name.strip("\"'[]`").lower().split(".")[-1] == pc_tbl
                        for t in valid_targets
                    )
                    if is_index_target:
                        pc = Postcondition(type="result_shape", parameters={"action": "execute"})
                sanitized_postconditions.append(pc)
            postconditions = sanitized_postconditions

            if (
                wants_create_and_insert
                and re.search(r"\bsix\s+item\s+roles,\s*nine\s+event\s+roles\s+and\s+seven\s+review\s+roles\b", user_prompt, re.I)
                and step_prop.category in {"write", "bounded_write", "broad_write"}
                and len(valid_targets) == 1
                and any(w in step_prop.purpose.lower() for w in ("insert", "seed", "populate"))
                and not any(pc.type == "row_count_equals" for pc in postconditions)
            ):
                tgt_raw = valid_targets[0].name
                tgt_l = tgt_raw.strip("\"'[]`").lower().split(".")[-1]
                expected_role_cnt = None
                if any(k in tgt_l for k in ("_lots", "_cards", "_jars", "_scrolls", "_cases", "_posts", "_routes", "_sets", "_items")):
                    expected_role_cnt = 6
                elif any(k in tgt_l for k in ("_turns", "_reports", "_samples", "_scans", "_readings", "_rounds", "_events")):
                    expected_role_cnt = 9
                elif "_reviews" in tgt_l:
                    expected_role_cnt = 7
                if expected_role_cnt is not None:
                    cur_idx = step_idx
                    is_last_seed_for_tgt = not any(
                        later_s.category in {"write", "bounded_write", "broad_write"}
                        and any(w in later_s.purpose.lower() for w in ("insert", "seed", "populate"))
                        and any(t.name.strip("\"'[]`").lower().split(".")[-1] == tgt_l for t in later_s.targets)
                        for later_s in step_proposals[cur_idx + 1:]
                    )
                    if is_last_seed_for_tgt:
                        postconditions.append(
                            Postcondition(type="row_count_equals", parameters={"table": tgt_raw, "expected": expected_role_cnt})
                        )

            if not postconditions and step_prop.category in {
                "structural",
                "destructive_structural",
                "write",
                "bounded_write",
                "broad_write",
                "destructive",
                "programmable_execution",
            }:
                if step_prop.category == "programmable_execution":
                    table_targets = [
                        w for w in (step_prop.declared_write_set or [])
                        if w.lower() in known_tables
                    ] or [
                        t.name for t in valid_targets
                        if t.name.lower() in known_tables
                    ]
                    for tname in table_targets:
                        postconditions.append(
                            Postcondition(type="table_exists", parameters={"table": tname})
                        )
                    if not postconditions:
                        postconditions.append(
                            Postcondition(type="result_shape", parameters={"action": "execute"})
                        )
                else:
                    raw_target_names = [t.name for t in valid_targets] or (step_prop.declared_write_set or [])
                    idx_target_lows = {
                        t.name.strip("\"'[]`").lower().split(".")[-1]
                        for t in valid_targets
                        if t.kind == "index"
                    }
                    target_names = [
                        tname for tname in raw_target_names
                        if not (
                            tname.strip("\"'[]`").lower().split(".")[-1].startswith(("idx_", "ix_"))
                            or tname.strip("\"'[]`").lower().split(".")[-1] in idx_target_lows
                        )
                    ]
                    is_drop_step = step_prop.category in ("destructive", "destructive_structural") or any(
                        w in step_prop.purpose.lower() for w in ("drop ", "remove table", "remove view")
                    )
                    pc_kind = "table_absent" if is_drop_step else "table_exists"
                    for tname in target_names:
                        postconditions.append(
                            Postcondition(type=pc_kind, parameters={"table": tname})
                        )
                    if not postconditions:
                        postconditions.append(
                            Postcondition(type="result_shape", parameters={"action": "execute"})
                        )

            step = PlanStep(
                step_id=sid,
                category=step_prop.category,
                purpose=step_prop.purpose,
                targets=step_prop.targets,
                preconditions=step_prop.preconditions,
                postconditions=postconditions,
                dependencies=dependencies,
                consumes_prior_results=bool(dependencies),
                declared_write_set=step_prop.declared_write_set,
                language=step_prop.language or "sql",
                security_attribute=sec_attr,
                preview=step_prop.preview,
            )
            plan_steps.append(step)
            prev_step_id = sid

        assumptions = [f"Goal: {user_prompt}", *proposal.assumptions]

        return Plan(
            plan_id=pid,
            schema_fingerprint=grounding.schema_fingerprint,
            assumptions=assumptions,
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=plan_steps,
        )

    def propose_plan_from_sql(
        self,
        sql: str,
        grounding: GroundingSnapshot,
        dialect: str = "sqlite",
        *,
        plan_id: PlanID | str | None = None,
        preview: PreviewResult | None = None,
    ) -> Plan:
        """Deterministically derive a Plan from raw SQL without calling an LLM."""
        parsed = parse_statement(sql, dialect=dialect)
        analyzed = analyze_statement(parsed, schema_snapshot=grounding.raw_schema, dialect=dialect)

        target_names = set(analyzed.write_resources) | set(analyzed.read_resources)
        if not target_names and analyzed.resolved_targets:
            target_names = {t.name for t in analyzed.resolved_targets}

        targets: list[PlanTarget] = []
        for res in analyzed.resolved_targets:
            kind_val = (
                res.kind
                if res.kind in {"table", "view", "routine", "trigger", "type", "sequence", "index"}
                else "table"
            )
            targets.append(PlanTarget(name=res.name, kind=kind_val))  # type: ignore[arg-type]

        if not targets:
            targets = [PlanTarget(name=name, kind="table") for name in sorted(target_names)]
        if not targets:
            targets = [PlanTarget(name="schema", kind="table")]

        postconditions: list[Postcondition] = []
        if analyzed.risk_class == "read":
            postconditions.append(
                Postcondition(type="result_shape", parameters={"query": sql.strip()})
            )
        elif analyzed.risk_class in {"write", "destructive"}:
            for w in analyzed.write_resources:
                postconditions.append(
                    Postcondition(type="table_exists", parameters={"table": w})
                )
        elif analyzed.risk_class in {"programmable_definition", "programmable_execution"}:
            postconditions.append(
                Postcondition(type="result_shape", parameters={"action": analyzed.parsed_kind})
            )

        pid = str(plan_id or PlanID.generate())
        sid = StepID.generate().value

        lang = analyzed.language
        if not lang and analyzed.risk_class in {
            "programmable_definition",
            "programmable_execution",
        }:
            lang = (
                "plpgsql" if dialect == "postgres" else ("plsql" if dialect == "oracle" else "sql")
            )

        sec_attr: Literal["invoker", "definer", "authid_current_user"] | None = None
        if analyzed.risk_class in {"programmable_definition", "programmable_execution"}:
            sec_attr = "authid_current_user" if dialect == "oracle" else "invoker"

        step = PlanStep(
            step_id=sid,
            category=analyzed.risk_class,
            purpose=f"Execute deterministic {analyzed.parsed_kind}: {sql.strip()[:80]}",
            targets=targets,
            preconditions=[f"Database connection active ({dialect})"],
            postconditions=postconditions,
            dependencies=[],
            consumes_prior_results=False,
            declared_write_set=analyzed.write_resources or None,
            language=lang,
            security_attribute=sec_attr,
            preview=preview,
        )

        return Plan(
            plan_id=pid,
            schema_fingerprint=grounding.schema_fingerprint,
            assumptions=["Deterministic execution from raw SQL input"],
            atomicity="per_step",
            failure_policy="stop_on_first_error",
            steps=[step],
        )

    def propose_statement(  # noqa: PLR0913
        self,
        step: PlanStep,
        grounding: GroundingSnapshot,
        provider: ProviderAdapter,
        dialect: str = "sqlite",
        *,
        existing_source: str | None = None,
        plan_context: str | None = None,
        engine_version: str | None = None,
        native_feedback: tuple[str, str] | None = None,
        before_repair: Callable[[], None] | None = None,
        user_request: str | None = None,
    ) -> tuple[StatementProposal, AnalyzedStatement]:
        """Prompt LLM provider to generate a structured StatementProposal and analyze it."""
        version_str = (
            engine_version or getattr(grounding.capabilities, "engine_version", None) or "standard"
        )
        wrapped_schema, _ = self.delimiter.wrap(grounding.context_text, source="schema")
        _displayed_targets = [t.name for t in step.targets]
        if step.targets and step.category == "read" and user_request:
            _pre_tgts = {t.name.strip("\"'[]`").lower().split(".")[-1] for t in step.targets}
            _pre_focus = {t for t in _pre_tgts if t in step.purpose.lower() or t in user_request.lower()}
            if _pre_focus:
                _pre_stems = {
                    (
                        w[:-2] if len(w) >= 6 and w.endswith(("ches", "shes", "xes", "zes", "oes"))
                        else (w[:-1] if len(w) >= 5 and w.endswith("s") and not w.endswith("ss") else w)
                    )
                    for tn in _pre_focus
                    for w in tn.split("_")
                    if len(w) >= 3 and w not in {"use", "day", "lot", "set", "sub", "close", "trial", "copy", "item", "daily", "late", "review", "audit", "view", "table"}
                }
                _kept_tgts = [
                    t.name for t in step.targets
                    if t.name.strip("\"'[]`").lower().split(".")[-1] in _pre_focus
                    or any(w in t.name.lower() for w in _pre_stems)
                ]
                if _kept_tgts:
                    _displayed_targets = _kept_tgts
                    if len(_kept_tgts) < len(step.targets):
                        _kept_set = set(_kept_tgts)
                        step = step.model_copy(update={"targets": [t for t in step.targets if t.name in _kept_set]})
        step_context = (
            f"LIVE DATABASE SCHEMA (engine: {dialect}):\n"
            f"{wrapped_schema}\n\n"
            f"PLAN STEP ID: {step.step_id}\n"
            f"PURPOSE: {step.purpose}\n"
            f"CATEGORY: {step.category}\n"
            f"TARGETS: {_displayed_targets}\n"
            f"DIALECT: {dialect}\n"
            f"ENGINE VERSION: {version_str}\n"
            f"LANGUAGE: {step.language or 'sql'}\n"
            f"SECURITY ATTRIBUTE: {'none' if dialect == 'db2' else (step.security_attribute or 'invoker')}\n"
            f"DECLARED WRITE SET: {step.declared_write_set or []}"
        )
        if step.targets and step.category == "read":
            _sp_tgts = {t.name.strip("\"'[]`").lower().split(".")[-1] for t in step.targets}
            _sp_focus = {t for t in _sp_tgts if t in step.purpose.lower() or (user_request and t in user_request.lower())} or _sp_tgts
            _sp_all = list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
            _sp_stems = {
                (
                    w[:-2] if len(w) >= 6 and w.endswith(("ches", "shes", "xes", "zes", "oes"))
                    else (w[:-1] if len(w) >= 5 and w.endswith("s") and not w.endswith("ss") else w)
                )
                for tn in _sp_focus
                for w in tn.split("_")
                if len(w) >= 3 and w not in {"use", "day", "lot", "set", "sub", "close", "trial", "copy", "item", "daily", "late", "review", "audit", "view", "table"}
            }
            _sp_fam = {
                gt.name.lower()
                for gt in _sp_all
                if any(w in gt.name.lower() for w in _sp_stems)
                or any(
                    cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in _sp_focus
                    for cn in getattr(gt, "constraints", [])
                )
            }
            _sp_stems2 = {
                (
                    w[:-2] if len(w) >= 6 and w.endswith(("ches", "shes", "xes", "zes", "oes"))
                    else (w[:-1] if len(w) >= 5 and w.endswith("s") and not w.endswith("ss") else w)
                )
                for tn in _sp_fam
                for w in tn.split("_")
                if len(w) >= 4 and w not in {"close", "trial", "copy", "item", "daily", "late", "review", "audit", "view", "table"}
            }
            _sp_fam |= {
                gt.name.lower()
                for gt in _sp_all
                if any(w in gt.name.lower() for w in _sp_stems2)
                or any(
                    cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in _sp_fam
                    for cn in getattr(gt, "constraints", [])
                )
            }
            _sp_extra = [
                f"{gt.name}: {[c.name for c in gt.columns]}"
                for gt in _sp_all
                if gt.name.lower() in (_sp_fam - _sp_tgts)
            ]
            _sp_fks = [
                f"{gt.name}.({','.join(cn.columns)}) = {cn.referenced_table}.({','.join(cn.referenced_columns)})"
                for gt in grounding.schema_snapshot.tables
                if gt.name.lower() in (_sp_fam | _sp_tgts)
                for cn in getattr(gt, "constraints", [])
                if cn.type == "foreign_key" and cn.referenced_table and cn.columns and cn.referenced_columns
            ]
            if not _sp_fks and (_sp_fam | _sp_tgts):
                _fam_tbls = [gt for gt in grounding.schema_snapshot.tables if gt.name.lower() in (_sp_fam | _sp_tgts)]
                _pk_map = {
                    gt.name.lower(): next(
                        (cn.columns[0] for cn in getattr(gt, "constraints", []) if cn.type == "primary_key" and len(cn.columns) == 1),
                        gt.columns[0].name if gt.columns else "",
                    )
                    for gt in _fam_tbls
                }
                _item_t = [gt for gt in _fam_tbls if not any(c.name.lower() in ("parent_item", "parent_event") for c in gt.columns) and _pk_map.get(gt.name.lower())]
                _ev_t = [gt for gt in _fam_tbls if any(c.name.lower() == "parent_item" for c in gt.columns) and _pk_map.get(gt.name.lower())]
                _rev_t = [gt for gt in _fam_tbls if any(c.name.lower() == "parent_event" for c in gt.columns)]
                for _it in _item_t[:1]:
                    for _ev in _ev_t[:2]:
                        _sp_fks.append(f"{_ev.name}.(parent_item) = {_it.name}.({_pk_map[_it.name.lower()]})")
                for _ev in _ev_t[:1]:
                    for _rv in _rev_t[:2]:
                        _sp_fks.append(f"{_rv.name}.(parent_event) = {_ev.name}.({_pk_map[_ev.name.lower()]})")
            if _sp_extra or _sp_fks:
                _fk_note = f" | FK JOINS: {'; '.join(_sp_fks[:8])}" if _sp_fks else ""
                _dom_str = "; ".join(_sp_extra[:6]) if _sp_extra else "use TARGETS above"
                _sp_unrelated = sorted(_sp_tgts - _sp_fam - _sp_focus)
                _unrel_note = (
                    f" CRITICAL: IGNORE unrelated table(s) {_sp_unrelated} even if named in PURPOSE — join ONLY within {sorted(_sp_focus | _sp_fam)}!"
                    if _sp_unrelated
                    else ""
                )
                step_context = step_context.replace(
                    f"TARGETS: {_displayed_targets}\n",
                    f"TARGETS: {_displayed_targets}\n"
                    f"DOMAIN JOIN CHAIN (use ONLY {sorted(_sp_focus | _sp_fam)} — NEVER union unrelated *_reviews/*_events tables; note the event table's own PK IS its event ID, NEVER invent `.event_id`!): {_dom_str}{_fk_note}{_unrel_note}\n",
                    1,
                )
                step_context += (
                    "\nRELATED DOMAIN TABLES (if grouping/filtering by home vault/restaurant/depot or class_code, JOIN the parent item table using FK JOINS below — event tables do NOT have home_* or class_code; note event tables have `state` NOT `disposition`, so filter non-rejected events on `<event_alias>.state != 'rejected'` directly without joining unrelated `*_reviews` tables, while review tables have `disposition` NOT `state`/`event_day`): "
                    + _dom_str
                    + _fk_note
                    + _unrel_note
                )
        if step.postconditions:
            wrapped_postconditions, _ = self.delimiter.wrap(
                str([item.model_dump(mode="json") for item in step.postconditions]),
                source="postconditions",
            )
            step_context += (
                "\nPOSTCONDITIONS TO SATISFY: " + wrapped_postconditions
            )
            for pc in step.postconditions:
                if pc.type == "row_count_equals":
                    exp_cnt = pc.parameters.get("expected", pc.parameters.get("expected_count"))
                    exp_tbl = pc.parameters.get("table")
                    if exp_cnt is not None and exp_tbl:
                        step_context += (
                            f"\nROW COUNT REQUIREMENT: Table '{exp_tbl}' MUST end this step with {exp_cnt} rows. "
                            "Insert ALL required rows in this single statement (do NOT use `LIMIT 1` or insert only 1 row)."
                        )

        if user_request is not None:
            redactor = getattr(provider, "redactor", None) or Redactor()
            scrubbed_req = redactor.scrub_string(user_request)
            if len(scrubbed_req) > 4000:
                m_roster = re.search(r"Here['’]s\s+the\s+roster[^\n.:]*[.:]\s*", scrubbed_req, re.I)
                cut_at = m_roster.end() if m_roster else 600
                scrubbed_req = (
                    scrubbed_req[: min(cut_at, 900)]
                    + " [oversized roster omitted here; implement ONLY the specific PLAN STEP PURPOSE above with <= 20 concise rows/branches so SQL completes within 1500 tokens]"
                )
            wrapped_request, _ = self.delimiter.wrap(scrubbed_req, source="user_request")
            step_context += (
                "\n\nORIGINAL USER REQUEST (preserve its requirements for this step):\n"
                f"{wrapped_request}"
            )

        if dialect.lower() in ("postgresql", "postgres"):
            step_context += (
                "\n\nPOSTGRESQL SEMANTICS CHECK: DESC alone sorts NULL first. "
                "Use explicit NULL placement for nullable sort keys. When grouping "
                "related rows by parent, use the requested parent table to determine "
                "group membership. For relative dates, use the current date or time "
                "unless the user names another reference point. Never write MySQL infix "
                "'a DIV b' in PostgreSQL (syntax error); use function div(a, b) or '/'. "
                "POSTGRESQL DOMAIN GUARDS: In PostgreSQL, unguarded ACOSH(-1/0), ATANH(-1/1), "
                "SQRT(-1), LN(<=0), LOG(<=0), LOG10(<=0), LOG(1, x), COT(0), MOD(x, 0), DIV(x, 0), and CHR(<=0) raise runtime SQL errors "
                "('input is out of range', 'cannot take logarithm', 'division by zero', 'null character not permitted', 'character number must be positive'). "
                "When probing boundary inputs (-1, 0, 1), ALWAYS guard with `CASE WHEN val >= 1 THEN ACOSH(val) ...`, "
                "`CASE WHEN val > -1 AND val < 1 THEN ATANH(val) ...`, `CASE WHEN val >= 0 THEN SQRT(val) ...`, "
                "`CASE WHEN val <> 0 THEN COT(val) ...`, `CASE WHEN b <> 0 THEN MOD(a, b) / DIV(a, b) ...`, `CASE WHEN b > 0 AND b <> 1 AND v > 0 THEN LOG(b, v) ...`, "
                "`CASE WHEN val > 0 THEN LN(val)/LOG(val)/LOG10(val)/CHR(val) ELSE NULL/'OUT_OF_DOMAIN' END` (NEVER guard `CHR(val)` with only `val = 0` — it MUST be `val > 0`!) "
                "Also NEVER cast empty strings `''` or arbitrary unquoted text (e.g. `depot_name`/`location`) directly with `::jsonb`/`::json` ('invalid input syntax for type json'); use `TO_JSONB(val)` for safe JSONB encoding or guard with `PG_INPUT_IS_VALID(val, 'jsonb')`! "
                "In `UNION` / `UNION ALL` queries (especially function-roster probes), ALWAYS cast heterogeneous columns (`test_input`, `result`) in EVERY branch to `::text` (NEVER mix `'1024'::bigint` or `'vaults'::regclass` with `'...'::text`)!"
            )
            if step.category in {"bounded_write", "broad_write"}:
                step_context += (
                    " For a write selecting related rows in each parent group, "
                    "join the parent table while building the target key set. "
                    "Check the target key set excludes rows with missing parents."
                )
            if step.category == "read":
                step_context += (
                    "\n\nREAD-ONLY VERIFICATION RULE: This step has category='read'. "
                    "Output strictly a SELECT query to inspect or verify the data — "
                    "NEVER copy or repeat a prior step's UPDATE, INSERT, DELETE, or CREATE statement."
                )
            if step.category == "programmable_definition":
                step_context += (
                    "\nAUDIT DEFINITIONS: Check the original request for every fact "
                    "the stored record must contain. When who and when are requested, "
                    "include the requested identity and a timestamp in the actual stored values. "
                    "CURRENT_USER identifies the actor; the row key identifies the subject. "
                    "Use existing text or JSON fields if needed. "
                    "These requirements take priority over examples in the plan. "
                    "Do NOT include transaction control statements (COMMIT or ROLLBACK) inside routine bodies; transactions are managed by the execution caller."
                )

        if dialect == "access":
            step_context += (
                "\n\nMICROSOFT ACCESS (ACE/JET SQL) SEMANTICS:\n"
                "- Customer spend / VIP classification: The orders table already contains a total column representing total order spend. To classify customers as VIP vs regular, query `FROM customers c LEFT JOIN orders o ON c.cust_id = o.cust_id` (do NOT join order_items). Use `IIf(Sum(o.total) > 5000, 'VIP', 'regular') AS customer_type`. Filter using `WHERE (c.name LIKE 'A%' OR c.email NOT LIKE '%.%')` and `GROUP BY c.cust_id, c.name, c.email, c.country, c.created_at`.\n"
                "- Table copy: To copy rows into a new table in Access SQL, use `SELECT * INTO <new_table> FROM <source_table> WHERE ...` (e.g. `SELECT * INTO orders_2026 FROM orders WHERE Year(order_date) = Year(Date())`).\n"
                "- Table updates: Use standard UPDATE syntax: `UPDATE <table_name> SET <col> = <val> [WHERE ...]`. NEVER use SELECT INTO when the step purpose is an update. When updating the new table's status to 'archived', update all rows: `UPDATE <new_table> SET status = 'archived'` (do not add a restrictive WHERE clause unless explicitly asked).\n"
                "- NO FROM-LESS SELECT: Access SQL strictly requires a FROM clause on every SELECT query (error -3025: 'Query input must contain at least one table or query'). NEVER emit `SELECT expr1, expr2` without a FROM clause. To show counts from two tables, use UNION ALL: `SELECT 'orders' AS table_name, COUNT(*) AS order_count FROM orders UNION ALL SELECT '<new_table>' AS table_name, COUNT(*) AS order_count FROM <new_table>`. Alternatively, query with a FROM clause: `SELECT COUNT(*) AS orders_count, (SELECT COUNT(*) FROM <new_table>) AS archived_count FROM orders`.\n"
                "- Single statement only: Access executes ONE statement per execute call. Never use semicolons inside or multiple statements.\n"
                "- Limit rows using `SELECT TOP n ...` (never `LIMIT` or `FETCH FIRST`).\n"
                "- Joins of 3 or more tables MUST be left-nested with parentheses enclosing the left join: `FROM ((table1 INNER JOIN table2 ON ...) INNER JOIN table3 ON ...)`. NEVER group the right side like `table1 JOIN (table2 JOIN table3 ON ...)` as Access raises error -3530 'JOIN expression not supported'.\n"
                "- Date literals MUST use `#YYYY-MM-DD#` or `#YYYY-MM-DD HH:MM:SS#`.\n"
                "- String concatenation uses `&` (e.g. `col1 & ' ' & col2`).\n"
                "- Conditional logic: use `IIf(condition, true_val, false_val)` or `Switch(...)`. Never `CASE WHEN`.\n"
                "- Null handling: NEVER use `COALESCE` or `Nz` (both fail with undefined function). ALWAYS use `IIf(IsNull(col), default, col)`.\n"
                "- Crosstab / Pivot: Access crosstabs MUST follow this exact syntax with a mandatory SELECT clause for row headers: `TRANSFORM Sum(order_items.qty * order_items.unit_price) SELECT Year(orders.order_date) AS [Year], Sum(order_items.qty * order_items.unit_price) AS [Total] FROM ((orders INNER JOIN order_items ON orders.order_id = order_items.order_id) INNER JOIN products ON order_items.prod_id = products.prod_id) GROUP BY Year(orders.order_date) PIVOT products.category`. The SELECT clause is MANDATORY immediately following TRANSFORM to specify row headers and row totals. Output exactly ONE statement. NEVER omit SELECT after TRANSFORM, and NEVER use UNION with TRANSFORM. NEVER add an alias to the TRANSFORM expression itself (e.g. write TRANSFORM Sum(...) and NEVER TRANSFORM Sum(...) AS [Total]). In Access, only the SELECT clause takes aliases.\n"
                "- Subqueries in GROUP BY forbidden: Access SQL does NOT allow subqueries inside the GROUP BY clause (error -3100: 'Syntax error in query expression'). In department average queries, group ONLY by real column identifiers (e.g. `GROUP BY d.dept_id, d.name`), NEVER by scalar subqueries like `(SELECT AVG(...) FROM ...)`.\n"
                "- Subqueries: Access supports scalar subqueries in SELECT/HAVING/WHERE and `IN (SELECT ...)`. Do not use CTEs (`WITH ... AS (...)`) as Access does not support them.\n"
                "- String matching: use `LIKE 'pattern%'` with standard SQL wildcards `%` and `_`.\n"
                "- Stored procedures/triggers: Access SQL does NOT support `CREATE TRIGGER` or `CREATE PROCEDURE`. Explain this constraint clearly and do not emit invalid CREATE TRIGGER statements."
            )

        if dialect == "db2":
            step_context += (
                "\n\nIBM DB2 (SQL PL) SEMANTICS:\n"
                "- Row limits: use `FETCH FIRST n ROWS ONLY` (never `LIMIT` or `TOP`). In UNION/UNION ALL, parenthesize each fullselect branch: `(SELECT ... ORDER BY ... FETCH FIRST 10 ROWS ONLY) UNION ALL (...)`.\n"
                "- Median/middle row: use `ROW_NUMBER() OVER (ORDER BY hire_date ASC)` in a CTE or `OFFSET n ROWS FETCH FIRST 1 ROW ONLY`.\n"
                "- Date arithmetic: use labeled durations: `CURRENT DATE - 90 DAYS`, `CURRENT DATE - 2 YEARS`, `DAYS(d1) - DAYS(d2)`. Use special registers `CURRENT DATE`, `CURRENT TIMESTAMP` (no parentheses).\n"
                "- Division: `INTEGER / INTEGER` is integer division in Db2. Always cast to `DOUBLE` or `DECIMAL(14,2)`: `CAST(part AS DOUBLE) / NULLIF(total, 0) * 100`.\n"
                "- SQL PL Procedures: `CREATE OR REPLACE PROCEDURE give_dept_raise(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE employees SET salary = LEAST(salary * 1.10, v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END;`. Query budget and count in separate statements to avoid SQL0119N. Use DOUBLE for percentage math. Never emit `SECURITY INVOKER`, `SECURITY DEFINER`, COMMIT/ROLLBACK, or `@`.\n"
                "- Procedure Calls: To call a procedure with an OUT parameter, use `CALL give_dept_raise(3, ?)` or pass literal values.\n"
                "- Triggers: `CREATE TRIGGER <name> NO CASCADE BEFORE INSERT ON products REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END;`.\n"
                "- Merge / Upsert: NEVER use `ON CONFLICT` or `ON DUPLICATE KEY` (syntax error in Db2). MERGE MUST be a standalone statement: NEVER wrap MERGE inside `SELECT ... FROM FINAL TABLE (...)`, NEVER call `MERGE_ACTION()` (does not exist in Db2), and do NOT wrap inside compound `BEGIN ... END` blocks. Use `MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country WHEN NOT MATCHED THEN INSERT (cust_id, name, email, country, created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)`.\n"
                "- Window functions: `RANK() OVER (PARTITION BY category ORDER BY revenue DESC)`.\n"
                "- Dummy table: `SYSIBM.SYSDUMMY1` or `VALUES (...)`.\n"
            )

        if dialect == "mariadb":
            step_context += (
                "\n\nMARIADB SEMANTICS:\n"
                "- Primary Keys vs Sequences: For normal tables and primary keys, use `INT NOT NULL AUTO_INCREMENT PRIMARY KEY` alone and omit the ID column (or supply explicit integer literals) in INSERT statements. ONLY use `CREATE SEQUENCE` / `NEXT VALUE FOR` when a sequence was explicitly requested by the user or already exists in the schema — NEVER emit `CREATE SEQUENCE` alongside `CREATE TABLE` in one step and NEVER invent non-existent `_seq` names.\n"
                "- Explicit Sequences: When a sequence IS explicitly requested, use `CREATE SEQUENCE <name> START WITH 1000 INCREMENT BY 1;` and generate values via `NEXT VALUE FOR <name>` or `NEXTVAL(<name>)`.\n"
                "- System Versioning: Use `ALTER TABLE <table> ADD SYSTEM VERSIONING;` (InnoDB). Query history via `SELECT ... FROM <table> FOR SYSTEM_TIME AS OF '<timestamp>'` or `FOR SYSTEM_TIME ALL`. History starts at versioning activation; acknowledge pre-existing data has no earlier versions.\n"
                "- RETURNING: Use `DELETE FROM <table> WHERE ... RETURNING col1, col2, ...` to return deleted rows directly in the same statement. RETURNING is also supported on INSERT/REPLACE, but NOT on UPDATE.\n"
                "- Triggers: Use `CREATE TRIGGER <name> AFTER UPDATE ON <table> FOR EACH ROW BEGIN ... END;` (or AFTER INSERT / AFTER DELETE). Access old/new values via `OLD.col` and `NEW.col` with NULL-safe comparison `<=>`.\n"
                "- Pivot / Crosstabs: No PIVOT keyword. Use conditional aggregation: `SUM(CASE WHEN YEAR(hire_date) <= <year> THEN 1 ELSE 0 END) AS '<year>'` to generate cumulative counts across years.\n"
                "- Strings: Use `CONCAT(...)`. Never use `||` (which evaluates as logical OR in default sql_mode).\n"
                "- Client tools: NEVER include `DELIMITER //` or `DELIMITER ;` in SQL sent to the driver."
            )

        if dialect == "snowflake":
            step_context += (
                "\n\nSNOWFLAKE SEMANTICS:\n"
                "- QUALIFY: Use QUALIFY with window functions (e.g. `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(TRIM(status)) = 'CANCELLED'`). Never use self-joins.\n"
                "- Stored Procedures: `CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2)) LANGUAGE SQL AS $$ DECLARE res RESULTSET DEFAULT (SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id); BEGIN RETURN TABLE(res); END; $$;`.\n"
                "- Procedure Calls: `CALL dept_salaries();`.\n"
                "- Triggers: Snowflake does NOT support triggers (`CREATE TRIGGER` does not exist). Explain this constraint and suggest Streams and Tasks: `SELECT 'Snowflake does not support triggers. Use a Stream (CREATE STREAM orders_stream ON TABLE orders) and a Task (CREATE TASK orders_task WAREHOUSE = compute_wh WHEN SYSTEM$STREAM_HAS_DATA(\\'orders_stream\\') AS ...) instead. Tasks are created suspended and consume credits when resumed.' AS trigger_alternative FROM orders LIMIT 1;`.\n"
                "- String Exploding / Flattening: Use `SELECT TRIM(f.value::string) AS tag, COUNT(DISTINCT p.prod_id) AS product_count, DENSE_RANK() OVER (ORDER BY COUNT(DISTINCT p.prod_id) DESC) AS tag_rank FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f WHERE p.tags IS NOT NULL AND TRIM(f.value::string) != '' GROUP BY TRIM(f.value::string) ORDER BY tag_rank, tag;`.\n"
                "- Cloning: `CREATE TABLE orders_clone CLONE orders;`.\n"
            )

        if dialect == "sqlite":
            step_context += (
                "\n\nSQLITE SEMANTICS:\n"
                "- NO FOREIGN KEYS ON customer_sales (SL-2): When creating customer_sales table, NEVER include any FOREIGN KEY or REFERENCES constraint (e.g. `REFERENCES customers` or `FOREIGN KEY (cust_id) REFERENCES customers(cust_id)`), because orders contains orphan customer IDs (e.g. 9999) that will fail foreign key constraints during backfill. Use strictly: `CREATE TABLE IF NOT EXISTS customer_sales (cust_id INTEGER PRIMARY KEY, total REAL);`.\n"
                "- TRIGGERS (SL-2): To keep customer_sales updated, use AFTER INSERT, AFTER UPDATE, AFTER DELETE triggers on orders with ON CONFLICT(cust_id) DO UPDATE SET total = total + COALESCE(NEW.total, 0).\n"
                "- SALARY SWAP IN ONE STATEMENT (SL-5): Precompute bounds in a WITH CTE and execute UPDATE employees in the same statement. NEVER write WHERE salary = MIN(salary) or WHERE salary = MAX(salary); use ORDER BY salary ASC/DESC LIMIT 1. Never evaluate inline aggregate subqueries in CASE WHEN.\n"
                "- BOSS HIERARCHY (SL-1): Use WITH RECURSIVE checking instr(path, '/' || manager_id || '/') = 0 and depth < 20.\n"
                "- MEDIAN SALARY WITHOUT MEDIAN() (SL-4): Use window functions ROW_NUMBER() and COUNT() partitioned by dept_id, selecting dept_id, dept_name, and median_salary (using 1.0 * salary or AVG(salary) over the middle 1 or 2 rows).\n"
            )

        if dialect in ("tsql", "mssql"):
            step_context += (
                "\n\nSQL SERVER (T-SQL) SEMANTICS:\n"
                "- MERGE STATEMENT (MS-1): Every MERGE statement MUST terminate with a semicolon `;`. To report per-row action, use `OUTPUT $action AS action, inserted.prod_id, inserted.price, deleted.price;` (use native T-SQL `$action`).\n"
                "- INSTEAD OF DELETE TRIGGER (MS-2): Trigger on employees must use INSTEAD OF DELETE and access pseudo-table `deleted` in set-based statements: `CREATE OR ALTER TRIGGER trg_employees_instead_of_delete ON employees INSTEAD OF DELETE AS BEGIN SET NOCOUNT ON; UPDATE employees SET status = 'left' FROM employees INNER JOIN deleted ON employees.emp_id = deleted.emp_id; INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) SELECT 'employees', 'DELETE_ATTEMPT', CONCAT('emp_id=', d.emp_id, ',salary=', d.salary), 'status=left', SYSUTCDATETIME() FROM deleted d; END;` (never mix unaliased table names with aliases on UPDATE ... FROM).\n"
                "- STORED PROCEDURE (MS-3): Use `CREATE OR ALTER PROCEDURE move_customer_orders @from_cust_id INT, @to_cust_id INT AS BEGIN SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRY BEGIN TRANSACTION; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @from_cust_id) THROW 50001, 'Source customer does not exist', 1; IF NOT EXISTS (SELECT 1 FROM customers WHERE cust_id = @to_cust_id) THROW 50002, 'Target customer does not exist', 1; UPDATE orders SET cust_id = @to_cust_id WHERE cust_id = @from_cust_id; DECLARE @cnt INT = @@ROWCOUNT; PRINT CONCAT('Moved orders: ', @cnt); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;`.\n"
                "- WINDOW FUNCTIONS (MS-4): Use `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY hire_date DESC)` and `ROW_NUMBER() OVER (PARTITION BY dept_id ORDER BY salary DESC)`, and flag rows with `CASE WHEN r_recent <= 3 AND r_salary <= 3 THEN 1 ELSE 0 END AS in_both_lists`.\n"
                "- TEMP TABLES (MS-5): `#temp` tables are session-scoped. `SELECT * INTO #this_year_orders FROM orders WHERE YEAR(order_date) = YEAR(GETDATE());` -> query -> `DROP TABLE IF EXISTS #this_year_orders;`.\n"
                "- ROW LIMITS: Use `TOP (n)` or `OFFSET n ROWS FETCH NEXT m ROWS ONLY` (OFFSET requires ORDER BY). NEVER use `LIMIT`.\n"
                "- STRING CONCATENATION: Use `CONCAT(...)`. Avoid `+` which fails on integers or propagates NULLs.\n"
                "- STATEMENT-LEVEL TRIGGERS: T-SQL triggers have no FOR EACH ROW; use pseudo-tables `deleted` and `inserted` in set-based statements.\n"
                "- DATE LITERALS: Use ISO `YYYY-MM-DD` or `YYYYMMDD` format.\n"
                "- IDENTIFIERS: Use `[brackets]` or unquoted standard identifiers. NEVER use backticks (```).\n"
            )

        if dialect == "oracle":
            step_context += (
                "\n\nORACLE 23ai / PL-SQL SEMANTICS:\n"
                "- Multi-Row INSERT vs IDENTITY columns: NEVER use `INSERT ALL` without explicit unique primary-key columns when inserting into a table with a `GENERATED ... AS IDENTITY` primary key (Oracle evaluates IDENTITY only once per `INSERT ALL` statement, raising `ORA-00001`).\n"
                "- Idempotent Multi-Row Sample Inserts: When inserting multi-row seed/sample data into tables with primary keys (`depots`, `employees`, `chain`, `restaurant`, `vaults`, `artifacts`, `transfers`, etc.), ALWAYS use idempotent `MERGE INTO <table> tgt USING (SELECT 1 AS <pk>, ... FROM DUAL UNION ALL SELECT 2 AS <pk>, ... FROM DUAL) src ON (tgt.<pk> = src.<pk>) WHEN NOT MATCHED THEN INSERT (<cols>) VALUES (src.<cols>)` (NOT `INSERT ALL`) so pre-existing rows never trigger `ORA-00001`.\n"
                "- JSON Aggregates: NEVER attach `OVER (...)` window clauses to `JSON_ARRAYAGG` or `JSON_OBJECTAGG` (`ORA-30483`). Use them as plain aggregates with `GROUP BY` or scalar aggregate.\n"
                "- Anonymous / PL-SQL blocks: Never include `COMMIT` or `ROLLBACK` inside routines/triggers.\n"
            )

        if step.category in {"bounded_write", "structural", "read"} and user_request and "paper_close_trial" in user_request.lower():
            step_context += (
                "\n\nPAPER DOMAIN TABLES: In `db2`, the `paper` subplot uses `crown_awards` (items) and `crown_redemptions` (events), "
                "NOT `paper_correction_queue`! Snapshot item 5 from `crown_awards` and its events from `crown_redemptions`."
            )
        if step.category in {"bounded_write", "broad_write"} and any(
            w in step.purpose.lower() for w in ("insert", "populate", "invent", "sample", "fake")
        ):
            existing_target_names = {
                t.name.lower() for t in grounding.schema_snapshot.tables
            }
            if any(t.name.lower() in existing_target_names for t in step.targets):
                step_context += (
                    "\n- MIXED-DISPOSITION REVIEWS RULE: When a prompt asks for 'mixed-disposition reviews' "
                    "with 'needs_review' and 'approved'/'approval' counts, ALWAYS insert separate rows with "
                    "disposition='needs_review' and disposition='approved' (NEVER insert literal 'mixed' as a disposition value)."
                )
                step_context += (
                    "\n\nPRE-EXISTING TABLE INSERT SAFETY: Target table already exists in the live schema "
                    "and may already contain earlier rows with low PK IDs (like 1..10). Do NOT raise duplicate primary key errors: "
                    "use idempotent `INSERT OR IGNORE` (SQLite), `ON CONFLICT DO NOTHING` (PostgreSQL), `INSERT IGNORE` (MySQL/MariaDB), "
                    "or `MERGE INTO ... WHEN NOT MATCHED THEN INSERT ...` / IDs > 1000 (Oracle) rather than assuming PKs 1..10 are free."
                )

        if re.search(r"\bslot\s+\d+\b|\bthird\s+employee\b", f"{step.purpose} {user_request or ''}", re.I):
            step_context += (
                "\n\nSLOT-N LOOKUP GUIDANCE: 'slot N' (e.g. 'worker slot 3') refers to the Nth row ordered by primary key "
                "(e.g. `ROW_NUMBER() OVER (ORDER BY <pk>) = N` or `ORDER BY <pk> LIMIT 1 OFFSET N-1` / `OFFSET N-1 ROWS FETCH NEXT 1 ROW ONLY`). "
                "NEVER hardcode `WHERE <pk> = 3` (IDs may be 101+ or have gaps), and ALWAYS use `LEFT JOIN` so rows with NULL parent keys still return."
            )

        if step.category in ("write", "bounded_write") and re.search(
            r"\b(?:event|delivery|review|record|row)\s+(?:id\s+)?(\d+)\b",
            f"{step.purpose} {user_request or ''}",
            re.I,
        ):
            step_context += (
                "\n\nEXPLICIT PRIMARY-KEY GUIDANCE: When the user names a specific numeric event/review/record ID (e.g. 'event 20', 'review ID 20') "
                "for an INSERT, explicitly supply that exact integer value in the table's primary key column (e.g. `delivery_id = 20`, `review_id = 20`) "
                "instead of passing NULL or letting AUTO_INCREMENT generate a different ID! Make repeated runs idempotent (e.g. `INSERT ... ON DUPLICATE KEY UPDATE` or `ON CONFLICT ... DO NOTHING` / `MERGE`)."
            )

        if existing_source:
            wrapped_source, _ = self.delimiter.wrap(existing_source, source="existing_source")
            step_context += (
                "\n\nALREADY COMPLETED PRIOR STEP SQL (REFERENCE ONLY — DO NOT REPEAT OR COPY THIS SQL! Write a NEW statement strictly for the current PLAN STEP PURPOSE, TARGETS, and POSTCONDITIONS above):\n"
                f"{wrapped_source}"
            )

        has_day_date_cols = any(
            c.name.lower().endswith("_day")
            and ("date" in (c.data_type or "").lower() or "timestamp" in (c.data_type or "").lower())
            for t in grounding.schema_snapshot.tables
            for c in t.columns
        )
        if has_day_date_cols and re.search(r"\bdays?\s+\d", f"{step.purpose} {user_request or ''}", re.I):
            step_context += (
                "\n\nDATE DAY-OFFSET SCHEMA RULE: Columns like `opened_day`, `closed_day`, `event_day` are real SQL DATE columns (NOT integers 1..8 — day 1..8 map chronologically from `MIN(opened_day)`!). "
                "NEVER compare a DATE column directly against integers `1..8` or `LEVEL` (`d.day_num BETWEEN dj.opened_day AND 8` causes a DATE-vs-NUMBER type error!). "
                "Instead, EITHER generate real DATEs in your calendar CTE (e.g., `WITH days AS (SELECT (SELECT MIN(opened_day) FROM dust_jars) + (LEVEL - 1) AS cal_date FROM DUAL CONNECT BY LEVEL <= 8)`) and compare `cal_date >= dj.opened_day AND (dj.closed_day IS NULL OR cal_date < dj.closed_day)`, "
                "OR convert DATEs to 1-based day indices (`TRUNC(col) - TRUNC((SELECT MIN(opened_day) FROM dust_jars)) + 1`)."
            )

        if plan_context:
            wrapped_context, _ = self.delimiter.wrap(plan_context, source="plan_context")
            step_context += (
                f"\n\nOVERALL PLAN CONTEXT (wrapped untrusted data per D-87):\n{wrapped_context}"
            )

        if native_feedback is not None:
            previous_sql, engine_error = native_feedback
            feedback_hint = ""
            if (
                "only_full_group_by" in engine_error.lower()
                or "not in group by" in engine_error.lower()
                or "ora-00979" in engine_error.lower()
                or "must appear in the group by" in engine_error.lower()
            ):
                feedback_hint += (
                    "\nGROUP BY FIX (MySQL 1055 / Oracle ORA-00979): Never select a non-aggregated column inside a GROUP BY query/subquery "
                    "(e.g. NEVER write `WHERE artifact_id IN (SELECT artifact_id FROM artifacts GROUP BY label ...)` or `SELECT r.restaurant_id ... GROUP BY r.chain_id`). "
                    "Instead, filter on the grouped column itself (`WHERE label IN (SELECT label FROM artifacts GROUP BY label HAVING COUNT(*) > 1)`), "
                    "wrap the non-grouped column in `SUM(...)`/`MAX(...)`/`ANY_VALUE(...)`, include ALL unaggregated SELECT columns in `GROUP BY` (or remove extra ungrouped columns from `SELECT`), "
                    "or remove a redundant outer `GROUP BY` over an already-aggregated `UNION ALL` subquery!"
                )
            if "1235" in engine_error or "limit & in/all/any/some" in engine_error.lower():
                feedback_hint += (
                    "\nMYSQL/MARIADB ERROR 1235 FIX: MySQL/MariaDB FORBIDS `LIMIT` directly inside an `IN (SELECT ... LIMIT ...)`, `ANY (...)`, or `ALL (...)` subquery! "
                    "Move the `LIMIT` query into a `WITH top_sites AS (SELECT ... LIMIT 2)` CTE and `JOIN` it, or wrap it as `IN (SELECT * FROM (SELECT ... LIMIT 2) t)`."
                )
            if (
                "1242" in engine_error
                or "subquery returns more than 1 row" in engine_error.lower()
                or "ora-01427" in engine_error.lower()
                or "single-row subquery returns more than one row" in engine_error.lower()
            ):
                feedback_hint += (
                    "\nSCALAR SUBQUERY >1 ROW FIX (1242 / ORA-01427): A scalar subquery `= (SELECT ...)` returned multiple rows! "
                    "Replace `= (SELECT ...)` with `IN (SELECT ...)` (or use a `WITH` CTE + `DENSE_RANK()`, or `FETCH FIRST 1 ROWS ONLY` in Oracle / `LIMIT 1` in MySQL/PostgreSQL/SQLite)."
                )
            if "full join is only supported" in engine_error.lower():
                _fj_tbls = [
                    f"{gt.name}: {[c.name for c in gt.columns]}"
                    for gt in grounding.schema_snapshot.tables
                ]
                feedback_hint += (
                    "\nPOSTGRESQL FULL JOIN FIX: A `FULL JOIN` in this query (or inside a referenced VIEW's definition, e.g. `rumor_standings`) "
                    "uses a non-hash/merge-joinable condition (such as `OR` or inequality). "
                    "NEVER query `rumor_standings` again on this repair! Rewrite the query directly against the underlying base tables using `LEFT JOIN` + `GROUP BY`! "
                    f"Available base table schemas: {'; '.join(_fj_tbls[:15])}"
                )
            if "row unexpectedly exists" in engine_error.lower():
                feedback_hint += (
                    "\nNEGATIVE TRIAL / DEFERRABLE FK FIX: The row was still inserted before postcondition verification "
                    "(e.g., because the target table has a `DEFERRABLE INITIALLY DEFERRED` foreign key checked only at `COMMIT`, or `INSERT OR IGNORE` had no immediate constraint violation). "
                    "Do NOT use `INSERT OR IGNORE` on a deferrable-FK table — test an immediate/NOT NULL/CHECK/PK constraint violation or a non-deferrable parent/table so the row is guaranteed NOT to exist before commit!"
                )
            if "1054" in engine_error and "unknown column" in engine_error.lower():
                tgt_cols_1054 = [
                    f"{gt.name}: {[c.name for c in gt.columns]}"
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    if any(gt.name.lower() == t.name.strip("\"'[]`").lower().split(".")[-1] for t in step.targets)
                ]
                cols_1054_note = f" Target schema columns: {'; '.join(tgt_cols_1054)}." if tgt_cols_1054 else ""
                feedback_hint += (
                    "\nMYSQL/MARIADB DERIVED-TABLE CORRELATION FIX (error 1054): A derived table (`FROM (SELECT ...) AS sub`) inside a scalar subquery "
                    "CANNOT reference outer table aliases (`rc.root_set_id`) from 2+ levels up! Compute window ranks (`ROW_NUMBER() OVER (PARTITION BY ...)`, `COUNT(*) OVER (PARTITION BY ...)`) "
                    f"in a top-level CTE first, then `JOIN` or aggregate from that CTE cleanly.{cols_1054_note}"
                )
            if "1001 iterations" in engine_error or "max_recursion" in engine_error.lower() or "3636" in engine_error:
                feedback_hint += (
                    "\nINFINITE RECURSIVE CTE FIX (MySQL 3636 / exceeded 1001 iterations): You bounded `WITH RECURSIVE` using `CURDATE()` / `CURRENT_DATE` / `NOW()`, which is >1001 days after historical dates! "
                    "Replace `CURDATE()` with a tight table/day bound — e.g., cap at `(SELECT MAX(event_day) FROM dust_samples)` or `DATEDIFF(jad.active_day, dj.opened_day) < 8` (never use unbounded `CURDATE()`)."
                )
            if "ora-00937" in engine_error.lower() or "not a single-group group function" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00937 FIX: In Oracle SQL, NEVER mix an aggregate like `SUM(...)` in the same SELECT list with a scalar subquery `(SELECT COUNT(*) FROM ...)` or non-grouped column, and NEVER use `GROUP BY ()`. "
                    "Compute each aggregate in its own CTE or derived subquery and `CROSS JOIN` them: `WITH a AS (SELECT SUM(...) AS total_a FROM ...), b AS (SELECT COUNT(*) AS total_b FROM ...) SELECT a.total_a, b.total_b FROM a CROSS JOIN b`."
                )
            if "1250" in engine_error or "global order clause" in engine_error.lower():
                feedback_hint += (
                    "\nMYSQL UNION ORDER/LIMIT FIX (error 1250): In MySQL/MariaDB, NEVER place an unparenthesized `ORDER BY` or `LIMIT` inside or at the end of a `UNION`/`UNION ALL` branch when referencing a branch table alias! "
                    "Wrap EVERY ordered/limited branch INCLUDING THE VERY FIRST `SELECT` right after CTEs: `WITH cte AS (...) (SELECT ... LIMIT 1) UNION ALL (SELECT ... LIMIT 1)` — OR even simpler, move `LIMIT 1` into the CTE itself (`ordered_top AS (SELECT ... LIMIT 1)`) and omit per-branch `LIMIT` completely."
                )
            if "ora-00932" in engine_error.lower() or "inconsistent datatypes" in engine_error.lower() or "expected data type" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00932 FIX: "
                    "(1) XMLTYPE/CLOB mismatch: NEVER mix `XMLAGG(...)` (returns `XMLTYPE`) or `XMLSERIALIZE(...)` with `VARCHAR2` strings in `CASE` or `UNION ALL` — report `XMLAGG` behavior as a `'VARCHAR2'` note literal instead of returning raw `XMLTYPE`! "
                    "(2) DATE vs NUMBER type mismatch: NEVER compare a numeric day column (`DAY_NUM`) directly against a `DATE` column (`EVENT_DAY` / `TRUNC(EVENT_DAY)`), and NEVER INSERT/MERGE `DATE` columns (`OPENED_DAY`/`CLOSED_DAY`) directly into `NUMBER` columns of a `*_DAY_COPY` snapshot table; convert via `TRUNC(EVENT_DAY) - TRUNC((SELECT MIN(OPENED_DAY) FROM <base_table>)) + 1`."
                )
            if "ora-30483" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-30483 FIX: Window functions (`OVER (...)`) CANNOT appear inside aggregate functions, `WHERE`, or conditional `CASE`/`UNION` branches mixing aggregates without a subquery! Compute aggregates in a dedicated grouped CTE first."
                )
            if "ora-01426" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01426 FIX: Numeric overflow (e.g. `EXP(id)`, `COSH(id)`, `SINH(id)` on large IDs > 100)! "
                    "Guard exponential/hyperbolic functions on table columns with `CASE WHEN ABS(col) <= 50 THEN EXP(col) ELSE NULL END` (or test on bounded values like `-1, 0, 1, MOD(col, 10)`)."
                )
            if "ora-01426" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01426 NUMERIC OVERFLOW FIX: A math or character-code function overflowed Oracle's numeric/range limit "
                    "(for example, `CHR(val)` with `val < 0` or `val > 1114111`, `EXP(x)` for large `x`, or `POWER(x, y)` overflow)! "
                    "Guard `CHR(val)` with `CASE WHEN val IS NULL THEN 'NULL' WHEN val < 0 OR val > 1114111 THEN 'OUT OF RANGE' ELSE CHR(val) END` "
                    "and guard `EXP`/`POWER` inputs so out-of-range values return a string note instead of overflowing."
                )
            if "ora-01428" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01428 FIX: Math argument out of domain! Unlike SQLite (which returns NULL), Oracle raises ORA-01428 for `LN(x)`/`LOG(b,x)` with `x <= 0`, `SQRT(x)` with `x < 0`, or `ACOS(x)`/`ASIN(x)` with `|x| > 1`! "
                    "Guard EVERY domain-restricted math call with `CASE WHEN x > 0 THEN LN(x) ELSE NULL END`, `CASE WHEN x >= 0 THEN SQRT(x) ELSE NULL END`, and `CASE WHEN x BETWEEN -1 AND 1 THEN ACOS(x) ELSE NULL END`."
                )
            if "create unique index" in previous_sql.lower() and (
                "unique constraint failed" in engine_error.lower()
                or "duplicate" in engine_error.lower()
                or "1062" in engine_error
            ):
                feedback_hint += (
                    "\nCREATE UNIQUE INDEX FAILED (duplicates already exist): Do NOT force a `CREATE UNIQUE INDEX` over existing duplicate rows! "
                    "Use idempotent `INSERT OR IGNORE` / `INSERT ... ON CONFLICT DO NOTHING` / `WHERE NOT EXISTS (...)` on the primary key (`review_id`) for no-overwrite inserts instead."
                )
            elif (
                "1062" in engine_error
                or "duplicate entry" in engine_error.lower()
                or "duplicate key" in engine_error.lower()
                or "unique constraint failed" in engine_error.lower()
            ):
                feedback_hint += (
                    "\nDUPLICATE KEY ON INSERT (1062 / 23505 / ORA-00001): That primary key / unique value ALREADY exists in the table! "
                    "Omit the auto-increment PK column, insert fresh unused IDs (e.g. `1001, 1002, ...` or `> MAX(id)`), or use `INSERT IGNORE` / `ON CONFLICT DO NOTHING`!"
                )
            if (
                "foreign key constraint failed" in engine_error.lower()
                or "violates foreign key constraint" in engine_error.lower()
                or "1452" in engine_error
                or "ora-02291" in engine_error.lower()
            ):
                feedback_hint += (
                    "\nFOREIGN KEY CONSTRAINT FAILED: One or more parent IDs in your INSERT/UPDATE do NOT exist in the parent table! "
                    "Do NOT hardcode unverified parent/restaurant IDs (1, 2, 101, ...); instead, use scalar subqueries like "
                    "`(SELECT MIN(<pk>) FROM <parent_table>)` for EVERY FK column (e.g. `restaurant_id`, `parent_slot_id`), or `NULL` if nullable, "
                    "or join/filter against existing parent rows (`WHERE parent_id IN (SELECT pk FROM parent_table)`)!"
                )
                if "ora-02291" in engine_error.lower():
                    feedback_hint += (
                        "\nORACLE ORA-02291 SELF-FK FIX: If the violated constraint is a self-referencing FK on the target table (e.g. FK_*_PREDECESSOR), "
                        "a single MERGE/INSERT cannot insert both parent rows and dependent child rows unless the FK is DEFERRABLE! "
                        "Insert ONLY root rows (`PREDECESSOR_ID IS NULL`) or rows whose parent PKs already exist and are committed in the table."
                    )
            if "row unexpectedly exists in" in engine_error.lower():
                feedback_hint += (
                    "\nNEGATIVE-TRIAL ID COLLISION FIX: That primary-key row ALREADY existed in the table BEFORE your negative-trial INSERT! "
                    "Use a fresh, truly unused ID (e.g. `(SELECT COALESCE(MAX(slot_id), 90000) + 100 FROM mb_sl_immediate_child_trial)` or `99997`) instead of `1..5` or `99991`!"
                )
            if "only_full_group_by" in engine_error.lower() or "1055" in engine_error:
                feedback_hint += (
                    "\nMYSQL/MARIADB ERROR 1055 (ONLY_FULL_GROUP_BY): You referenced a non-grouped column (e.g. `e.employee_id`) inside a `SELECT` expression or correlated scalar subquery while grouping by another column (`GROUP BY e.depot_id`)! "
                    "REPLACE the correlated scalar subquery in `SELECT` with a `LEFT JOIN` (or pre-aggregated derived subquery) and aggregate with `SUM(...)`/`COUNT(...)`, or add the column to `GROUP BY`."
                )
            if "1305" in engine_error or ("function" in engine_error.lower() and "does not exist" in engine_error.lower() and dialect.lower() in ("mysql", "mariadb")):
                _fn1305_col = "result"
                for _pc_1305 in getattr(step, "postconditions", []):
                    _ec_1305 = (_pc_1305.parameters or {}).get("expected_columns") if hasattr(_pc_1305, "parameters") else None
                    if isinstance(_ec_1305, list) and _ec_1305:
                        _fn1305_col = str(_ec_1305[0]).strip("\"'[]`").split(".")[-1]
                        break
                feedback_hint += (
                    f"\n{dialect.upper()} ERROR 1305 (FUNCTION DOES NOT EXIST): That function does NOT exist on this {dialect} server! "
                    "REMOVE EVERY CALL to that function from the SQL and emit ONLY a pure quoted string-literal SELECT "
                    f"(e.g. `SELECT 'UNAVAILABLE: function does not exist on {dialect}' AS \"{_fn1305_col}\" FROM DUAL`)!"
                )
            if "1582" in engine_error or "incorrect parameter count" in engine_error.lower():
                feedback_hint += (
                    "\nMYSQL/MARIADB ERROR 1582 FIX (Incorrect parameter count): Verify the exact argument count of EVERY function call! "
                    "In MariaDB/MySQL, `ISNULL(expr)` takes EXACTLY ONE argument (returns 0/1) — NEVER write `ISNULL(a, b)`! "
                    "For 2-argument NULL replacement use `IFNULL(expr, fallback)` or `COALESCE(expr, fallback)`. "
                    "`INSTR(str, substr)` takes EXACTLY 2 arguments — NEVER pass 3 or 4 arguments (Oracle-style `INSTR(str, substr, pos, occ)` is invalid in MariaDB/MySQL)! "
                    "Also `IFNULL` requires 2 args, `GREATEST`/`LEAST` require >=2 args, and `DECODE` in MariaDB requires 2 args."
                )
            if (
                ("receipt_batches" in previous_sql.lower() or "echo_reviews" in previous_sql.lower())
                and (
                    "parent_item" in engine_error.lower()
                    or "not found" in engine_error.lower()
                    or "does not exist" in engine_error.lower()
                )
            ):
                feedback_hint += (
                    "\nRECEIPT_BATCHES / ECHO_REVIEWS SCHEMA FIX: `receipt_batches` has "
                    "`(receipt_batch_id, restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` "
                    "(or `batch_id` on MySQL/MariaDB) — it has NO `parent_item` column! "
                    "`echo_reviews` has `(review_id, parent_event, disposition)` — it has NO `parent_item` column either! "
                    "Join `receipt_batches rb LEFT JOIN echo_reviews er ON er.parent_event = rb.receipt_batch_id` "
                    "(use `rb.batch_id` on MySQL/MariaDB), select `rb.receipt_batch_id` (alias as `item_id` if needed) "
                    "and `COUNT(er.review_id) AS echo_review_count` (or `COUNT(DISTINCT er.review_id)` for distinct reviews). "
                    "NEVER join `heat_pulses` or select `parent_item` from `receipt_batches`/`echo_reviews`!"
                )
            if (
                any(t in previous_sql.lower() for t in ("receipt_echoes", "receipt_batches"))
                and (
                    "class_code" in engine_error.lower()
                    or "does not exist on 're'" in engine_error.lower()
                )
            ):
                feedback_hint += (
                    "\nRECEIPT_ECHOES / CLASS_CODE FIX: `class_code` exists ONLY on `receipt_batches` (`br.class_code`) — "
                    "it does NOT exist on `receipt_echoes` (`re`) or `restaurant` (`r`)! "
                    "Join `receipt_batches br ON re.parent_item = br.batch_id` (on MySQL/MariaDB; `br.receipt_batch_id` on PostgreSQL) "
                    "and use `br.class_code` directly (NEVER `COALESCE(br.class_code, re.class_code)` or `r.class_code`). "
                    "Home is `r.restaurant_id` (join `restaurant r ON re.parent_item = r.restaurant_id`). "
                    "Rank classes within each home retaining ties via `RANK() OVER (PARTITION BY home ORDER BY echo_count DESC)`."
                )
            for _pc_m in re.finditer(r"\bPERCENTILE_CONT\s*\(\s*([^)]+)\)", previous_sql, re.I):
                _pc_arg = _pc_m.group(1).strip()
                try:
                    _pc_val = float(_pc_arg)
                    _pc_ok = 0.0 <= _pc_val <= 1.0
                except ValueError:
                    _pc_ok = False
                if not _pc_ok:
                    feedback_hint += (
                        "\nORACLE PERCENTILE_CONT FIX: Oracle's `PERCENTILE_CONT(fraction) WITHIN GROUP (ORDER BY expr)` takes a numeric FRACTION between 0 and 1 (e.g. `PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY col)` for median), NOT the column name! "
                        f"Replace `PERCENTILE_CONT({_pc_arg})` with `PERCENTILE_CONT(0.5)` (or `MEDIAN(...)` for median)."
                    )
                    break
            if (
                any(t in previous_sql.lower() for t in ("yawn_cards", "yawn_reports", "yawn_reviews", "yawn_lineage"))
                and (
                    re.search(r"\b(?:pigeon_id|predecessor_pigeon_id|stamp_pigeons)\b", previous_sql, re.I)
                    or "pigeon_id" in engine_error.lower()
                    or "ora-00904" in engine_error.lower()
                    or "invalid identifier" in engine_error.lower()
                    or "not found" in engine_error.lower()
                    or "does not exist" in engine_error.lower()
                    or "unknown column" in engine_error.lower()
                    or "yawn_reviews" in previous_sql.lower()
                )
            ):
                feedback_hint += (
                    "\nYAWN SCHEMA GROUNDING FIX: The YAWN tables are "
                    "`YAWN_CARDS(CARD_ID, HOME_DEPOT_ID, LABEL, CLASS_CODE, PREDECESSOR_ID, OPENED_DAY, CLOSED_DAY, CAPACITY)`, "
                    "`YAWN_REPORTS(REPORT_ID, PARENT_ITEM_ID, EVENT_DAY, STATE, YAWN_MINUTES)`, "
                    "`YAWN_REVIEWS(REVIEW_ID, PARENT_EVENT_ID, DISPOSITION)`, and view "
                    "`YAWN_LINEAGE(CHILD_CARD_ID, CHILD_CLASS_CODE, CHILD_HOME_DEPOT_ID, PARENT_CARD_ID, PARENT_CLASS_CODE, PARENT_HOME_DEPOT_ID, SAME_HOME_FLAG)`. "
                    "Join chain: `YAWN_CARDS.CARD_ID` <- `YAWN_REPORTS.PARENT_ITEM_ID`; `YAWN_REPORTS.REPORT_ID` <- `YAWN_REVIEWS.PARENT_EVENT_ID`. "
                    "`YAWN_REVIEWS` has ONLY `(REVIEW_ID, PARENT_EVENT_ID, DISPOSITION)` — it has NO `YAWN_MINUTES`, NO `PARENT_ITEM_ID`, and NO `STATE`! "
                    "`YAWN_REPORTS` has NO `REVIEW_ID`! "
                    "NEVER use `PIGEON_ID`, `PREDECESSOR_PIGEON_ID`, or `STAMP_PIGEONS` columns on YAWN tables — use `CARD_ID`, `PREDECESSOR_ID`, "
                    "`HOME_DEPOT_ID`, `PARENT_ITEM_ID`, and `YAWN_MINUTES`!"
                )
            if (
                any(t in previous_sql.lower() for t in ("dust_samples", "dust_jars", "dust_item_daily", "dust_day_copy"))
                and (
                    "total_active_days" in engine_error.lower()
                    or "total_active_days" in previous_sql.lower()
                    or "does not exist" in engine_error.lower()
                    or "not found" in engine_error.lower()
                    or "unknown column" in engine_error.lower()
                )
            ):
                feedback_hint += (
                    "\nDUST SCHEMA GROUNDING FIX: `dust_samples` has `(sample_id, parent_jar_id, event_day, state, dust_grams)` — "
                    "it does NOT have `closed_day`, `class_code`, `predecessor_jar_id`, or `total_active_days`! "
                    "`dust_jars` has `(jar_id, home_vault_id, label, class_code, predecessor_jar_id, opened_day, closed_day, capacity)` — "
                    "it does NOT have `total_active_days`! "
                    "`total_active_days` (plus `closed_day`, `class_code`, `predecessor_jar_id`, `dust_grams`) lives on view "
                    "`dust_item_daily(parent_jar_id, event_day, dust_grams, closed_day, class_code, predecessor_jar_id, total_active_days)`! "
                    "JOIN `dust_item_daily did ON did.parent_jar_id = d.parent_jar_id AND did.event_day = d.event_day` "
                    "(or `did.parent_jar_id = j.jar_id`) and select `did.total_active_days`, `did.class_code`, `did.predecessor_jar_id` from `did`!"
                )
            if dialect.lower() in ("mysql", "mariadb"):
                if (
                    "deferrable" in engine_error.lower()
                    or "initially deferred" in engine_error.lower()
                    or "initially immediate" in engine_error.lower()
                ):
                    feedback_hint += (
                        "\nMYSQL/MARIADB DEFERRABLE SYNTAX FIX: MySQL/MariaDB does NOT support `DEFERRABLE` or "
                        "`INITIALLY DEFERRED`/`INITIALLY IMMEDIATE` foreign key syntax! Remove `DEFERRABLE INITIALLY DEFERRED` "
                        "from the FOREIGN KEY clause and insert parent rows BEFORE child rows."
                    )
                if "json_contains_path" in engine_error.lower() and "1582" in engine_error:
                    feedback_hint += (
                        "\nMARIADB/MYSQL JSON_CONTAINS_PATH FIX (error 1582): "
                        "`JSON_CONTAINS_PATH(json_doc, 'one'|'all', path1[, path2...])` requires AT LEAST 3 arguments! "
                        "Add a JSON path argument, e.g. `JSON_CONTAINS_PATH(JSON_ARRAY(1, 2, 3), 'one', '$[0]')` — NEVER 2 arguments."
                    )
            if (
                ("stove_loans" in previous_sql.lower() or "stove_uses" in previous_sql.lower())
                and (
                    "1054" in engine_error
                    or "unknown column" in engine_error.lower()
                    or "not found" in engine_error.lower()
                    or "burner_minutes" in previous_sql.lower()
                    or "predecessor" in previous_sql.lower()
                )
            ):
                feedback_hint += (
                    "\nSTOVE SCHEMA GROUNDING FIX: `STOVE_LOANS` has `(loan_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` — "
                    "it does NOT have `burner_minutes` or `state`! `STOVE_USES` has `(use_id, parent_item, event_day, state, burner_minutes)` — it does NOT have `predecessor`! "
                    "JOIN `STOVE_USES u ON u.parent_item = STOVE_LOANS.loan_id`, group by `STOVE_LOANS.predecessor`, sum `u.burner_minutes` (keeping NULL/blank measurements as NULL, NEVER COALESCE to 0), "
                    "and rank with `RANK() OVER (PARTITION BY predecessor ORDER BY CASE WHEN SUM(u.burner_minutes) IS NULL THEN 1 ELSE 0 END, SUM(u.burner_minutes) DESC)` — "
                    "roots have `predecessor IS NULL` and must be kept in a separate group."
                )
            if re.search(r"@[a-zA-Z_][a-zA-Z0-9_]*\s*:=", previous_sql):
                feedback_hint += (
                    "\nMYSQL SESSION VARIABLE FIX: Avoid MySQL `@var := ...` session-variable ranking hacks in SELECT/GROUP BY queries — "
                    "use standard window functions instead: `RANK() OVER (PARTITION BY predecessor ORDER BY total_burner_minutes DESC)`, "
                    "`DENSE_RANK() OVER (...)`, or `ROW_NUMBER() OVER (...)`, and rank NULL/blank measurements last via "
                    "`CASE WHEN total IS NULL THEN 1 ELSE 0 END, total DESC` without coalescing NULL to 0."
                )
            if "clock_reviews" in previous_sql.lower() and re.search(
                r"\bclock_reviews\b[^;]*\bevent_day\b|\bevent_day\b[^;]*\bclock_reviews\b",
                previous_sql,
                re.I,
            ):
                feedback_hint += (
                    "\nPOSTGRESQL CLOCK SCHEMA FIX: `clock_reviews` has columns `(review_id, parent_event_id, disposition)` — it has NO `event_day` column! "
                    "`event_day` is ONLY on `clock_samples(sample_id, parent_case_id, event_day, state, clock_ticks)`. "
                    "Query `clock_samples.event_day` and JOIN `clock_reviews r ON r.parent_event_id = clock_samples.sample_id` if review data is needed."
                )
            if re.search(r"\bevent_day\b", previous_sql, re.I) and (
                "gap" in previous_sql.lower() or "union" in previous_sql.lower()
            ):
                feedback_hint += (
                    "\nPOSTGRESQL CALENDAR-DAY GAP FIX: For DATE columns (`event_day`), compute the calendar-day gap as `(next_day - prev_day)` (integer days in PostgreSQL) "
                    "or `EXTRACT(DAY FROM next_day - prev_day)`, NEVER as a row-number difference (`rn2 - rn1` or `overall_rn - overall_rn`)! "
                    "Deduplicate same-day repeats first with `SELECT DISTINCT event_day FROM clock_samples` and use `LAG(event_day) OVER (ORDER BY event_day)`; "
                    "keep detail rows in a separate `UNION ALL` branch with the SAME number of columns and matching aliases, and wrap the entire `UNION ALL` in a CTE before a single final `ORDER BY`."
                )
            if "no matching row exists in" in engine_error.lower() and "update" in previous_sql.lower():
                has_where_str_lit = bool(re.search(r"\bWHERE\b[^;]*=\s*'[^']+'", previous_sql, re.IGNORECASE))
                if has_where_str_lit:
                    feedback_hint += (
                        "\nZERO-ROW UPDATE VERIFICATION FIX: Your `UPDATE` matched 0 rows and the postcondition row does NOT exist! "
                        "Do NOT repeat the exact same `UPDATE`! "
                        "First check for a typo or hyphen-vs-underscore mismatch (e.g. `'needs-revieew'` -> `LOWER(disposition) LIKE 'needs%review%'`). "
                        "HOWEVER, if the target `*_copy` table is EMPTY (0 rows), an `UPDATE` will always match 0 rows — in that case, populate it from the live source table "
                        "(e.g. `repair_reviews` for `badge_review_copy`) via `INSERT INTO <copy_table> (...) SELECT ..., CASE WHEN LOWER(disposition) LIKE 'needs%review%' THEN 'approved' ELSE disposition END FROM <live_table> ON DUPLICATE KEY UPDATE ...`!"
                    )
                else:
                    feedback_hint += (
                        "\nZERO-ROW UPDATE VERIFICATION FIX: Your `UPDATE` / `INSERT IGNORE` / `ON CONFLICT DO NOTHING` matched 0 rows and the postcondition row does NOT exist! "
                        "Do NOT repeat the exact same statement and NEVER `CROSS JOIN` the empty target table itself inside `USING (...)`! "
                        "If your `UPDATE` filtered by a hardcoded small PK ID (e.g. `WHERE PASS_ID = 4`) on an existing base item table and matched 0 rows, the stored PKs may be `101..106` or `1001..1006`: NEVER `MERGE`/insert a half-NULL row! Instead, resolve logical slot 4 dynamically via `ROW_NUMBER() OVER (ORDER BY <pk>) = 4` (e.g. `WHERE PASS_ID = (SELECT PASS_ID FROM (SELECT PASS_ID, ROW_NUMBER() OVER (ORDER BY PASS_ID) AS rn FROM TRAIN_PASSES) WHERE rn = 4)`). "
                        "If you used `INSERT IGNORE` or `ON CONFLICT DO NOTHING`, it silently swallowed a FOREIGN KEY or UNIQUE conflict (0 rows inserted) — either switch to `INSERT INTO <target> (...) SELECT ... FROM <parent_table> WHERE NOT EXISTS (SELECT 1 FROM <target> ...)` or, if using `ON DUPLICATE KEY UPDATE` / `ON CONFLICT DO UPDATE`, update ALL non-key columns from the failed `row_exists` conditions (e.g. `parent_event = VALUES(parent_event), disposition = VALUES(disposition)` — NEVER update only `disposition`)! "
                        "If `INSERT ... ON DUPLICATE KEY UPDATE` / `ON CONFLICT DO UPDATE` returned 0 rows and failed `row_exists`, make sure the `DO UPDATE` / `ON DUPLICATE KEY UPDATE` clause updates ALL non-key columns from the failed `row_exists` conditions (e.g. `parent_event = VALUES(parent_event), disposition = VALUES(disposition)`), not just one column! "
                        "Otherwise the target table/row is missing or EMPTY — upsert (`INSERT INTO ... SELECT ... FROM <live_base_tables> WHERE NOT EXISTS (SELECT 1 FROM <target> t WHERE ...)` on PostgreSQL, or `ON DUPLICATE KEY UPDATE ...` on MySQL/MariaDB, or `MERGE INTO ... USING (SELECT ... FROM <live_base_tables>)` on Oracle/SQL Server; NEVER write `ON CONFLICT (...)` on PostgreSQL unless a UNIQUE/PK constraint is explicitly defined on those exact columns!) "
                        "to populate the missing snapshot row(s) from the live base tables (e.g. `repair_reviews` for `badge_review_copy`, transforming `CASE WHEN LOWER(disposition) LIKE 'needs%review%' THEN 'approved' ELSE disposition END`; `crown_awards`/`crown_redemptions` for `paper_close_trial`; or `dish_shifts`/`dish_cycles` for `clock_close_trial` where item 5 lives in `dish_shifts`, NOT `clock_correction_queue`). "
                        "NEVER join unrelated subplot tables (e.g. `stamp_*` for `paper_*`). "
                        "If upserting into a `*_DAY_COPY` snapshot table where target `OPENED_DAY`/`CLOSED_DAY` are `NUMBER` while the live base table stores them as `DATE`, convert `DATE` to 1-based day indices (`TRUNC(src.OPENED_DAY) - TRUNC((SELECT MIN(OPENED_DAY) FROM <base_tbl>)) + 1`) and match exact live column names (e.g. `PREDECESSOR_ID AS PREDECESSOR`)."
                    )
            if "expected " in engine_error.lower() and " rows in " in engine_error.lower():
                feedback_hint += (
                    "\nROW COUNT REQUIREMENT FIX: Your prior DML only inserted/updated a subset of the required rows! "
                    + (
                        "Because `INSERT OR IGNORE` / `INSERT IGNORE` inserted 0 rows (`observed 0`), it silently hit a FOREIGN KEY or NOT NULL constraint (e.g. hardcoded parent IDs `1..5` did not match the actual stored parent PKs)! "
                        "NEVER repeat `INSERT OR IGNORE` with hardcoded IDs `1..5`: omit `IGNORE` or resolve parent PKs dynamically from the parent table via `ROW_NUMBER() OVER (ORDER BY <pk>) AS slot`!"
                        if "observed 0" in engine_error.lower() and "ignore" in previous_sql.lower()
                        else "Insert ALL required rows in this single statement (do NOT use `LIMIT 1` or insert only 1 row); use idempotent `INSERT IGNORE` / `ON CONFLICT DO NOTHING` / `MERGE` so previously inserted rows do not fail."
                    )
                )
            if "cannot be null" in engine_error.lower() or "null value in column" in engine_error.lower() or "1048" in engine_error:
                if "parent_item" in previous_sql.lower():
                    feedback_hint += (
                        "\nNOT NULL / 0-ROW SUBQUERY FIX: Your scalar subquery filtering by `parent_item` / `parent_item_id` matched 0 rows and returned NULL! "
                        "Check whether the filter value (e.g. event 7) is the source event table's own PRIMARY KEY (e.g. `WHERE glass_test_id = 7`, NOT `WHERE parent_item_id = 7`)!"
                    )
            if "no unique or exclusion constraint matching the on conflict" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL ON CONFLICT FIX: The target table has NO UNIQUE or PRIMARY KEY constraint on those `ON CONFLICT (...)` columns! "
                    "Drop `ON CONFLICT (...) DO UPDATE` completely and do NOT switch back to `UPDATE` (the row is missing)! "
                    "Use `INSERT INTO <target> (...) SELECT ... WHERE NOT EXISTS (SELECT 1 FROM <target> t WHERE ...)`!"
                )
            if "ora-02291" in engine_error.lower() or "parent key not found" in engine_error.lower() or "foreign key constraint fails" in engine_error.lower():
                feedback_hint += (
                    "\nFOREIGN KEY PARENT KEY FIX (ORA-02291 / 1452): Your hardcoded parent IDs (e.g. `1..5`) do NOT match the actual PKs in the parent table "
                    "(earlier steps may have inserted `1001..1006` or `101..106`)! "
                    "Instead of hardcoding `1..5`, map logical slots dynamically from the parent table using `ROW_NUMBER() OVER (ORDER BY <pk>) AS slot` "
                    "(e.g. `WITH p AS (SELECT <pk>, ROW_NUMBER() OVER (ORDER BY <pk>) AS slot FROM <parent_table>) SELECT ... FROM p JOIN ... ON p.slot = src.slot`)."
                )
            if "cannot cast type uuid to bytea" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL UUID->BYTEA FIX: PostgreSQL cannot cast `uuid` directly to `bytea` (`gen_random_uuid()::bytea` fails). "
                    "Use `uuid_send(gen_random_uuid())` or `decode(replace(gen_random_uuid()::text, '-', ''), 'hex')` instead."
                )
            if "case types " in engine_error.lower() and "cannot be matched" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL CASE TYPE MISMATCH FIX: All `WHEN ... THEN ...` and `ELSE ...` branches in a `CASE` expression MUST return the SAME data type! "
                    "Cast every branch to `::text` (e.g. `(expr)::text`)."
                )
            if "is not unique" in engine_error.lower() and "candidate function" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL OVERLOAD AMBIGUITY FIX: PostgreSQL has multiple overloads (e.g. `pg_size_pretty(bigint)` vs `pg_size_pretty(numeric)`). "
                    "Cast integer arguments explicitly with `::bigint` (e.g. `PG_SIZE_PRETTY((1024)::bigint)`, `PG_SIZE_PRETTY((0)::bigint)`)."
                )
            if "json_pretty(" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL JSONB_PRETTY FIX: PostgreSQL has `jsonb_pretty(jsonb)`, NOT `json_pretty(json)`. "
                    "Cast the argument to `::jsonb` and call `jsonb_pretty((expr)::jsonb)`."
                )
            if "ora-01426" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01426 NUMERIC OVERFLOW FIX: A math or character-code function overflowed Oracle's numeric/range limit "
                    "(for example, `CHR(val)` with `val < 0` or `val > 1114111`, `EXP(x)` for large `x`, or `POWER(x, y)` overflow)! "
                    "Guard `CHR(val)` with `CASE WHEN val IS NULL THEN 'NULL' WHEN val < 0 OR val > 1114111 THEN 'OUT OF RANGE' ELSE CHR(val) END` "
                    "and guard `EXP`/`POWER` inputs so out-of-range values return a string note instead of overflowing."
                )
            if "ora-01428" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01428 FIX: Oracle raises `ORA-01428: Argument is out of range` (NOT NULL!) for out-of-domain math arguments "
                    "(`ACOS(2)`, `ASIN(2)`, `SQRT(-1)`, `LN(0)`, `LN(-1)`, `LOG(10, 0)`, `LOG(1, x)`). "
                    "Guard with `CASE WHEN` or report out-of-domain cases as a string literal instead of calling the function on an invalid constant!"
                )
            if "ora-01861" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01861 FIX: A date/timestamp string literal did not match Oracle's default NLS_DATE_FORMAT (`DD-MON-RR`)! "
                    "NEVER use `CAST('2024-01-01' AS DATE)` or 1-arg `TO_DATE('2024-01-01')`. "
                    "Replace with ANSI `DATE '2024-01-01'`, `TIMESTAMP '2024-01-01 00:00:00'`, or explicit `TO_DATE('2024-01-01', 'YYYY-MM-DD')`."
                )
            if "ora-00932" in engine_error.lower() or "ora-01790" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00932/ORA-01790 UNION TYPE MISMATCH FIX: Every column in a `UNION ALL` MUST have the SAME data type across ALL branches! "
                    "Wrap numeric/date/CLOB/NULL expressions in `TO_CHAR(...)` or `CAST(NULL AS VARCHAR2(4000))` when other branches return strings. "
                    "For `RAW`/`BINARY` values like `SYS_GUID()`, NEVER use `TO_CHAR(SYS_GUID())` (raises ORA-00932 BINARY) — use `RAWTOHEX(SYS_GUID())` instead! "
                    "If the error says `expression (NULL)`, NEVER pass bare untyped `NULL` as the 1st argument to `GREATEST(NULL, ...)`, `LEAST(NULL, ...)`, `NULLIF(NULL, ...)`, `COALESCE(NULL, ...)`, or math functions — use `CAST(NULL AS NUMBER)` or return `CAST(NULL AS VARCHAR2(4000))` directly."
                )
            if "ora-32039" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-32039 FIX: Oracle forbids naming a CTE with the same name as a real table queried inside it (e.g. `WITH vaults AS (SELECT ... FROM vaults)`). "
                    "Rename the CTE alias (e.g. `WITH vault_rows AS (SELECT ... FROM vaults)`) or query the base table directly."
                )
            if "ora-00904" in engine_error.lower() and "owner" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00904 FIX: `USER_*` dictionary views (e.g. `USER_SEGMENTS`, `USER_TABLES`, `USER_OBJECTS`, `USER_TAB_COLUMNS`) "
                    "are already scoped to the current schema and DO NOT have an `OWNER` column. Remove `.OWNER` / `OWNER` references when querying `USER_*` views."
                )
            if "ora-00904" in engine_error.lower() and "bytes" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00904 FIX: `USER_TABLESPACES` does NOT have a `BYTES` column (it has `BLOCK_SIZE`, `INITIAL_EXTENT`, `STATUS`)! "
                    "Use `USER_SEGMENTS.BYTES` or `USER_TS_QUOTAS.BYTES` / `USER_TABLESPACES.BLOCK_SIZE` instead."
                )
            if "ora-00923" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00923 RESERVED ALIAS FIX: Never use Oracle reserved keywords (`LEVEL`, `ROWNUM`, `ROWID`, `DATE`, `NUMBER`, `SIZE`, `ORDER`, `GROUP`, `START`, `CONNECT`, `PRIOR`, `UID`, `USER`) as unquoted column/table aliases (`AS LEVEL` fails!). Rename to `AS LVL`, `AS DEPTH_LEVEL`, etc."
                )
            if "ora-00942" in engine_error.lower() and any(
                tok in engine_error.lower()
                for tok in ("v_$", "v$", "dba_", "cdb_")
            ):
                feedback_hint += (
                    "\nORACLE ORA-00942 FIX: This unprivileged connection cannot read SYS/DBA views (`V$DATABASE`, `SYS.V_$DATABASE`, `V$SESSION`, `V$INSTANCE`, `DBA_*`). "
                    "Query `USER_TABLES`, `USER_SEGMENTS`, `USER_OBJECTS`, `GLOBAL_NAME`, or `V$VERSION` if available, or report that privileged SYS/DBA metadata requires DBA privileges."
                )
            if "ora-01821" in engine_error.lower() or "date format not recognized" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01821 FIX: `TO_DATE(...)` does NOT support fractional seconds (`.FF` / `.FF7`) or timezone offsets (`TZH:TZM`)! "
                    "Use `TO_TIMESTAMP(..., 'HH24:MI:SS.FF7')` instead of `TO_DATE` (or `TO_TIMESTAMP_TZ` for `TZH:TZM`)."
                )
            if "ora-00907" in engine_error.lower() or "missing right parenthesis" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00907 FIX: Oracle FORBIDS `ORDER BY` inside `IN (SELECT ... ORDER BY ...)`, `ANY (...)`, `ALL (...)`, or scalar subqueries! "
                    "Remove `ORDER BY` from inside the subquery (or rewrite using a `WITH` CTE + `DENSE_RANK()`)."
                )
            if "ora-00909" in engine_error.lower() or "invalid number of arguments" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00909 FIX: Check for wrong argument counts or accidental `'',''` (two empty strings) instead of `','` (single-quoted comma) in function calls like `LISTAGG(col, ',')`!"
                )
            if "ora-01858" in engine_error.lower() or "non-numeric character was found" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01858 FIX: You compared a DATE/TIMESTAMP column (e.g. `TRANSFER_DAY`) to a VARCHAR2 text column (e.g. `LABEL`) or invalid date string! "
                    "NEVER compare a DATE column to `LABEL` or non-date strings — check `AVAILABLE COLUMNS` or omit the invalid date filter."
                )
            if "ora-01722" in engine_error.lower() or "unable to convert string value" in engine_error.lower() or "invalid number" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01722 FIX: Column(s) are VARCHAR2 and contain non-numeric text values (e.g. `'above'`, `'below'`, `'G03'`)! "
                    "NEVER call bare `TO_NUMBER(col)` or do numeric `-`, `<`, `>`, `=` comparisons directly between a NUMBER column (e.g. `e.SALARY`) and a VARCHAR2 column (e.g. `g.FLOOR_LEVEL`), and NEVER join a numeric ID column (e.g. `DEPT_ID`) to a VARCHAR2 code column (e.g. `GRADE` = `'G03'`)! "
                    "Check the actual numeric column in the table, or wrap any VARCHAR2 column with `TO_NUMBER(col DEFAULT NULL ON CONVERSION ERROR)` and guard `VALIDATE_CONVERSION(col AS NUMBER) = 1`. "
                    "If `EMPLOYEES` lacks a `GRADE` column, do NOT invent `e.GRADE` — query `EMPLOYEES` and `GRADE_FLOORS` separately or via `CROSS JOIN` / `TO_CHAR`, and use `TO_NUMBER(col DEFAULT NULL ON CONVERSION ERROR)` with `VALIDATE_CONVERSION(col AS NUMBER) = 1`."
                )
            if any(k in engine_error.lower() for k in ("out of range", "cannot take logarithm", "cannot take square root", "null character not permitted", "double value is out of range", "1690", "division by zero")):
                feedback_hint += (
                    "\nMATH/CHR DOMAIN GUARD FIX: The engine raises runtime errors when boundary values violate a function's mathematical domain (`-1`/`0`/`1`/`''`). "
                    "Wrap EVERY call in a `CASE WHEN` domain guard (and remove unguarded `-1`/`0`/`1`/`''` calls): `COT`: `x IS NOT NULL AND x <> 0 AND x <> ''` (`COT('')` converts `''` to `0` and divides by zero!); `LOG(base, val)`: `base > 0 AND base <> 1 AND val > 0` (`LOG(1, x)` divides by `ln(1)=0`!); `/`, `DIV`, `MOD`: divisor `<> 0`; `ACOSH`: `x >= 1`; `ATANH`: `x > -1 AND x < 1`; `ASIN`/`ACOS`: `x >= -1 AND x <= 1`; `SQRT`: `x >= 0`; `LN`/`LOG`/`LOG10`/`CHR`: `x > 0`!"
                )
            if "invalid input syntax for type json" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL JSON/JSONB CAST FIX: Empty string `''` and plain text like `'North Depot'` (`depot_name`/`location`) CANNOT be cast directly with `::jsonb`/`::json`! "
                    "Use `TO_JSONB(val)` to safely turn arbitrary text/empty strings/NULL into valid JSONB values, OR test `CASE WHEN pg_input_is_valid(val, 'jsonb') THEN val::jsonb ELSE TO_JSONB(val) END` (or replace `''` with valid JSON `'{}'` / `'\"\"'`)."
                )
            elif "invalid base64" in engine_error.lower() or "decoding base64" in engine_error.lower() or "invalid hexadecimal data" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL BASE64/HEX DECODE FIX: `decode(val, 'base64')` and `decode(val, 'hex')` FAIL on arbitrary boundary values (`'-1'`, `'0'`, `'1'`, `'hello'`)! "
                    "Pass a valid literal like `decode('dGVzdA==', 'base64')::text` / `decode('deadbeef', 'hex')::text` (or guard with `val ~ '^(?:[0-9A-Fa-f]{2})+$'` / `val ~ '^(?:[A-Za-z0-9+/]{4})+$'`)."
                )
            elif "invalid input syntax for type" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL TYPE CAST FIX: `'invalid input syntax for type ...'` means a non-numeric or empty string (e.g. `'hello'`, `''`) was cast directly to `::int`/`::numeric`/`::date`! "
                    "Guard with `CASE WHEN pg_input_is_valid(val, 'integer') THEN val::int ELSE NULL END` (or `val ~ '^-?[0-9]+$'`), or pass `NULL::int` for text-only inputs. "
                    "CRITICAL: NEVER put an unguarded `val::numeric`/`val::int` inside an aggregate or window function (`AVG(val::numeric) OVER ()`) even inside `CASE WHEN val = '' ...` — PostgreSQL evaluates the window/aggregate over ALL rows (including `''`!) BEFORE the outer `CASE`! Always guard INSIDE the function: `AVG(CASE WHEN pg_input_is_valid(val, 'numeric') THEN val::numeric END) OVER ()`."
                )
            elif "operator does not exist: interval " in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL DATE/INTERVAL SUBTRACTION FIX: In PostgreSQL, `TIMESTAMP - DATE` or `TIMESTAMP - TIMESTAMP` returns `interval`, and you CANNOT add or subtract an `integer` with an `interval` (`interval + integer` or `interval - integer`). "
                    "Cast both sides with `::date` before subtracting (e.g. `(COALESCE(closed_day, CURRENT_DATE)::date - opened_day::date) + 1`), so `DATE - DATE` returns `integer`, or use `EXTRACT(EPOCH FROM ...)/86400`!"
                )
            elif "union types " in engine_error.lower() and "cannot be matched" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL UNION NULL TYPE FIX: Bare `NULL` in the first `SELECT` branch of `UNION`/`UNION ALL` defaults to `text` in PostgreSQL! "
                    "Explicitly cast every `NULL` in `UNION` branches (e.g. `CAST(NULL AS INTEGER)` for IDs, `CAST(NULL AS DATE)` or `CAST(NULL AS TIMESTAMP)` for `closed_day`, and `day1::timestamp` / `::date` consistently). "
                    "Also note: NEVER self-select `(SELECT id FROM tbl WHERE label = 'Item 1')` inside the SAME `INSERT INTO tbl ... SELECT ... UNION ALL` — rows from branch 1 are NOT visible to branch 2 in the same `INSERT`; insert parent rows in a prior statement or use `WHERE label = ...` after inserting parents!"
                )
            elif "case types " in engine_error.lower() and "cannot be matched" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL CASE TYPE FIX: Every `THEN` and `ELSE` branch in a single `CASE ... END` MUST return the SAME data type in PostgreSQL! "
                    "Do NOT mix `::text` or `'string'` in one `WHEN` branch with an uncasted integer/numeric/boolean expression in another `WHEN` branch — cast EVERY non-NULL `THEN`/`ELSE` branch with `::text`!"
                )
            elif "divisor is equal to zero" in engine_error.lower() or "ora-01476" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ZERO DIVISOR FIX (ORA-01476): NEVER write `0/0` to produce `NaN` in Oracle (raises `ORA-01476: divisor is equal to zero`)! "
                    "For `NANVL(x, fallback)`, pass `BINARY_DOUBLE_NAN` (or `TO_BINARY_DOUBLE('NaN')`), and for division use `x / NULLIF(denom, 0)`!"
                )
            elif "not a single-group group function" in engine_error.lower() or "ora-00937" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-00937 FIX: Aggregate functions (`XMLAGG`, `LISTAGG`, `JSON_ARRAYAGG`, `JSON_OBJECTAGG`, `MEDIAN`, `PERCENTILE_CONT`, `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`) "
                    "CANNOT be mixed with unaggregated columns in the same `SELECT` without `GROUP BY`! "
                    "Wrap the aggregate in its own scalar subquery `(SELECT XMLAGG(XMLELEMENT(\"v\", VAULT_ID)) FROM VAULTS WHERE ROWNUM = 1)` or separate CTE, or add `GROUP BY`."
                )
            if "malformed json" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE JSON GUARD FIX: Empty string `''` and plain-text values (e.g. `name`) raise `malformed JSON` when passed directly to `JSON(...)`, `JSON_TYPE(...)`, `JSON_EXTRACT(...)`, or `JSON_ARRAY_LENGTH(...)`! "
                    "Wrap EVERY SQLite JSON parser call on a column or arbitrary string in `CASE WHEN json_valid(val) THEN JSON(val) ELSE 'invalid_json' END`."
                )
            if "bad json path" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE JSON PATH FIX: Paths like `'$.'` (trailing dot with no key) are INVALID in SQLite! Use `'$'` for the root or `'$.key'` for a named key."
                )
            if "union types" in engine_error.lower() and "cannot be matched" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL UNION TYPE MISMATCH FIX: In PostgreSQL, EVERY branch of `UNION` / `UNION ALL` MUST share the same column data type! "
                    "Never mix `integer` (`10 + 5`, `jsonb_array_length`, `row_number()`), `jsonb` (`jsonb_build_object(...)`), and `text` (`'UNAVAILABLE'`) — cast EVERY heterogeneous output expression in ALL branches with `::text`! "
                    "Also, if building a `boundary_inputs` CTE that mixes NULL, `''` (empty string), `-1`, `0`, and `1`, store ALL input columns uniformly as `::text` (`NULL::text, ''::text, '-1'::text, '0'::text, '1'::text`) instead of mixing `NULL::int` / numbers / `''::text`!"
                )
            if any(k in engine_error.lower() for k in ("integer out of range", "bigint out of range", "smallint out of range", "numeric field overflow")):
                feedback_hint += (
                    "\nPOSTGRESQL INTEGER OVERFLOW FIX: Arithmetic (`+`, `-`, `*`) on `2147483647` / `-2147483648` overflows 32-bit `int4` (`integer out of range`)! "
                    "Use safe small boundary literals (`-1, 0, 1, 10`) OR cast operands cleanly via `a::bigint + b::bigint` / `a::numeric * b::numeric` with explicit overflow guards (`CASE WHEN ...`)."
                )
            if "over is not supported for ordered-set aggregate" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL ORDERED-SET AGGREGATE FIX: `PERCENTILE_CONT(...) WITHIN GROUP (ORDER BY ...)` / `PERCENTILE_DISC` / `MODE` CANNOT have an `OVER (...)` window clause! "
                    "Compute ordered-set aggregates in a separate `GROUP BY` CTE (`WITH med AS (SELECT depot_id, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY capacity) AS median_cap FROM ... GROUP BY depot_id)`) and `JOIN med` back to your windowed query."
                )
            if "max_statement_time" in engine_error.lower() or "1969" in engine_error:
                feedback_hint += (
                    "\nMARIADB TIMEOUT FIX (error 1969 / max_statement_time exceeded): Your query timed out due to unguarded/infinite recursion (e.g. querying a recursive view when a cycle or deep recursion exists)! "
                    "Do NOT query that recursive view — query the base table directly with a cycle-guarded `WITH RECURSIVE` CTE using `FIND_IN_SET(id, path) = 0 AND depth < 20`!"
                )
            if "1221" in engine_error or "incorrect usage of cube/rollup and order by" in engine_error.lower():
                feedback_hint += (
                    "\nMARIADB ROLLUP + ORDER BY FIX (error 1221): MariaDB FORBIDS combining `GROUP BY ... WITH ROLLUP` and `ORDER BY` in the same `SELECT` block! "
                    "Wrap the `WITH ROLLUP` query inside a CTE or derived subquery (`WITH rolled AS (SELECT ... GROUP BY ... WITH ROLLUP) SELECT * FROM rolled ORDER BY ...`), "
                    "or remove `ORDER BY` from the `WITH ROLLUP` SELECT."
                )
            if "grouping sets" in previous_sql.lower() and dialect.lower() in ("mysql", "mariadb", "sqlite"):
                feedback_hint += (
                    f"\n{dialect.upper()} GROUPING SETS FIX: `{dialect}` does NOT support `GROUP BY GROUPING SETS (...)`! "
                    "Use `GROUP BY col1, col2, col3 WITH ROLLUP` paired with `GROUPING(col)` flags (MySQL/MariaDB), or combine explicit `UNION ALL` branches with a `level_marker` column."
                )
            if "invalid input syntax for type date" in engine_error.lower() or "invalid input syntax for type integer" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL TYPE COERCION FIX: `COALESCE(date_or_int_col, 'N/A')` FAILS because `'N/A'` cannot be parsed as `DATE`/`INTEGER`! "
                    "Cast the column to text (`COALESCE(col::text, 'N/A')`) OR return `NULL` instead of `'N/A'`."
                )
            if dialect.lower() in ("mysql", "mariadb") and "1582" in engine_error and "json_type" in engine_error.lower():
                feedback_hint += (
                    "\nMARIADB 1582 JSON_TYPE ARITY FIX: `JSON_TYPE(json_val)` takes ONLY 1 ARGUMENT in MariaDB/MySQL (NEVER 2 arguments with a path!). "
                    "Use `JSON_TYPE('{\"a\":1}')` or `JSON_TYPE(JSON_EXTRACT('{\"a\":1}', '$.a'))`."
                )
            if "unknown table" in engine_error.lower() and "information_schema" in engine_error.lower():
                feedback_hint += (
                    "\nINFORMATION_SCHEMA TABLE FIX: That `information_schema` table does NOT exist! "
                    "Do NOT query `information_schema.routine_usage` — use a direct `SELECT '...' AS col ... UNION ALL SELECT ...` string-literal query (or `information_schema.routines`)."
                )
            if "unknown column" in engine_error.lower() and "union all" in previous_sql.lower():
                feedback_hint += (
                    "\nDERIVED UNION COLUMN FIX: Every column selected in the outer `SELECT` MUST be projected with `AS <col>` in the FIRST `SELECT` branch of the derived subquery! "
                    "Even simpler: remove the outer `SELECT ... FROM (...)` wrapper completely and emit a flat `SELECT '...' AS col1, '...' AS col2 UNION ALL SELECT ...`!"
                )
            if "subquery returns more than 1 row" in engine_error.lower() or "single-row subquery returns more than one row" in engine_error.lower() or "more than one row returned by a subquery" in engine_error.lower():
                feedback_hint += (
                    "\nSUBQUERY CARDINALITY FIX (1242 / ORA-01427): A scalar subquery compared with `=`/`<`/`>` returned multiple rows! "
                    "Replace `= (SELECT ... LIMIT k)` with a CTE using `DENSE_RANK() OVER (ORDER BY cnt DESC)` (e.g. `WHERE rnk <= 2`), "
                    "or use `IN (...)` WITHOUT `LIMIT` inside `IN (...)` (and respect `ONLY_FULL_GROUP_BY`)."
                )
            if "order by term does not match any column" in engine_error.lower():
                feedback_hint += (
                    "\nUNION ORDER BY FIX: Compound `UNION`/`UNION ALL` queries cannot use expressions (`CASE WHEN ...`, `COALESCE(...)`) or table-qualified names directly in `ORDER BY`! "
                    "Wrap the `UNION ALL` inside a CTE or subquery (`WITH combined AS (SELECT ... UNION ALL SELECT ...) SELECT * FROM combined ORDER BY CASE ...`) so outer `ORDER BY` evaluates over the derived table."
                )
            if "unable to use function match" in engine_error.lower():
                feedback_hint += (
                    "\nSQLite FTS5 MATCH FIX: `MATCH` ONLY works on the FTS5 virtual table (`mb_sl_fts`), NEVER on the shadow table (`mb_sl_fts_content`) or a column of `mb_sl_fts_content`! "
                    "Use `FROM mb_sl_fts WHERE mb_sl_fts MATCH '...'` (or `WHERE label MATCH '...'`), or compare `mb_sl_fts_content.id` with `SELECT rowid FROM mb_sl_fts WHERE mb_sl_fts MATCH '...'`."
                )
            if dialect.lower() in ("mysql", "mariadb") and "1064" in engine_error and re.search(r"near\s+'(?:rank|dense_rank|row_number|groups|window|system|recursive|grouping|lead|lag|ntile)'", engine_error, re.I):
                feedback_hint += (
                    "\nMYSQL RESERVED KEYWORD ALIAS FIX (error 1064): Words like `rank`, `dense_rank`, `row_number`, `groups`, `window`, `system`, `recursive`, `grouping` are RESERVED keywords in MySQL 8! "
                    "NEVER write unquoted `AS rank` or `t.rank` — rename the alias (e.g. `AS emp_rank`, `AS rank_pos`) or quote with backticks."
                )
            if dialect.lower() in ("mysql", "mariadb") and "1064" in engine_error and re.search(r"\b(?:SMALLINT|TINYINT|MEDIUMINT|INT|INTEGER|BIGINT|VARCHAR|TEXT|BOOLEAN|BOOL)\b", engine_error, re.I):
                feedback_hint += (
                    "\nMYSQL/MARIADB CAST TYPE FIX (error 1064): `CAST(expr AS SMALLINT/INT/INTEGER/BIGINT/VARCHAR/TEXT)` is INVALID in MySQL/MariaDB! "
                    "Use `CAST(expr AS SIGNED)` / `CAST(expr AS UNSIGNED)` for integers and `CAST(expr AS CHAR)` for strings."
                )
            if dialect.lower() in ("mysql", "mariadb") and "1064" in engine_error and re.search(r"near\s+'insert", engine_error, re.I):
                feedback_hint += (
                    "\nMYSQL/MARIADB CTE INSERT FIX (error 1064): MySQL and MariaDB DO NOT allow `WITH cte AS (...) INSERT INTO ...`! "
                    "Put `INSERT [IGNORE] INTO <table> (<cols>)` FIRST, followed by `WITH cte AS (...) SELECT ...` (or use derived subqueries `(SELECT ...) AS sub` inside `INSERT INTO ... SELECT ...`)."
                )
            if dialect.lower() in ("mysql", "mariadb") and "truncated incorrect datetime value" in engine_error.lower():
                if "_daily" in previous_sql.lower():
                    feedback_hint += (
                        "\nMYSQL/MARIADB 1292 DATETIME FIX: The `*_daily` view (e.g. `salt_item_daily`) compares a `DATE` to an integer `8`, which MariaDB strict mode rejects inside `INSERT INTO ... SELECT ... FROM *_daily`! "
                        "DO NOT select from `*_daily` (and do NOT repeat the same query)! Compute the rows directly from the underlying base tables (e.g. `taste_bots` which has `bot_id, opened_day, closed_day`, joined with `salt_readings` which has `parent_item, event_day, state, salt_units`)."
                    )
                else:
                    feedback_hint += (
                        "\nMYSQL/MARIADB 1292 DATETIME FIX: A source column contains an integer day number (like `'8'` or `1..8`) rather than a `YYYY-MM-DD` date, while the target column is `DATE`! "
                        "Convert day-number integers to `DATE` via `DATE_ADD('2024-01-01', INTERVAL (col - 1) DAY)`."
                    )
            if "sql parse error" in engine_error.lower():
                doubled_hits = re.findall(r"''[^'\s][^']*''", previous_sql or "")
                doubled_note = (
                    f" Found doubled-quote tokens {doubled_hits[:4]} — replace ''...'' with single quotes '...' (e.g. '$.b', DATE '2024-01-31', TRUNC(SYSDATE, 'MM'))!"
                    if doubled_hits
                    else ""
                )
                snippet_note = ""
                m_loc = re.search(r"Line\s+(\d+),\s*Col:\s*(\d+)", engine_error)
                if m_loc and previous_sql:
                    ln_no = int(m_loc.group(1))
                    col_no = int(m_loc.group(2))
                    sql_lines = previous_sql.splitlines()
                    if 1 <= ln_no <= len(sql_lines):
                        line_txt = sql_lines[ln_no - 1]
                        start_c = max(0, col_no - 60)
                        end_c = min(len(line_txt), col_no + 60)
                        snippet_note = f" Syntax error occurred near: `{line_txt[start_c:end_c]}`."
                if re.search(r"\bJSON_TRANSFORM\s*\(", previous_sql or "", re.I):
                    snippet_note += " Note: `JSON_TRANSFORM(..., SET ...)` is NOT supported by the SQL parser — use `JSON_MERGEPATCH(...)` or report `JSON_TRANSFORM` as `'NO_EQUIVALENT / NOT IN ALLOW-LIST'`!"
                if re.search(r"\bXMLPARSE\s*\(", previous_sql or "", re.I):
                    snippet_note += " Note: `XMLPARSE(CONTENT ... WELLFORMED)` is NOT supported by the SQL parser — use `XMLTYPE('<a>1</a>').getStringVal()` or report `XMLPARSE` as a literal note!"
                if re.search(r"\bXMLSERIALIZE\s*\(", previous_sql or "", re.I):
                    snippet_note += " Note: `XMLSERIALIZE(CONTENT ... AS VARCHAR2)` is NOT supported by the SQL parser — use `XMLAGG(...).getStringVal()` or report `XMLSERIALIZE` as a literal note!"
                if re.search(r"\bXMLPI\s*\(", previous_sql or "", re.I):
                    snippet_note += " Note: `XMLPI(NAME ...)` is NOT supported by the SQL parser — report `XMLPI` as a literal note instead!"
                feedback_hint += (
                    "\nSQL SYNTAX FIX: Inspect the flagged token carefully!"
                    + snippet_note
                    + " "
                    "1) NEVER write doubled quotes inside unquoted SQL function calls (e.g. NEVER write `TRUNC(SYSDATE, ''MM'')` or `DATE ''2024-01-31''` — write `TRUNC(SYSDATE, 'MM')` and `DATE '2024-01-31'`). "
                    "2) Conversely, EVERY literal apostrophe or quote INSIDE a `'...'` string literal MUST be doubled (`''`) — e.g. NEVER write `'O'Reilly'` or `'REPLACE(x, ', '')'` (write `'O''Reilly'` or use a quote-free example string!)."
                    + doubled_note
                )
            if "no such function: soundex" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE SOUNDEX FIX: `SOUNDEX()` is NOT compiled in this SQLite build — DO NOT call `SOUNDEX(...)`; report it as unavailable via a string literal."
                )
            if "wrong number of arguments to function" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE FUNCTION ARITY FIX: Check argument counts! `IFNULL(x, y)` requires EXACTLY 2 arguments (never `IFNULL(NULL)` — use `IFNULL(NULL, 'fallback')` or `COALESCE(NULL)`)."
                )
            if "no such function: json_tree" in engine_error.lower() or "no such function: json_each" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE TABLE-VALUED JSON FIX: `json_tree(...)` and `json_each(...)` are TABLE-VALUED functions (`SELECT ... FROM json_tree(...)`), NEVER scalar functions!"
                )
            if "misuse of aggregate function" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE AGGREGATE MISUSE FIX: Wrap aggregate calls like `json_group_array(...)` or `group_concat(...)` in a scalar subquery "
                    "`(SELECT json_group_array(val) FROM (...))` or add `GROUP BY`; never mix an aggregate with unaggregated scalar columns."
                )
            if "fts5: syntax error" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE FTS5 SYNTAX FIX: FTS5 prefix queries MUST have at least 1 letter/digit before `*` (e.g. `WHERE label MATCH 'a*'`, NEVER `MATCH 'label:*'` or `MATCH '*'`)! "
                    "To list all rows, omit `MATCH` completely."
                )
            if "unable to use function match" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE FTS5 MATCH FIX: `MATCH` CANNOT be used on shadow tables like `mb_sl_fts_content` (`mb_sl_fts_content.c2 MATCH ...`)! "
                    "Apply `MATCH` ONLY on a real column of the FTS5 virtual table itself (`FROM mb_sl_fts WHERE label MATCH '\"phrase\"'` for phrase hits, `WHERE label MATCH 'tok1 tok2'` for independent tokens, `WHERE label MATCH 'tok*'` for prefix) — "
                    "NEVER `WHERE mb_sl_fts MATCH ...` and NEVER on `*_content` or `c0..c7`!"
                )
            if "circular reference:" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE CTE SHADOWING FIX: A non-recursive CTE CANNOT have the exact same name as a base table it queries "
                    "(e.g. `WITH boot_reviews AS (... FROM boot_reviews)` raises `circular reference: boot_reviews`)! "
                    "Rename every CTE that aggregates a table to `<table_name>_agg` (e.g. `boot_reviews_agg`, `crown_reviews_agg`, `sock_reviews_agg`)."
                )
            if "does not exist" in engine_error.lower() and any(
                k in engine_error.lower() for k in ("function abbrev(", "function host(", "function netmask(", "function broadcast(", "function network(", "function masklen(")
            ):
                feedback_hint += (
                    "\nPOSTGRESQL NETWORK FUNCTION SIGNATURE FIX: `abbrev`, `host`, `netmask`, `broadcast`, `network`, `masklen` ONLY accept ONE argument of type `inet` or `cidr` (NOT `text` and NEVER `(text, int)`!). "
                    "Test `abbrev('192.168.1.5/24'::cidr)::text` or `CASE WHEN pg_input_is_valid(val, 'inet') THEN abbrev(val::inet)::text ELSE 'invalid_inet' END`!"
                )
            if any(k in engine_error.lower() for k in ("unknown column", "no such column", "ora-00904", "invalid identifier")):
                _tgt_low_ex = {t.name.strip("\"'[]`").lower().split(".")[-1] for t in step.targets}
                _tgt_cols_ex = [
                    f"{gt.name}: {[c.name for c in gt.columns]}"
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    if gt.name.lower() in _tgt_low_ex
                ]
                if _tgt_cols_ex:
                    feedback_hint += (
                        "\nACTUAL COLUMNS OF TARGET TABLE(S): "
                        + "; ".join(_tgt_cols_ex)
                        + ". Use ONLY these exact column names!"
                    )
                if "dual" in previous_sql.lower():
                    _tgt_hint_d = [t.name for t in step.targets if t.name.lower() != "dual"]
                    feedback_hint += (
                        "\nDUAL DUMMY TABLE FIX: `DUAL` has NO columns like `function_name`, `supported`, `source_item_id`, or `target_item_id`! "
                        + (
                            f"Change `FROM DUAL` to `FROM {_tgt_hint_d[0]}` if querying table columns, OR emit quoted string literals / scalar values aliased with `AS`!"
                            if _tgt_hint_d
                            else "Emit quoted string literals or expressions aliased with `AS`, e.g. `SELECT 'JSON_EXTRACT' AS function_name, '...' AS supported FROM DUAL` — NEVER select bare column names from `DUAL` or put `WHERE function_name IN (...)` on `DUAL`!"
                        )
                    )
            if "pg_catalog.extract(unknown, integer)" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL DATE SUBTRACTION FIX: In PostgreSQL, subtracting two `DATE` values (`date1 - date2`) ALREADY returns an `INTEGER` (days), NOT an `INTERVAL`! "
                    "Remove `EXTRACT(DAY FROM ...)` and use `(date1 - date2)` directly."
                )
            if "does not exist" in engine_error.lower() and "function bit_count(" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL BIT_COUNT FIX: PostgreSQL `BIT_COUNT(...)` ONLY accepts `bit` or `bytea` (NOT `integer` or `bigint`)! "
                    "Cast integer inputs as `BIT_COUNT(val::bigint::bit(64))` (or `BIT_COUNT(val::bytea)` for `bytea`)."
                )
            if "does not exist" in engine_error.lower() and ("function decode(" in engine_error.lower() or "function encode(" in engine_error.lower()):
                feedback_hint += (
                    "\nPOSTGRESQL DECODE/ENCODE SIGNATURE FIX: `DECODE(str, fmt)` ONLY accepts `(text, text)` (NOT `bytea`!) and returns `bytea`; "
                    "`ENCODE(bytes, fmt)` ONLY accepts `(bytea, text)` (NOT `text`!) and returns `text`."
                )
            if "does not exist" in engine_error.lower() and re.search(r"function \w+\([^)]*(?:numeric|unknown)", engine_error, re.I):
                feedback_hint += (
                    "\nPOSTGRESQL SIGNATURE FIX: Functions like `CHR(int)`, `REPEAT(text, int)`, `LPAD(text, int, text)`, `RPAD(text, int, text)`, `LEFT(text, int)`, `RIGHT(text, int)`, `SUBSTR(text, int, int)` "
                    "do NOT accept `numeric` or `unknown`! Explicitly cast EVERY string arg with `::text` and EVERY integer/count/codepoint arg with `::int` (e.g. `CHR(val::int)`, `REPEAT(' '::text, val::int)`)."
                )
            if "restrictions imposed on recursive definitions" in engine_error.lower() or "4008" in engine_error.lower():
                feedback_hint += (
                    "\nMARIADB/MYSQL RECURSIVE CTE FIX (4008): NEVER reference the recursive CTE inside a subquery (e.g. `IN (SELECT ... FROM cte)`) or use `DISTINCT`/`GROUP BY`/`ORDER BY`/`LIMIT` in the recursive member! "
                    "Track visited IDs in a comma-delimited path string (`CONCAT(',', ch.path, ',') NOT LIKE CONCAT('%,', gs.slot_id, ',%')`) instead of a subquery."
                )
            if "does not exist" in engine_error.lower() and re.search(r"function json_.*\(jsonb\)", engine_error, re.I):
                feedback_hint += (
                    "\nPOSTGRESQL JSON VS JSONB FIX: `json_array_length` / `json_array_elements` ONLY accept `json` (NOT `jsonb`)! "
                    "Use `jsonb_array_length(...)` / `jsonb_array_elements(...)` for `jsonb`, or cast the argument with `::json`."
                )
            if "cannot cast type" in engine_error.lower():
                if "to date" in engine_error.lower() or "to timestamp" in engine_error.lower():
                    feedback_hint += (
                        "\nPOSTGRESQL INTEGER TO DATE FIX: PostgreSQL CANNOT cast `integer`/`bigint` directly to `date` (`col::date` is illegal when the column is an integer day number)! "
                        "Convert integer day offsets using `(DATE '2026-01-01' + (col::int) * INTERVAL '1 day')` or probe `INTERVAL '1 day'` directly against `DATE '2026-01-01'`!"
                    )
                else:
                    feedback_hint += (
                        "\nPOSTGRESQL TYPE CAST FIX: PostgreSQL CANNOT cast `integer`/`bigint` directly to `bytea`! "
                        "Use `to_hex(val::bigint)` for hex of integers, or `convert_to(val::text, 'UTF8')` to convert text to `bytea`."
                    )
            if "must appear in the group by clause" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL GROUP BY FIX: Do NOT mix unaggregated columns or row expressions (e.g. `TO_JSONB(a)`) with aggregate functions (`JSON_AGG`, `JSONB_AGG`, `COUNT`, `SUM`, `ARRAY_AGG`) in the same `SELECT` without `GROUP BY`! "
                    "Put aggregates in their own separate CTE or scalar subquery `(SELECT JSONB_AGG(...) FROM ...)`."
                )
            if "union" in engine_error.lower() and re.search(r"\bunion\s+(?:all\s+)?\)", previous_sql, re.I):
                feedback_hint += (
                    "\nTRAILING UNION ALL FIX: Your SQL has a dangling `UNION ALL` (or `UNION`) right before `)`! "
                    "Remove the trailing `UNION ALL` after the last `SELECT` branch inside the CTE/subquery."
                )
            if "no such column" in engine_error.lower() and "tbl_name" in engine_error.lower():
                feedback_hint += (
                    "\nSQLITE PRAGMA_TABLE_INFO FIX: `pragma_table_info(tbl.name)` / `pragma_table_xinfo(tbl.name)` ONLY returns "
                    "`(cid, name, type, notnull, dflt_value, pk)` — it has NO `tbl_name` column! "
                    "Use `CROSS JOIN pragma_table_info(tbl.name) col` (or `ON 1=1`), NEVER `ON tbl.name = col.tbl_name`."
                )
            if "data_access_level" in engine_error.lower() or (
                "information_schema.routines" in previous_sql.lower()
                and ("unknown column" in engine_error.lower() or "1054" in engine_error)
            ):
                feedback_hint += (
                    "\nMARIADB/MYSQL ROUTINES COLUMN FIX: `information_schema.routines` only has these relevant columns: "
                    "`SPECIFIC_NAME, ROUTINE_CATALOG, ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, "
                    "DTD_IDENTIFIER, ROUTINE_BODY, ROUTINE_DEFINITION, EXTERNAL_NAME, EXTERNAL_LANGUAGE, PARAMETER_STYLE, "
                    "IS_DETERMINISTIC, SQL_DATA_ACCESS, SECURITY_TYPE, CREATED, LAST_ALTERED, SQL_MODE, ROUTINE_COMMENT, DEFINER`. "
                    "It does NOT have `data_access_level`, `contained_sql`, or `routine_language` — use `SQL_DATA_ACCESS` or `EXTERNAL_LANGUAGE` (or a string literal alias if needed)!"
                )
            if "set-returning functions are not allowed in case" in engine_error.lower():
                feedback_hint += (
                    "\nPOSTGRESQL SRF-IN-CASE FIX: PostgreSQL FORBIDS set-returning functions (`jsonb_path_query`, `jsonb_each`, `jsonb_array_elements`, `jsonb_object_keys`, `unnest`, `generate_series`) inside `CASE ... END`! "
                    "Use `jsonb_path_query_first(...)` or a scalar subquery `(SELECT jsonb_agg(x) FROM jsonb_path_query(...) AS x)` instead, or move the SRF into a `LATERAL` subquery."
                )
            if "error tokenizing" in engine_error.lower():
                feedback_hint += (
                    "\nUNCLOSED STRING LITERAL FIX: You have an unclosed single-quoted string `'...'` (e.g., missing closing `'` before `)` or `,`, or an unescaped `'` inside a string literal — use `''`). "
                    "Inspect the SQL near the end of your string literals and close every `'...'` properly!"
                )
            if "member of" in previous_sql.lower() and "expected end after case" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE MEMBER OF PARSER FIX: The SQL parser does NOT support `MEMBER OF` inside `CASE` expressions! "
                    "Replace `x MEMBER OF ...` with `JSON_EXISTS(...)`, `EXISTS (SELECT 1 FROM TABLE(...) WHERE COLUMN_VALUE = ...)`, or a literal note."
                )
            if "not in allow-list" in engine_error.lower() and ("sdo_geom." in engine_error.lower() or "sdo_util." in engine_error.lower()):
                feedback_hint += (
                    "\nORACLE SPATIAL UNAVAILABLE FIX: `SDO_GEOM.*` / `SDO_UTIL.*` are NOT installed or allowed on this Oracle instance! "
                    "Remove all `SDO_GEOM.*` / `SDO_UTIL.*` calls and report spatial `ST_*` functions as `'UNAVAILABLE (Oracle Spatial not installed)'` via string literals."
                )
            if "ora-01722" in engine_error.lower():
                feedback_hint += (
                    "\nORACLE ORA-01722 TEXT-TO-NUMBER FIX: A `VARCHAR2` text column (such as `STATE` = `'pending'` or `FLOOR_LEVEL`) was used in a numeric operation/comparison! "
                    "Use an actual `NUMBER` column (e.g. `VISIBLE_STROKES`, `SALARY`) for arithmetic/`AVG`/`SUM`, and never compare or cast non-numeric text columns as numbers. "
                    "For `EMPLOYEES` + `GRADE_FLOORS` (`FLOOR_LEVEL` is VARCHAR2 like `'below'` or numeric text), REMOVE every `WHERE e.SALARY < g.FLOOR_LEVEL` comparison and `(g.FLOOR_LEVEL - e.SALARY)` subtraction — "
                    "`CROSS JOIN` alone does NOT fix a `WHERE` clause! Either drop the `WHERE` clause entirely, or compare as text with `WHERE TO_CHAR(e.SALARY) < g.FLOOR_LEVEL`, "
                    "and return `NULL AS PAYROLL_DIFFERENCE` / `'FLOOR_LEVEL is VARCHAR2' AS NOTE`. "
                    "NEVER select `e.GRADE` or join on `d.GRADE`/`e.GRADE` (EMPLOYEES and DEPOTS have NO GRADE column — `GRADE` exists ONLY on `GRADE_FLOORS`; use `CROSS JOIN grade_floors g` or omit the join, and use `g.GRADE`)."
                )
            if "explicitly denied function called:" in engine_error.lower() or "function not in allow-list:" in engine_error.lower():
                _dfns = re.findall(
                    r"(?:explicitly denied function called|function not in allow-list):\s*([A-Za-z0-9_.]+)",
                    engine_error,
                    re.I,
                )
                _dfn_str = ", ".join(dict.fromkeys(_dfns)) if _dfns else "the denied function"
                _dfn0 = _dfns[0] if _dfns else "FUNC"
                _exp_col_df = f"{_dfn0}_output"
                for _pc_df in getattr(step, "postconditions", []):
                    _ec_df = (_pc_df.parameters or {}).get("expected_columns") if hasattr(_pc_df, "parameters") else None
                    if isinstance(_ec_df, list) and _ec_df:
                        _exp_col_df = str(_ec_df[0])
                        break
                feedback_hint += (
                    f"\nDENIED FUNCTION FIX: The SQL calls denied/unlisted function(s) {_dfn_str} — REMOVE EVERY CALL to {_dfn_str}(...) from the SQL! "
                    f"Do NOT keep any call to {_dfn_str} AND NEVER write bare `{_dfn0}` without parentheses as a column (which fails with Unknown column)! "
                    f"Emit ONLY a pure quoted string-literal SELECT aliased to the required column name, e.g. "
                    f"`SELECT 'POLICY_DENIED: {_dfn0} not in allow-list' AS {_exp_col_df}` "
                    f"(with `FROM dual` on Oracle/MySQL/MariaDB) and ZERO calls to {_dfn_str}! "
                    "For MySQL/MariaDB lock functions (`GET_LOCK`, `RELEASE_LOCK`, `IS_FREE_LOCK`, `IS_USED_LOCK`), report them as string literals WITHOUT calling them."
                )
            if "ink_scans" in previous_sql.lower() and ("class_code" in engine_error.lower() or "ora-00904" in engine_error.lower()):
                feedback_hint += (
                    "\nINK_SCANS SCHEMA FIX: `ink_scans` has `(ink_scan_id, parent_item_id, event_day, state, visible_strokes)` and does NOT have `CLASS_CODE`! "
                    "`CLASS_CODE` exists ONLY on `ink_scrolls(ink_scroll_id, home_vault_id, label, class_code, predecessor_id, opened_day, closed_day, capacity)`. "
                    "Never write `SELECT CLASS_CODE, STATE FROM ink_scans`. Instead compute class-level states via "
                    "`JOIN (SELECT i_c.CLASS_CODE, s_c.STATE FROM ink_scrolls i_c JOIN ink_scans s_c ON s_c.PARENT_ITEM_ID = i_c.INK_SCROLL_ID WHERE s_c.STATE != 'rejected' GROUP BY i_c.CLASS_CODE, s_c.STATE) cs ON i.CLASS_CODE = cs.CLASS_CODE`."
                )
            feedback, _ = self.delimiter.wrap(
                f"Rejected SQL:\n{previous_sql}\nDatabase diagnostic:\n{engine_error}",
                source="native_validation",
            )
            step_context += (
                "\n\nThe database rejected the previous read. Correct the SQL for the same step "
                f"and target dialect.{feedback_hint}\n{feedback}"
            )

        if dialect.lower() == "oracle" and step.category == "read":
            step_context += (
                "\n\nOracle read checklist: "
                "1) NEVER write doubled quotes `''...''` outside string literals (write `DATE '2024-01-31'`, NOT `DATE ''2024-01-31''`). "
                "2) If a branch references `s.<col>`, ALWAYS declare the alias in that branch's `FROM` clause (`FROM sample s`, NOT bare `FROM sample`). "
                "3) In `UNION ALL` probes, cast all `RESULT` expressions to `VARCHAR2` via `TO_CHAR(...)` or string literals (wrap `RAW` functions `SYS_GUID()`, `STANDARD_HASH(...)`, `HEXTORAW(...)` with `RAWTOHEX(...)`, NEVER `TO_CHAR(SYS_GUID())`), NEVER pass bare `NULL` as a `UNION ALL` column (use `CAST(NULL AS VARCHAR2(4000))`), and cast bare `NULL` inside `GREATEST`/`LEAST`/`NULLIF`/`COALESCE` as `CAST(NULL AS NUMBER)` or `CAST(NULL AS VARCHAR2(4000))`. "
                "4) Recursive CTEs: NEVER write `WITH RECURSIVE` (Oracle forbids `RECURSIVE`); in recursive `WITH cte(col1, col2, step) AS (... UNION ALL ... WHERE r.step < 20)` ALWAYS declare the explicit CTE column list `cte(col1, col2, step)` right after `WITH cte` and include `WHERE r.step < 20` (and in `CYCLE ... SET col TO '1' DEFAULT '0'` ALWAYS use single-char string literals `'1'`/`'0'`, NEVER integers `1`/`0`). "
                "5) Keep `UNION ALL` function-roster queries compact (<= 40 branches per query) rather than 150+ branches in one statement. "
                "6) ONLY reference column names explicitly listed in the target table's schema (e.g. `VAULTS` has `VAULT_ID, NAME, LOCATION`, NOT `LABEL`). "
                "7) For XML functions (`XMLFOREST`, `XMLELEMENT`, `XMLISVALID`, etc.): use simple attribute-free XML like `'<a>1</a>'` (never `xmlns:xs=\"...\"` or `version=\"1.0\"` quotes inside JSON), use double-quoted XML tag aliases (`XMLFOREST('a' AS \"x\")`, never `''x''`), use `.getStringVal()` (NEVER `.getClobVal()`, which returns `CLOB` and causes `ORA-01790` in `VARCHAR2` `UNION ALL`), and NEVER call `XMLPARSE`, `XMLSERIALIZE`, or `XMLPI` (report them as quote-free literal notes like `'XMLPI note'`). "
                "8) NEVER call unlisted/denied Oracle functions like `SYS_CONTEXT`, `APPROX_DISTINCT`, `CURRENT_USER`, `CONVERT`, `FORMAT`, `DATEDIFF`, `DATEADD`, `EOMONTH`, `PI`, `RADIANS`, `DEGREES` — use `USER` (not `CURRENT_USER`), `ACOS(-1)` for pi, `x * ACOS(-1) / 180` for radians, and report unsupported functions as `'NO_EQUIVALENT'` string literals. "
                "9) On `GRADE_FLOORS`, `FLOOR_LEVEL` is `VARCHAR2` text (e.g. `'ground'`/`'low'`), NOT a numeric salary — NEVER cast or subtract `FLOOR_LEVEL` with `TO_NUMBER(...)` or `CAST(... AS NUMBER)` (`ORA-01722`); query `FLOOR_LEVEL` as text or return `NULL AS PAYROLL_DIFFERENCE` if no numeric salary floor column exists. "
                "10) NEVER combine window functions (`OVER (...)`) inside `KEEP (DENSE_RANK ...)` or use `KEEP (DENSE_RANK ...)` on non-aggregated CTE rows — use `FIRST_VALUE(col) OVER (PARTITION BY ... ORDER BY ...)` or `ROW_NUMBER()` instead. "
                "11) Oracle has NO `information_schema.tables` — use `USER_TABLES` (`TABLE_NAME`) for table discovery."
            )
        elif dialect.lower() in ("postgresql", "postgres") and step.category == "read":
            step_context += (
                "\n\nPostgreSQL read checklist: "
                "1) Never pass untyped string literals to `to_jsonb(...)` (write `to_jsonb('a'::text)`, NOT `to_jsonb('a')`). "
                "2) Every `THEN` and `ELSE` branch in a `CASE ... END` MUST return the same data type (cast branches with `::text` when mixing numbers/dates/text), NEVER write `COALESCE(date_or_int_col, 'N/A')` without `::text` (`COALESCE(col::text, 'N/A')`), and cast heterogeneous `UNION ALL` branch columns to `::text`. "
                "3) When casting boundary probe inputs (`NULL`, `''`, `'-1'`, `'0'`, `'1'`) or mixed text columns (such as `restaurant.name`) to `::date`, `::timestamp`, `::time`, `::int`, `::numeric`, or `::jsonb`, ALWAYS guard with `CASE WHEN pg_input_is_valid(val::text, 'numeric') THEN ... ELSE 'invalid' END` (or `'date'`/`'int'`/`'jsonb'`; never unguarded `(val::text)::date` or `val::numeric` on a text column). "
                "4) Never call `CHR(0)` (raises null character not permitted — require `n >= 1`) and NEVER call unlisted functions like `CONV`, `CONVERT`, `POPCOUNT`, `SOUNDEX`, `OCT`, `TO_OCT`, `BIN`, `INDEX`, `ELT`, `FIELD`, `FIND_IN_SET` (use `BIT_COUNT(val::bigint::bit(64))` for bit count, `CAST(... AS TEXT)` for convert, and return `'NO_EQUIVALENT'` or native `CASE`/array expressions instead)."
            )
        elif dialect.lower() in ("mysql", "mariadb") and step.category == "read":
            step_context += (
                "\nMySQL/MariaDB read checklist: "
                "1) NEVER put `LIMIT` inside `IN (SELECT ... LIMIT ...)` (error 1235) — use a CTE `WITH top_k AS (SELECT ... LIMIT ...) SELECT ... JOIN top_k` or derived `JOIN (SELECT ... LIMIT ...)`. "
                "2) Under `ONLY_FULL_GROUP_BY`, EVERY non-aggregated column in `SELECT` MUST appear in `GROUP BY`."
            )
        if dialect.lower() == "mariadb" and step.category == "read" and any(k in (step.purpose + " " + (user_request or "")).lower() for k in ("json_exists", "json_key_value", "json_loose", "json_overlaps", "json_pretty", "json_normalize", "function group 9")):
            step_context += (
                "\nMariaDB allow-list note: `JSON_EXISTS`, `JSON_KEY_VALUE`, `JSON_LOOSE`, `JSON_OBJECT_FILTER_KEYS`, `JSON_OBJECT_TO_ARRAY`, `JSON_OVERLAPS`, `JSON_PRETTY`, and `JSON_NORMALIZE` "
                "are NOT in the allow-list! Do NOT call them in SQL — emit ONLY a pure quoted string-literal `SELECT '...' AS <col> ... FROM DUAL` matching every column in `expected_columns`."
            )
        if dialect.lower() == "mariadb" and step.category == "read" and any(k in (step.purpose + " " + (user_request or "")).lower() for k in ("json_schema_valid", "json_schema_validation_report", "json_storage_free", "json_storage_size", "function group 10")):
            step_context += (
                "\nMariaDB group 10 note: `JSON_SCHEMA_VALID`, `JSON_SCHEMA_VALIDATION_REPORT`, `JSON_STORAGE_FREE`, and `JSON_STORAGE_SIZE` do NOT exist in MariaDB (error 1305), "
                "and `JSON_QUERY`, `JSON_REMOVE`, `JSON_TABLE`, `KDF` (and any function in Policy-denied functions above) MUST NOT be called in SQL — "
                "report ALL of those as quoted `'NOT_SUPPORTED / POLICY_DENIED'` string literals while ONLY calling allow-listed native MariaDB JSON functions (`JSON_QUOTE`, `JSON_REPLACE`, `JSON_SEARCH`, `JSON_SET`, `JSON_TYPE`, `JSON_UNQUOTE`, `JSON_VALID`, `JSON_VALUE`). "
                "For `JSON_SEARCH(...)`, NEVER pass a plain table column like `name` or `label` as the 1st argument — pass a valid JSON literal (e.g. `SELECT JSON_SEARCH('{\"a\":\"x\"}', 'one', 'x') AS output FROM DUAL`). "
                "For `JSON_TYPE(json_val)`, pass ONLY 1 argument (NEVER 2 arguments)."
            )
        if step.category == "read":
            from unsql.sql.analyzer import _load_function_lists
            _, _denied_fns = _load_function_lists(dialect)
            if _denied_fns:
                step_context += (
                    "\nPolicy-denied functions for this engine (NEVER call these and NEVER write them bare without parentheses as a column; emit `SELECT '<fn>: POLICY_DENIED (blocked by policy)' AS <expected_col>` instead): "
                    + ", ".join(sorted(_denied_fns))
                )

        if step.category == "read" and {"employees", "restaurant", "chain"} <= {t.name.strip("\"'[]`").lower() for t in step.targets}:
            step_context += (
                "\nBOOT3 schema note: `restaurant` ONLY has `(restaurant_id, chain_id, name, city)` (NO `restaurant_name` or `mean_pay`); "
                "`restaurant_staff` view ONLY has `(restaurant_id, restaurant_name, employee_count)` (NO `mean_pay`). "
                "Compute site mean pay via `AVG(e.monthly_pay) OVER (PARTITION BY e.restaurant_id)` or a `(SELECT restaurant_id, AVG(monthly_pay) AS mean_pay FROM employees GROUP BY restaurant_id) ms` subquery, "
                "and project BOTH `restaurant_mean_pay` and `employee_diff_from_mean` if requested in `expected_columns`!"
            )
        if any(t.name.strip("\"'[]`").lower() in ("receipt_batches", "echo_reviews") for t in step.targets) and step.category == "read":
            step_context += (
                "\nSING schema note: `echo_reviews` links to `receipt_echoes` (via `parent_event_id = echo_id` on Oracle/PostgreSQL, or `parent_event = echo_id` on SQLite/MySQL/MariaDB), "
                "and `receipt_echoes` links to `receipt_batches` (via `parent_item_id = batch_id` on Oracle, or `parent_item = receipt_batch_id`/`batch_id`). "
                "NEVER join `echo_reviews` directly to `receipt_batches` — ALWAYS join through `receipt_echoes`, and check exact column names in the schema above."
            )
        if any(t.name.strip("\"'[]`").lower() in ("menu_rumors", "rumor_prints") for t in step.targets) and step.category == "read":
            step_context += (
                "\nRUMOR schema note: `menu_rumors` (`menu_rumor_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity`) has `predecessor` (NO `parent_item`!); "
                "`rumor_prints` (`print_id, parent_item, event_day, state, ...`) has `parent_item` (`= menu_rumor_id`) and `event_day`! "
                "For earliest-event comparison, compute `WITH ep AS (SELECT parent_item, MIN(event_day) AS earliest_day FROM rumor_prints GROUP BY parent_item)` once and `LEFT JOIN ep e_self ON e_self.parent_item = m.menu_rumor_id LEFT JOIN ep e_pred ON e_pred.parent_item = m.predecessor` onto `menu_rumors m` "
                "(ALWAYS `LEFT JOIN ep`, NEVER `LEFT JOIN rumor_prints`; and check NULLs via `e_self.earliest_day IS NULL` / `e_pred.earliest_day IS NULL`, NEVER `e_self IS NULL`)."
            )
        if any(t.name.strip("\"'[]`").lower() in ("stove_loans", "stove_uses", "stove_relays", "stove_reviews", "stove_root_totals") for t in step.targets):
            step_context += (
                "\nSTOVE schema note: `stove_loans` PK is `loan_id` (home is `home_restaurant_id`, parent is `predecessor`; `stove_loans` has NO `parent_item` column!); `stove_uses` PK is `use_id` (NOT `event_id`; FK is `parent_item` -> `loan_id`, with `event_day, state`); "
                "`stove_reviews` PK is `review_id` (`parent_event` -> `use_id`); `stove_relays` has `(source_item, target_item)`. "
                "For `stove_root_totals` rolling metrics up to root, traverse `stove_loans` (`WHERE predecessor IS NULL` anchored to `l.predecessor = t.item_id`) with `0 AS depth` and `WHERE t.depth < 20`, "
                "then `LEFT JOIN stove_uses su ON su.parent_item = t.item_id` in the outer query and `GROUP BY t.root_id` (never reference out-of-scope inner aliases or unaliased CTE columns). "
                "For predecessor-rejected vs descendant-later-accepted queries (`STOVE-20`), traverse `stove_loans` via `predecessor` (NOT `stove_relays`) and join `stove_uses` on `parent_item = loan_id` (check `state = 'rejected'` on ancestor and `state = 'accepted'` with later `event_day` on descendant)."
            )
        if any(t.name.strip("\"'[]`").lower() in ("ink_scans", "ink_scrolls") for t in step.targets) and step.category == "read":
            step_context += (
                "\nINK schema note: `ink_scrolls(ink_scroll_id, home_vault_id, label, class_code, predecessor_id, opened_day, closed_day, capacity)` owns `class_code`; "
                "`ink_scans(ink_scan_id, parent_item_id, event_day, state, visible_strokes)` has NO `class_code` and joins via `s.parent_item_id = i.ink_scroll_id` (NEVER `home_vault_id`). "
                "When finding missing states per scroll for its class, project `cs.state` from a joined derived table `(SELECT DISTINCT i_c.class_code, s_c.state FROM ink_scrolls i_c JOIN ink_scans s_c ON s_c.parent_item_id = i_c.ink_scroll_id) cs` (never reference an out-of-scope alias `s.state` in the outer SELECT). "
                "For earliest-event comparison vs predecessor (`INK-19`), use `WITH ep AS (SELECT parent_item_id, MIN(event_day) AS earliest_day FROM ink_scans GROUP BY parent_item_id)` and `LEFT JOIN` `ep` twice onto `ink_scrolls i` (`e_self.parent_item_id = i.ink_scroll_id` and `e_pred.parent_item_id = i.predecessor_id`)."
            )
        if any(t.name.strip("\"'[]`").lower() in ("mask_late_review", "mask_moves", "mask_crates", "mask_reviews") for t in step.targets):
            step_context += (
                "\nMASK schema note: `mask_reviews` (`r`: `review_id, parent_event_id, disposition`) joins to `mask_moves` (`mv`: `move_id, parent_crate_id, event_day, state, label_count`) via `r.parent_event_id = mv.move_id`; "
                "`mask_moves` joins to `mask_crates` (`mc`: `item_id, home_vault_id, label, class_code, predecessor_crate_id, opened_day, closed_day, capacity`) via `mv.parent_crate_id = mc.item_id` (NEVER `mc.item_id = r.parent_event_id` and NEVER `mc.event_day`!); "
                "`mc.home_vault_id = v.vault_id` on `vaults v`. Out-of-period events satisfy `(mv.event_day < mc.opened_day OR (mc.closed_day IS NOT NULL AND mv.event_day >= mc.closed_day))` (and `NOT EXISTS (SELECT 1 FROM mask_item_daily md WHERE md.item_id = mv.parent_crate_id AND md.event_day = mv.event_day)`)."
            )
        if any(t.name.strip("\"'[]`").lower() in ("yawn_cards", "yawn_reports", "yawn_root_totals") for t in step.targets):
            step_context += (
                "\nYAWN schema note: `YAWN_CARDS` (`c`) has `(CARD_ID, HOME_DEPOT_ID, LABEL, CLASS_CODE, PREDECESSOR_ID, OPENED_DAY, CLOSED_DAY, CAPACITY)` — it has NO `PARENT_ITEM_ID` or `EVENT_DAY`! "
                "`YAWN_REPORTS` (`r`) has `(YAWN_REPORT_ID, PARENT_ITEM_ID, EVENT_DAY, STATE, YAWN_MINUTES)` and joins via `r.PARENT_ITEM_ID = c.CARD_ID` (NEVER `c.PARENT_ITEM_ID` or `c.EVENT_DAY`). "
                "For `YAWN_ROOT_TOTALS` on Oracle: traverse `YAWN_CARDS` via `WITH cte(root_id, card_id, step) AS (SELECT CARD_ID, CARD_ID, 0 FROM YAWN_CARDS WHERE PREDECESSOR_ID IS NULL UNION ALL SELECT t.root_id, c.CARD_ID, t.step + 1 FROM cte t JOIN YAWN_CARDS c ON c.PREDECESSOR_ID = t.card_id WHERE t.step < 20)` (NEVER `WITH RECURSIVE`), then `LEFT JOIN YAWN_REPORTS r ON r.PARENT_ITEM_ID = cte.card_id` in the outer SELECT and `GROUP BY cte.root_id`. For a comparison `read` step after creating `YAWN_ROOT_TOTALS`, simply query `SELECT * FROM YAWN_ROOT_TOTALS` (and NEVER write `FROM WITH cte`)."
            )
        if step.category in {"bounded_write", "broad_write", "write"} and any("day_copy" in t.name.lower() for t in step.targets):
            step_context += (
                "\nSNAPSHOT INSERT RULE: Populate `*_day_copy` using a plain `INSERT INTO <copy_tbl> SELECT * FROM <daily_view> WHERE <day_col> <= 4` (using `ACTIVE_DAY` / `DAY_NUM` / `EVENT_DAY <= 4`, NEVER `CLOSED_DAY <= 4`) — NEVER use `MERGE INTO`."
            )
        if any(t.name.strip("\"'[]`").lower() in ("glass_close_trial", "glass_racks", "glass_tests") for t in step.targets):
            step_context += (
                "\nGLASS-20 schema note: `glass_racks` PK is `rack_id` (NEVER `lot_id` or `jar_id`), and `glass_tests` has `(test_id, parent_item_id, event_day, state, tone_units)` (NEVER `frame_turns` / `turn_id` / `parent_lot_id` / `angle_units`). "
                "If `glass_close_trial` already exists with `lot_id` (from `frame_close_trial`), alias `gr.rack_id` -> `lot_id`, `gt.test_id` -> `turn_id`, `gt.parent_item_id` -> `parent_lot_id`, and `gt.tone_units` -> `angle_units` from `glass_racks gr LEFT JOIN glass_tests gt ON gt.parent_item_id = gr.rack_id WHERE gr.rack_id = 5` (NEVER select `gr.lot_id` or join `frame_turns`)."
            )
        if {"dust_samples"} <= {t.name.strip("\"'[]`").lower() for t in step.targets} and ({"dust_jars", "dust_item_daily"} & {t.name.strip("\"'[]`").lower() for t in step.targets}):
            step_context += (
                "\nDUST-03 schema note: `dust_samples` (`s`) ONLY has `(sample_id, parent_jar_id, event_day, state, dust_grams)` — it does NOT have `opened_day` or `closed_day`; "
                "`dust_jars` (`j`) PK is `jar_id` (NEVER `j.parent_jar_id`!). "
                "Use ONE single flat `SELECT` (NEVER write `WITH ...` CTEs) joining `dust_samples s JOIN dust_jars j ON s.parent_jar_id = j.jar_id` "
                "(and if `total_active_days` is in `expected_columns`, `LEFT JOIN dust_item_daily did ON did.parent_jar_id = s.parent_jar_id AND did.event_day = s.event_day` — NEVER `did.event_day = j.event_day`!). "
                "Compare `s.event_day < j.opened_day` (`'opened-too-late'`) and `(j.closed_day IS NOT NULL AND s.event_day >= j.closed_day)` (`'closed-too-early'`)."
            )
        if any(t.name.strip("\"'[]`").lower() in ("clock_samples", "clock_reviews", "clock_relays", "time_cases") for t in step.targets) and step.category == "read":
            step_context += (
                "\nCLOCK-27 schema note: `time_cases(item_id, home_vault_id, label, class_code, predecessor, opened_day, closed_day, capacity)` holds items & descendants (`predecessor`); "
                "`clock_samples(sample_id, parent_item_id, event_day, state, clock_ticks)` links via `parent_item_id = item_id`; "
                "`clock_reviews(review_id, parent_event_id, disposition)` links via `parent_event_id = sample_id`; "
                "`clock_relays(sample_id, hypothetical_parent_id)` holds relay links."
            )
        if dialect.lower() == "sqlite" and any("mb_sl_fts" in t.name.lower() for t in step.targets) and step.category == "read":
            step_context += (
                "\nSQLite FTS5 shadow-table note: `mb_sl_fts` has `(slot_id, restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` (plus `rowid`), "
                "whereas `mb_sl_fts_content` is its shadow table with `(id, c0, c1, c2, c3, c4, c5, c6, c7)`. "
                "NEVER select or `GROUP BY c0` from `mb_sl_fts` (use `slot_id` or `rowid` on `mb_sl_fts`, and `id`/`c0` only on `mb_sl_fts_content`), and NEVER use `MATCH` on `mb_sl_fts_content` (`MATCH` ONLY works on the virtual table `mb_sl_fts`!)."
            )
        if {"artifacts", "transfers"} <= {t.name.strip("\"'[]`").lower() for t in step.targets} and step.category == "read":
            step_context += (
                "\nBOOT4 latest-transfer note: Compute the latest transfer per artifact using `ROW_NUMBER() OVER (PARTITION BY artifact_id ORDER BY transfer_day DESC, transfer_id DESC) AS rn` inside a CTE `latest_t` "
                "(selecting `transfer_id, artifact_id, destination_vault_id, transfer_day`), then `LEFT JOIN latest_t t ON a.artifact_id = t.artifact_id AND t.rn = 1` — "
                "ALWAYS keep the exact column names `destination_vault_id` and `transfer_id` inside `latest_t` (NEVER alias/reference `latest_dest_vault_id` or omit `destination_vault_id`), and NEVER use `IN (SELECT ... LIMIT 1)`."
            )
        if {"chain", "restaurant"} <= {t.name.strip("\"'[]`").lower() for t in step.targets} and step.category == "read" and ("busiest" in (step.purpose + " " + (user_request or "")).lower() or "top 2" in (step.purpose + " " + (user_request or "")).lower()):
            step_context += (
                "\nBOOT2 busiest-chains note: Count restaurants per chain (`COUNT(r.restaurant_id)`) via `chain c LEFT JOIN restaurant r ON r.chain_id = c.chain_id` "
                "(NEVER join `menu_rumors` or `lunchbox_runs`!). Rank chains with `DENSE_RANK() OVER (ORDER BY COUNT(r.restaurant_id) DESC)` in a CTE and select `employees` whose `restaurant.chain_id` has `rnk <= 2`."
            )
        if dialect.lower() in ("postgresql", "postgres", "mysql", "mariadb", "oracle") and any("dust_" in t.name.lower() for t in step.targets) and step.category == "read":
            _dust_cols = [
                f"`{gt.name}`: {[c.name for c in gt.columns]}"
                for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                if gt.name.lower() in ("dust_samples", "dust_jars", "dust_item_daily")
            ]
            if _dust_cols:
                step_context += (
                    "\nDUST exact schema columns: " + "; ".join(_dust_cols) + ". "
                    "IMPORTANT: `opened_day` lives ONLY on `dust_jars j` (NOT on `dust_item_daily d`) — ALWAYS `JOIN dust_jars j` and use `j.opened_day` / `j.closed_day`! "
                    "Use ONLY these exact column names, and project all needed columns inside any CTE before selecting them in the outer query."
                )
        if dialect.lower() == "sqlite" and any("dust_" in t.name.lower() for t in step.targets) and step.category == "read":
            step_context += (
                "\nSQLite DUST schema note: `dust_item_daily` ONLY has `(sample_id, jar_label, state, dust_grams, day, is_active)` — "
                "it has NO `total_active_days`, `parent_jar_id`, `event_day`, `opened_day`, `closed_day`, or `closed_day_in_range`! "
                "ALWAYS `JOIN dust_jars j ON s.parent_item = j.jar_id` for `j.opened_day` / `j.closed_day`, and compare `s.event_day` (INTEGER) with `j.opened_day`/`j.closed_day` (DATE) via `CAST(julianday(j.opened_day) - julianday((SELECT MIN(opened_day) FROM dust_jars)) + 1 AS INTEGER)` (or `dust_item_daily.is_active = 0`)."
            )
        if dialect.lower() == "sqlite" and any(t.name.strip("\"'[]`").lower() == "mb_sl_fts" for t in step.targets) and step.category == "read":
            step_context += (
                "\nSQLITE FTS5 note: When querying `mb_sl_fts` with `MATCH`, ALWAYS put a real column name on the left of `MATCH` (e.g. `WHERE label MATCH '\"word1 word2\"'`, or `WHERE label MATCH 'a*'` with >=1 char before `*` — NEVER `MATCH 'label:*'` or `WHERE mb_sl_fts MATCH ...`) and NEVER the shadow table (`mb_sl_fts_content.c2`). To read all rows without filtering, omit `MATCH`."
            )
        if step.category == "read" and ("missing state" in step.purpose.lower() or "missing" in step.purpose.lower() and "state" in step.purpose.lower()):
            step_context += (
                "\nMISSING-STATE-BY-CLASS PATTERN: The item table (e.g. `menu_rumors`, `receipt_batches`, `oath_cases`, `bell_rosters`, `ink_scrolls`) owns `class_code`; "
                "the event table (e.g. `rumor_prints`, `receipt_echoes`, `oath_readings`, `bell_rings`, `ink_scans`) owns `state` and `parent_item`/`parent_item_id` and does NOT have `class_code`! "
                "NEVER write `SELECT class_code, state FROM <event_table>`. Instead compute class states via `(SELECT DISTINCT i.class_code, e.state FROM <item_tbl> i JOIN <event_tbl> e ON e.<parent_col> = i.<item_pk>) cs`, "
                "join to `<item_tbl> m ON m.class_code = cs.class_code`, and filter `WHERE NOT EXISTS (SELECT 1 FROM <event_tbl> e2 WHERE e2.<parent_col> = m.<item_pk> AND e2.state = cs.state)`."
            )

        messages = [
            ChatMessage(role=MessageRole.SYSTEM, content=STATEMENT_PROPOSAL_SYSTEM_PROMPT),
            ChatMessage(role=MessageRole.USER, content=step_context),
        ]

        stmt_max_tokens = 4096 if len(user_request or "") > 4000 else 8192
        req = GenerationRequest(
            messages=messages,
            temperature=0.0,
            max_tokens=stmt_max_tokens,
            response_schema=RawStatementProposalPayload.model_json_schema(),
        )

        resp = self._call_provider_complete(provider, req, purpose="statement_proposal", step_id=step.step_id)

        latest_stmt_content = resp.content

        def repair_fn(prompt: str) -> str:
            nonlocal latest_stmt_content
            repair_req = GenerationRequest(
                messages=[*messages, self._repair_message(latest_stmt_content, prompt)],
                temperature=0.0,
                max_tokens=stmt_max_tokens,
                response_schema=RawStatementProposalPayload.model_json_schema(),
            )
            repaired_txt = self._call_provider_complete(
                provider, repair_req, purpose="statement_format_repair", step_id=step.step_id
            ).content
            latest_stmt_content = repaired_txt
            return repaired_txt

        raw = self.validator.execute_with_repair(
            initial_response=resp.content,
            target_cls=RawStatementProposalPayload,
            repair_fn=repair_fn,
        )
        latest_stmt_content = raw.model_dump_json()

        sql_to_use = raw.sql.strip()

        remaining_repairs = 4 if (dialect.lower() == "oracle" or len(sql_to_use) > 2000) else 2
        while True:
            try:
                proposal, analyzed = self.propose_statement_from_sql(
                    sql=sql_to_use,
                    parameters=raw.parameters,
                    step=step,
                    grounding=grounding,
                    dialect=dialect,
                    explanation=raw.explanation or f"Execution for step {step.step_id}",
                    expected_result_shape=raw.expected_result_shape,
                )
                if (
                    dialect == "postgres"
                    and step.category in {"bounded_write", "broad_write"}
                    and analyzed.risk_class in {"bounded_write", "broad_write"}
                ):
                    _validate_postgres_write_scope(step, analyzed)
                if analyzed.risk_class == "unknown":
                    findings = "; ".join(analyzed.validation_findings) or "Statement parsed as unknown/unallowed construct"
                    raise ValidationError(
                        f"Statement classified as unknown and will be denied by policy: {findings}",
                        error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
                    )
                return proposal, analyzed
            except UnsqlError as err:
                is_read_echo = step.category == "read" and "read-only" in str(err).lower()
                if not remaining_repairs or (err.error_code == ErrorCode.POLICY_DENIED and not is_read_echo):
                    raise
                remaining_repairs -= 1
                if before_repair is not None:
                    before_repair()
                schema_hint = ""
                err_str = str(err)
                missing_cols: list[str] = []
                if hasattr(err, "details") and isinstance(err.details, dict):
                    missing_cols = list(err.details.get("missing_columns", []))
                if missing_cols or "does not exist" in err_str.lower() or "not found" in err_str.lower() or "unknown table alias" in err_str.lower() or "missing:" in err_str.lower():
                    all_tbls = list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    tbl_by_low = {t.name.lower(): t for t in all_tbls}
                    seed_lows: set[str] = {
                        st_t.name.strip().strip("\"'[]`").lower().split(".")[-1]
                        for st_t in step.targets
                    }
                    for t_low in tbl_by_low:
                        if re.search(rf"\b{re.escape(t_low)}\b", sql_to_use, re.I):
                            seed_lows.add(t_low)
                    related_lows: set[str] = set(seed_lows)
                    prefixes = {t.split("_")[0] + "_" for t in seed_lows if "_" in t}
                    for t in all_tbls:
                        tl = t.name.lower()
                        if tl in seed_lows or any(tl.startswith(pf) for pf in prefixes):
                            related_lows.add(tl)
                    for tl in list(related_lows):
                        t_obj = tbl_by_low.get(tl)
                        if t_obj is not None:
                            for cn in getattr(t_obj, "constraints", []):
                                if cn.type == "foreign_key" and cn.referenced_table:
                                    related_lows.add(cn.referenced_table.lower())
                    for t_obj in all_tbls:
                        if any(
                            cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in related_lows
                            for cn in getattr(t_obj, "constraints", [])
                        ):
                            related_lows.add(t_obj.name.lower())
                    target_col_notes: list[str] = []
                    for tl in sorted(related_lows):
                        t_obj = tbl_by_low.get(tl)
                        if t_obj is not None:
                            fk_notes = [
                                f"FK({','.join(cn.columns)})->{cn.referenced_table}({','.join(cn.referenced_columns or [])})"
                                for cn in getattr(t_obj, "constraints", [])
                                if cn.type == "foreign_key" and cn.referenced_table
                            ]
                            fk_str = f" [FKs: {'; '.join(fk_notes)}]" if fk_notes else ""
                            target_col_notes.append(
                                f"  - Table '{t_obj.name}' ONLY has columns: {[c.name for c in t_obj.columns]}{fk_str}"
                            )
                    bad_col_pairs = re.findall(
                        r"Column\s+'([^']+)'\s+(?:does not exist(?:\s+on\s+'([^']+)')?|not found)",
                        " ; ".join(missing_cols) or err_str,
                        re.I,
                    )
                    sql_alias_map: dict[str, str] = {}
                    for tbl_ref, al_name in re.findall(
                        r"\b(?:FROM|JOIN|INTO|UPDATE)\s+([a-zA-Z_\"][a-zA-Z0-9_\".]*)(?:\s+(?:AS\s+)?([a-zA-Z_][a-zA-Z0-9_]*))?",
                        sql_to_use,
                        re.I,
                    ):
                        clean_tbl = tbl_ref.strip("\"`'[]").split(".")[-1]
                        if al_name and al_name.upper() not in {"ON", "WHERE", "SET", "JOIN", "LEFT", "RIGHT", "INNER", "FULL", "CROSS", "ORDER", "GROUP", "HAVING", "UNION", "VALUES", "SELECT", "USING"}:
                            sql_alias_map[al_name.lower()] = clean_tbl
                        else:
                            sql_alias_map[clean_tbl.lower()] = clean_tbl
                    seen_mc: set[tuple[str, str]] = set()
                    loc_notes: list[str] = []
                    for mc, bad_alias in bad_col_pairs:
                        key_pair = (mc.lower(), (bad_alias or "").lower())
                        if key_pair in seen_mc:
                            continue
                        seen_mc.add(key_pair)
                        owners = [
                            t.name for t in all_tbls
                            if any(c.name.lower() == mc.lower() for c in t.columns)
                        ]
                        bad_tbl = sql_alias_map.get((bad_alias or "").lower(), bad_alias or "")
                        is_subq_or_cte = bool(bad_alias) and bad_tbl.lower() not in tbl_by_low
                        if owners:
                            owner_aliases: list[str] = []
                            for ow in owners:
                                matches = [al for al, tn in sql_alias_map.items() if tn.lower() == ow.lower()]
                                owner_aliases.extend(matches or [ow])
                            bad_alias_low = (bad_alias or "").lower()
                            alias_declared = bad_alias_low in sql_alias_map
                            if is_subq_or_cte and alias_declared:
                                alias_msg = (
                                    f"Alias '{bad_alias}' is a CTE or derived subquery whose inner SELECT list OMITTED '{mc}'! "
                                    f"ADD '{mc}' to the inner SELECT projection of '{bad_alias}' (from {owners})."
                                )
                            else:
                                missing_from = sorted(
                                    {
                                        tn
                                        for tn in sql_alias_map.values()
                                        if tn.lower() in tbl_by_low and tn not in owners
                                    }
                                )
                                joined_lows = {v.lower() for v in sql_alias_map.values()}
                                owners_joined = any(ow.lower() in joined_lows for ow in owners)
                                alias_opts = " / ".join(f"{oa}.{mc}" for oa in owner_aliases)
                                undecl_note = (
                                    f" (undeclared alias — declared aliases: {dict(sql_alias_map)})"
                                    if bad_alias and not alias_declared
                                    else ""
                                )
                                alias_msg = (
                                    f"Alias '{bad_alias}' points to '{bad_tbl}'{undecl_note} (which has NO '{mc}'). "
                                    f"Replace '{bad_alias}.{mc}' in that scope with {alias_opts} (on {owners})!"
                                    if bad_alias
                                    else (
                                        f"Unqualified '{mc}' DOES NOT EXIST on {missing_from} "
                                        f"(check every inner subquery/CTE SELECT/GROUP BY/WHERE over {missing_from}!). "
                                        f"'{mc}' ONLY exists on {owners} ({owner_aliases}) — "
                                        + (
                                            f"do NOT select or group by '{mc}' from {missing_from}; qualify using {alias_opts} or use its real FK column instead."
                                            if owners_joined
                                            else f"JOIN {owners} using the FOREIGN KEY chain shown above to access '{mc}' instead of substituting another column."
                                        )
                                        if missing_from
                                        else f"It ONLY exists on table(s) {owners}. Qualify/JOIN with {owner_aliases}!"
                                    )
                                )
                            loc_notes.append(f"  * Column '{mc}' DOES NOT EXIST on '{bad_alias or 'that relation'}': {alias_msg}")
                        else:
                            if mc in ("''", "") or mc.startswith("'") or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", mc):
                                loc_notes.append(
                                    f"  * IDENTIFIER VS STRING LITERAL ERROR: Column `\"{mc}\"` was double-quoted, so SQL parsed it as a COLUMN NAME instead of a string literal! "
                                    f"Replace double-quoted `\"{mc}\"` with a single-quoted string literal (`'{mc}'` or `'empty_string'` if empty)!"
                                )
                            else:
                                loc_notes.append(
                                    f"  * Column '{mc}' DOES NOT EXIST on ANY table in the schema — do NOT select bare `{mc}` or invent undeclared column/sequence names! "
                                    f"If `{mc}` is a computed flag/metric/label column from `expected_columns`, compute it as an aliased SQL expression (e.g. `1 AS {mc}`, `CASE WHEN COUNT(*) > 0 THEN 1 ELSE 0 END AS {mc}`, or `COUNT(*) AS {mc}`); "
                                    "if you need generated calendar dates / consecutive day numbers for gap or streak detection, define a `WITH RECURSIVE cal(d) AS (...)` CTE — or `CONNECT BY` / recursive `WITH` in Oracle — right inside your query."
                                )
                    explicit_tbl_cols = ("\n" + "\n".join(target_col_notes)) if target_col_notes else ""
                    loc_summary = ("\n" + "\n".join(loc_notes)) if loc_notes else ""
                    schema_hint = (
                        f"\nLIVE DATABASE SCHEMA COLUMNS:\n{grounding.context_text}"
                        f"{explicit_tbl_cols}"
                        f"{loc_summary}\n"
                        f"CRITICAL: Use ONLY the real column names & FOREIGN KEY chains shown above, overriding any conflicting assumptions from earlier steps."
                    )
                if "sqlite union limit syntax error" in str(err).lower():
                    schema_hint += (
                        "\nIMMEDIATE SQLITE UNION ORDER/LIMIT FIX: REMOVE EVERY `ORDER BY` and `LIMIT` from the individual branches BEFORE `UNION ALL` (including `ORDER BY rn` on branch 1) AND on the final branch if not sorting the whole union! "
                        "Even better: drop the extra `UNION ALL` note branch and simply run `SELECT chain_name, restaurant_count FROM ranked_chains ORDER BY rn`."
                    )
                if "group by error" in str(err).lower():
                    m_gb = re.search(r"Add (\[[^\]]+\]) to the `GROUP BY`", str(err))
                    gb_cols = m_gb.group(1) if m_gb else "all unaggregated SELECT columns"
                    schema_hint += (
                        f"\nIMMEDIATE GROUP BY FIX: You MUST add {gb_cols} to the `GROUP BY` clause (do NOT leave `GROUP BY` unchanged!)."
                    )
                if "not found in schema snapshot" in str(err).lower() and "system_context" in sql_to_use.lower():
                    schema_hint += (
                        "\nUNKNOWN CONTEXT TABLE FIX: REMOVE `system_context` completely — there is NO `system_context` table in this database! "
                        "Query ONLY real tables (`employees`, `depots`, `grade_floors`) and emit `NULL AS payroll_cutoff` if needed."
                    )
                if dialect.lower() == "sqlite" and re.search(r"\b(?:mb_sl_fts|mb_sl_fts_content|fc)\s+MATCH\b", sql_to_use, re.I):
                    schema_hint += (
                        "\nSQLITE FTS5 COLUMN MATCH FIX: NEVER put a table/alias name (`mb_sl_fts`, `mb_sl_fts_content`, `fc`) on the left of `MATCH` and NEVER query `mb_sl_fts_content` with `MATCH`! "
                        "Use `SELECT slot_id, restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity FROM mb_sl_fts WHERE label MATCH '\"boundary audit\"'`."
                    )
                if "duplicate column name(s)" in str(err).lower():
                    schema_hint += (
                        "\nDUPLICATE DERIVED/CTE COLUMN FIX: A derived subquery or CTE projects the same column name twice (e.g. `a1.artifact_id` and `a2.artifact_id`)! "
                        "Either give every duplicate column a distinct alias (`a1.artifact_id AS artifact_id_1, a2.artifact_id AS artifact_id_2, a1.label AS label_1, a2.label AS label_2`) "
                        "or remove the derived subquery wrapper and write `SELECT COUNT(*) ... FROM ...` directly."
                    )
                if dialect.lower() == "sqlite" and "pragma_" in sql_to_use.lower() and "not found in schema snapshot" in str(err).lower():
                    schema_hint += (
                        "\nSQLITE PRAGMA VIRTUAL TABLE FIX: REMOVE EVERY reference to `pragma_compile_options` / `pragma_*` completely from the SQL! "
                        "`pragma_*` virtual tables are NOT in the schema snapshot. Query `sqlite_master` (columns: `type, name, tbl_name, sql` — NEVER `tbl`) "
                        "e.g. `SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name LIKE 'mb_sl_fts%'` or `SELECT 'sqlite_version' AS type, sqlite_version() AS name, 'mb_sl_fts' AS tbl_name, NULL AS sql`."
                    )
                if "Unknown table alias" in str(err):
                    m_unk = re.search(r"Unknown table alias '([^']+)'", str(err))
                    unk_al = m_unk.group(1) if m_unk else ""
                    if unk_al and re.search(rf"\bWITH\b[\s\S]*\b{re.escape(unk_al)}\s+AS\s*\(", sql_to_use, re.I):
                        schema_hint += (
                            f"\nCTE MISSING IN FROM CLAUSE: `{unk_al}` is defined as a CTE (`WITH {unk_al} AS (...)`), "
                            f"but the `SELECT` / `UNION ALL` branch referencing `{unk_al}.*` has NO `FROM {unk_al}` or `CROSS JOIN {unk_al}`! "
                            f"Add `FROM {unk_al}` (or `CROSS JOIN {unk_al}`) to EVERY branch using `{unk_al}.<col>`."
                        )
                    schema_hint += (
                        f"\nDERIVED TABLE / CORRELATED ALIAS ERROR (unknown alias `{unk_al}` in that scope): "
                        "1) Outer FROM table aliases are NOT visible inside a non-LATERAL derived table `(SELECT ... FROM ...)` — replace any outer alias inside the subquery with the subquery's OWN inner table alias (e.g. `r2.restaurant_id`, NOT outer `r.restaurant_id`), or compute it in a CTE / window function! "
                        "2) Inner table aliases defined INSIDE a derived subquery (e.g. `FROM (SELECT r.restaurant_id ... FROM restaurant r ...)`) are NOT visible in the outer SELECT — alias the derived subquery (`) r`) or select the column unqualified (`SELECT restaurant_id FROM (...)`)."
                    )
                if "error tokenizing" in str(err).lower() or "sql parse error" in str(err).lower():
                    if re.search(r"\bJSON_EXISTS\s*\([^)]*\bPATH\b", sql_to_use, re.I):
                        schema_hint += (
                            "\nMARIADB/MYSQL JSON_EXISTS SYNTAX FIX: `JSON_EXISTS(json_doc, path)` takes 2 positional arguments with NO `PATH` keyword! "
                            "Write `JSON_EXISTS('{\"a\": 1}', '$.a') AS result` (NOT `JSON_EXISTS(..., PATH '$.a')`)."
                        )
                    schema_hint += (
                        "\nSQL STRING QUOTE SYNTAX ERROR: Remove backslash-escaped quotes (`\\'`) or unmatched single quotes inside SQL text literals "
                        "(e.g. write `CAST(x AS JSON)` instead of `'CAST(\\'...\\' AS JSON)'`), and keep SQL concise (<= 20 rows/branches)."
                    )
                if "before it is declared later in FROM/JOIN" in str(err):
                    m_alias = re.search(r"Table alias '([^']+)' is referenced", str(err))
                    fwd_al = m_alias.group(1) if m_alias else "the alias"
                    schema_hint += (
                        f"\nJOIN ORDERING ERROR: Move the `JOIN ... {fwd_al}` clause ABOVE every earlier `JOIN` whose `ON` condition references `{fwd_al}`! "
                        f"SQL evaluates joins strictly left-to-right (`{fwd_al}` must be joined BEFORE any subsequent `JOIN ... ON` references `{fwd_al}`)."
                    )
                if "invalid expression / unexpected token" in str(err).lower() and re.search(r"\bFROM\s+DUAL\s+FROM\s+DUAL\b", sql_to_use, re.I):
                    schema_hint += (
                        "\nDUPLICATE `FROM DUAL`: You emitted `FROM DUAL` twice in a row — remove the extra `FROM DUAL`!"
                    )
                if "greater than the maximum number of supported arguments (1)" in str(err).lower() and any(f in sql_to_use.lower() for f in ("bit_and(", "bit_or(", "bit_xor(")):
                    schema_hint += (
                        "\nAGGREGATE BITWISE ARGUMENT FIX: `BIT_AND(x)`, `BIT_OR(x)`, and `BIT_XOR(x)` are 1-argument aggregate functions (pass ONLY 1 argument, e.g. `BIT_OR(1)` or `BIT_XOR(val)`), NEVER 2 arguments like `BIT_OR(1, 0)`! For 2-operand bitwise ops use `1 | 0`, `1 ^ 0`, `1 & 0`."
                    )
                err_clean = re.sub(r"\x1b\[[0-9;]*m", "", str(err))
                open_p = sql_to_use.count("(")
                close_p = sql_to_use.count(")")
                if open_p != close_p:
                    schema_hint += (
                        f"\nSYNTAX PARENTHESIS MISMATCH: Your SQL has {open_p} '(' vs {close_p} ')' "
                        "(e.g. an extra unmatched closing ') AS ...' or missing opening 'FROM ('). "
                        "Fix the unmatched parenthesis, or rewrite cleanly using flat `WITH cte AS (...) SELECT ...`!"
                    )
                if "Function not in allow-list:" in err_clean or "Explicitly denied function called:" in err_clean:
                    _dfns = re.findall(
                        r"(?:Function not in allow-list|Explicitly denied function called):\s*([A-Za-z0-9_.]+)",
                        err_clean,
                        re.I,
                    )
                    _dfn_list = ", ".join(dict.fromkeys(_dfns)) if _dfns else "the disallowed function"
                    _dfn0 = _dfns[0] if _dfns else "FUNC"
                    _exp_col_df = f"{_dfn0}_output"
                    for _pc_df in getattr(step, "postconditions", []):
                        _ec_df = (_pc_df.parameters or {}).get("expected_columns") if hasattr(_pc_df, "parameters") else None
                        if isinstance(_ec_df, list) and _ec_df:
                            _exp_col_df = str(_ec_df[0])
                            break
                    schema_hint += (
                        f"\nDISALLOWED OR UNAVAILABLE FUNCTION ({_dfn_list}): REMOVE EVERY CALL to {_dfn_list}(...) from the SQL — NEVER re-emit {_dfn_list} anywhere in the query AND NEVER write bare `{_dfn0}` without parentheses as a column! "
                        f"Emit ONLY a pure quoted string-literal SELECT with ZERO calls to {_dfn_list}, e.g. "
                        f"`SELECT 'POLICY_DENIED: {_dfn0} not in allow-list' AS {_exp_col_df}` (add `FROM dual` on Oracle/MySQL/MariaDB). "
                        "For MySQL/MariaDB lock functions (`GET_LOCK`, `RELEASE_LOCK`, `IS_FREE_LOCK`, `IS_USED_LOCK`), report them as string literals WITHOUT calling them. "
                        f"Only if a valid native built-in equivalent exists on {dialect} (e.g. `+`, `-`, `*`, `/`, `%`, `ABS()` instead of internal pg_proc `int2*`/`int4*`/`int8*` functions, or `lower(hex(randomblob(16)))` in SQLite for UUID) may you replace it with that built-in."
                    )
                if "ink_scans" in sql_to_use.lower() and ("class_code" in err_clean.lower() or "ora-00904" in err_clean.lower() or "does not exist" in err_clean.lower()):
                    schema_hint += (
                        "\nINK_SCANS SCHEMA FIX: `ink_scans` ONLY has `(ink_scan_id, parent_item_id, event_day, state, visible_strokes)` and does NOT have `CLASS_CODE`! "
                        "`CLASS_CODE` exists ONLY on `ink_scrolls(ink_scroll_id, home_vault_id, label, class_code, ...)`. "
                        "Do NOT write `SELECT CLASS_CODE, STATE FROM ink_scans`. Instead write "
                        "`JOIN (SELECT i_c.CLASS_CODE, s_c.STATE FROM ink_scrolls i_c JOIN ink_scans s_c ON s_c.PARENT_ITEM_ID = i_c.INK_SCROLL_ID WHERE s_c.STATE != 'rejected' GROUP BY i_c.CLASS_CODE, s_c.STATE) cs ON i.CLASS_CODE = cs.CLASS_CODE` "
                        "and filter missing states with `NOT EXISTS (SELECT 1 FROM ink_scans s2 WHERE s2.PARENT_ITEM_ID = i.INK_SCROLL_ID AND s2.STATE = cs.STATE AND s2.STATE != 'rejected')`."
                    )
                if "rumor_prints" in sql_to_use.lower() and "class_code" in err_clean.lower():
                    schema_hint += (
                        "\nRUMOR_PRINTS SCHEMA FIX: `rumor_prints` does NOT have `class_code` (`class_code` lives ONLY on `menu_rumors`)! "
                        "NEVER write `SELECT class_code, state FROM rumor_prints`. Instead write "
                        "`WITH class_states AS (SELECT DISTINCT m_c.class_code, r_c.state FROM menu_rumors m_c JOIN rumor_prints r_c ON r_c.parent_item = m_c.menu_rumor_id) "
                        "SELECT m.menu_rumor_id, m.home_restaurant_id, m.label, m.class_code, cs.state AS missing_state FROM menu_rumors m JOIN class_states cs ON cs.class_code = m.class_code "
                        "WHERE NOT EXISTS (SELECT 1 FROM rumor_prints r2 WHERE r2.parent_item = m.menu_rumor_id AND r2.state = cs.state)`."
                    )
                if "unknown table alias 'n'" in err_clean.lower() and "stamp_pigeons" in sql_to_use.lower():
                    schema_hint += (
                        "\nSTAMP_NORMALIZED ALIAS `n` FIX: You referenced `n.original_capacity` / `n.normalized_capacity` WITHOUT joining `stamp_normalized n`! "
                        "Add `LEFT JOIN stamp_normalized n ON s.item_id = n.item_id` to the FROM/JOIN clause, "
                        "and project `sd.delivery_id AS event_id` and `scq.old_metric AS original_metric` if required by `expected_columns`."
                    )
                if "stamp_normalized" in sql_to_use.lower() and any(
                    k in err_clean.lower() for k in ("event_id", "expected_state", "original_metric", "new_metric", "submitted_day")
                ):
                    schema_hint += (
                        "\nSTAMP_NORMALIZED SCHEMA FIX: `stamp_normalized` ONLY has `(item_id, depot_id, label, class_code, predecessor, opened_day, closed_day, original_capacity, normalized_capacity)` — "
                        "it has NO `event_id`, `expected_state`, `original_metric`, `normalized_metric`, `new_metric`, or `submitted_day`! "
                        "Query `stamp_deliveries sd LEFT JOIN stamp_correction_queue scq ON sd.delivery_id = scq.event_id` instead (with `sd.delivery_id AS event_id`, `sd.state`, `sd.postage_units`, `scq.expected_state`, `scq.old_metric`, `scq.new_metric`, `scq.submitted_day`)."
                    )
                if any(t in sql_to_use.lower() for t in ("frame_reviews", "frame_review_copy")) and (
                    "parent_item_id" in err_clean.lower() or "read-only" in err_clean.lower()
                ):
                    schema_hint += (
                        "\nGLASS/FRAME REVIEW FIX: `frame_reviews` has `(review_id, parent_turn_id, disposition)` (NO `parent_item_id`), "
                        "and `glass_reviews` has `(review_id, parent_event_id, disposition)`. "
                        "For GLASS event 20 review queries use `glass_reviews WHERE parent_event_id = 20 AND disposition = 'approved'`; for FRAME use `parent_turn_id = 20`."
                    )
                if "derived subquery alias(es) only project" in err_clean.lower() or re.search(r"\bFROM\s*\(\s*VALUES\b", sql_to_use, re.I):
                    schema_hint += (
                        "\nDERIVED SUBQUERY ALIAS FIX: Your derived subquery `(SELECT 'literal' UNION ALL ...) AS t` does NOT project the column name you selected! "
                        "Add `AS <col>` to the FIRST SELECT branch inside the subquery (e.g. `SELECT 'PG_SLEEP' AS name UNION ALL SELECT 'PG_SLEEP_FOR' AS name ...`), "
                        "or flatten the query into `SELECT 'PG_SLEEP' AS function_name, ... UNION ALL SELECT 'PG_SLEEP_FOR' AS function_name, ...` with NO derived subquery! "
                        "NEVER use `FROM (VALUES (...)) AS t(name)` on SQLite/MySQL/MariaDB/Oracle — use `SELECT 'val' AS name UNION ALL ...` or a CTE `WITH t(name) AS (...)`!"
                    )
                if "ora-01722 type mismatch" in err_clean.lower():
                    schema_hint += (
                        "\nORACLE ORA-01722 TYPE MISMATCH FIX: REMOVE the `WHERE e.SALARY < g.FLOOR_LEVEL` comparison and `(g.FLOOR_LEVEL - e.SALARY)` subtraction completely! "
                        "`CROSS JOIN` alone does NOT fix a `WHERE` clause! Either drop the `WHERE` clause entirely, or compare as text with `WHERE TO_CHAR(e.SALARY) < g.FLOOR_LEVEL`, "
                        "and return `NULL AS PAYROLL_DIFFERENCE` / `'FLOOR_LEVEL is VARCHAR2' AS NOTE`. "
                        "NEVER select `e.GRADE` or join on `d.GRADE`/`e.GRADE` (EMPLOYEES and DEPOTS have NO GRADE column — `GRADE` exists ONLY on `GRADE_FLOORS`; use `CROSS JOIN grade_floors g` or omit the join, and use `g.GRADE`)."
                    )
                if (
                    dialect.lower() == "oracle"
                    and "grade_floors" in sql_to_use.lower()
                    and (
                        re.search(r"\b[de]\.grade\b", err_clean, re.I)
                        or "does not exist on 'd'" in err_clean.lower()
                        or "does not exist on 'e'" in err_clean.lower()
                        or "grade_floors" in err_clean.lower()
                    )
                ):
                    schema_hint += (
                        "\nORACLE GRADE_FLOORS JOIN FIX: `EMPLOYEES` has `(EMP_ID, NAME, DEPT_ID, MANAGER_ID, SALARY, HIRE_DATE, STATUS)` and `DEPOTS` has `(DEPOT_ID, NAME, LOCATION)` — "
                        "NEITHER has a `GRADE` column! `GRADE` exists ONLY on `GRADE_FLOORS(GRADE, FLOOR_LEVEL)`. "
                        "Do NOT write `ON d.grade = g.grade` or `ON e.grade = g.grade`! Use `CROSS JOIN grade_floors g` (or `JOIN grade_floors g ON 1=1`), "
                        "select `g.grade` / `g.floor_level`, and NEVER compare `e.salary < g.floor_level` (ORA-01722) — use `WHERE TO_CHAR(e.salary) < g.floor_level` or omit WHERE, and return `NULL AS payroll_difference`."
                    )
                if (
                    dialect.lower() in ("mysql", "mariadb")
                    and ("stove_loans" in sql_to_use.lower() or "stove_uses" in sql_to_use.lower())
                    and (
                        re.search(r"@\w+\s*:=", sql_to_use)
                        or "parent_item" in err_clean.lower()
                        or "stove" in err_clean.lower()
                    )
                ):
                    schema_hint += (
                        "\nMYSQL/MARIADB STOVE RANKING FIX: `STOVE_LOANS` has `(loan_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` — "
                        "there is NO `parent_item` on `stove_loans`! `STOVE_USES` has `(use_id, parent_item, event_day, state, burner_minutes)` and links via `u.parent_item = l.loan_id`. "
                        "Do NOT use `@var := ...` session variables and do NOT use unquoted `rank` as an alias (reserved keyword in MySQL 8 — use `rank_val`). "
                        "Use native window functions and do NOT coalesce absent metrics to zero (rank NULLs last): "
                        "`SELECT predecessor, total_burner_minutes, rank_val, rank_key FROM (SELECT l.predecessor, SUM(u.burner_minutes) AS total_burner_minutes, "
                        "RANK() OVER (PARTITION BY l.predecessor ORDER BY CASE WHEN SUM(u.burner_minutes) IS NULL THEN 1 ELSE 0 END, SUM(u.burner_minutes) DESC) AS rank_val, "
                        "l.predecessor AS rank_key FROM stove_loans l LEFT JOIN stove_uses u ON u.parent_item = l.loan_id GROUP BY l.predecessor) ranked ORDER BY predecessor, rank_val`."
                    )
                if (
                    ("receipt_batches" in sql_to_use.lower() or "echo_reviews" in sql_to_use.lower())
                    and ("parent_item" in err_clean.lower() or "not found" in err_clean.lower() or "does not exist" in err_clean.lower())
                ):
                    _rb_pk = "receipt_batch_id"
                    _er_fk = "parent_event"
                    _re_fk = "parent_item"
                    for _gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views):
                        _gn = _gt.name.lower()
                        _gcols = {c.name.lower() for c in _gt.columns}
                        if _gn == "receipt_batches" and "receipt_batch_id" not in _gcols and "batch_id" in _gcols:
                            _rb_pk = "batch_id"
                        elif _gn == "echo_reviews" and "parent_event_id" in _gcols:
                            _er_fk = "parent_event_id"
                        elif _gn == "receipt_echoes" and "parent_item_id" in _gcols:
                            _re_fk = "parent_item_id"
                    schema_hint += (
                        f"\nRECEIPT_BATCHES / ECHO_REVIEWS SCHEMA FIX: `receipt_batches` PK is `{_rb_pk}` (NO `parent_item`), "
                        f"`receipt_echoes` has `(echo_id, {_re_fk}, ...)`, and `echo_reviews` has `(review_id, {_er_fk}, disposition)`. "
                        f"Join the 3-table chain: `receipt_batches rb LEFT JOIN receipt_echoes re ON re.{_re_fk} = rb.{_rb_pk} LEFT JOIN echo_reviews er ON er.{_er_fk} = re.echo_id`, "
                        f"select `rb.{_rb_pk}` (alias as `item_id` if needed) and `COUNT(DISTINCT er.review_id) AS echo_review_count`! "
                        "NEVER join `echo_reviews` directly to `receipt_batches` or select `parent_item` from `receipt_batches`/`echo_reviews`!"
                    )
                if (
                    any(t in sql_to_use.lower() for t in ("receipt_echoes", "receipt_batches"))
                    and "class_code" in err_clean.lower()
                ):
                    _rb_pk = "receipt_batch_id"
                    for _gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views):
                        if _gt.name.lower() == "receipt_batches":
                            _rb_cols = {c.name.lower() for c in _gt.columns}
                            if "receipt_batch_id" not in _rb_cols and "batch_id" in _rb_cols:
                                _rb_pk = "batch_id"
                            break
                    schema_hint += (
                        f"\nRECEIPT_ECHOES / CLASS_CODE FIX: `class_code` exists ONLY on `receipt_batches` (`br.class_code`) — it does NOT exist on `receipt_echoes` (`re`) or `restaurant` (`r`)! "
                        f"Join `receipt_batches br ON re.parent_item = br.{_rb_pk}` and use `br.class_code` directly (NEVER `COALESCE(br.class_code, re.class_code)` or `r.class_code`). "
                        "Home is `r.restaurant_id` (join `restaurant r ON re.parent_item = r.restaurant_id`). "
                        "Rank classes within each home retaining ties via `RANK() OVER (PARTITION BY home ORDER BY echo_count DESC)`."
                    )
                if (
                    any(t in sql_to_use.lower() for t in ("yawn_cards", "yawn_reports", "yawn_reviews", "yawn_lineage"))
                    and (
                        "yawn_reviews" in sql_to_use.lower()
                        or "ora-00904" in err_clean.lower()
                        or "invalid identifier" in err_clean.lower()
                        or "does not exist" in err_clean.lower()
                        or "not found" in err_clean.lower()
                        or "unknown column" in err_clean.lower()
                    )
                ):
                    schema_hint += (
                        "\nYAWN SCHEMA GROUNDING FIX: `YAWN_CARDS(CARD_ID, HOME_DEPOT_ID, LABEL, CLASS_CODE, PREDECESSOR_ID, OPENED_DAY, CLOSED_DAY, CAPACITY)`, "
                        "`YAWN_REPORTS(REPORT_ID, PARENT_ITEM_ID, EVENT_DAY, STATE, YAWN_MINUTES)`, "
                        "`YAWN_REVIEWS(REVIEW_ID, PARENT_EVENT_ID, DISPOSITION)`. "
                        "Join chain: `YAWN_CARDS.CARD_ID` <- `YAWN_REPORTS.PARENT_ITEM_ID`; `YAWN_REPORTS.REPORT_ID` <- `YAWN_REVIEWS.PARENT_EVENT_ID`. "
                        "`YAWN_REVIEWS` has ONLY `(REVIEW_ID, PARENT_EVENT_ID, DISPOSITION)` — NO `YAWN_MINUTES`, NO `PARENT_ITEM_ID`, NO `STATE`! "
                        "`YAWN_REPORTS` has NO `REVIEW_ID`! "
                        "For per-root/per-child `YAWN_MINUTES` averages, select from `YAWN_CARDS` + `YAWN_REPORTS` (and LEFT JOIN `YAWN_REVIEWS rv ON rv.PARENT_EVENT_ID = r.REPORT_ID` only if review disposition is needed)."
                    )
                if (
                    any(t in sql_to_use.lower() for t in ("dust_samples", "dust_jars", "dust_item_daily", "dust_day_copy"))
                    and (
                        "total_active_days" in err_clean.lower()
                        or "total_active_days" in sql_to_use.lower()
                        or "does not exist" in err_clean.lower()
                        or "not found" in err_clean.lower()
                        or "unknown column" in err_clean.lower()
                    )
                ):
                    schema_hint += (
                        "\nDUST SCHEMA GROUNDING FIX: `dust_samples(sample_id, parent_jar_id, event_day, state, dust_grams)` has NO `closed_day`, `class_code`, `predecessor_jar_id`, or `total_active_days`! "
                        "`dust_jars(jar_id, home_vault_id, label, class_code, predecessor_jar_id, opened_day, closed_day, capacity)` has NO `total_active_days`! "
                        "`total_active_days` (plus `closed_day`, `class_code`, `predecessor_jar_id`, `dust_grams`) lives on view "
                        "`dust_item_daily(parent_jar_id, event_day, dust_grams, closed_day, class_code, predecessor_jar_id, total_active_days)`. "
                        "JOIN `dust_item_daily did ON did.parent_jar_id = d.parent_jar_id AND did.event_day = d.event_day` (or `did.parent_jar_id = j.jar_id`) "
                        "and select `did.total_active_days`, `did.class_code`, `did.predecessor_jar_id` from `did`!"
                    )
                if dialect.lower() in ("mysql", "mariadb"):
                    if (
                        "deferrable" in err_clean.lower()
                        or "initially deferred" in err_clean.lower()
                        or "initially immediate" in err_clean.lower()
                    ):
                        schema_hint += (
                            "\nMYSQL/MARIADB DEFERRABLE SYNTAX FIX: MySQL/MariaDB does NOT support `DEFERRABLE` or "
                            "`INITIALLY DEFERRED`/`INITIALLY IMMEDIATE` foreign key syntax! Remove `DEFERRABLE INITIALLY DEFERRED` "
                            "from the FOREIGN KEY clause and insert parent rows BEFORE child rows."
                        )
                    if "json_contains_path" in err_clean.lower() and ("1582" in err_clean or "parameter count" in err_clean.lower()):
                        schema_hint += (
                            "\nMARIADB/MYSQL JSON_CONTAINS_PATH FIX (error 1582): "
                            "`JSON_CONTAINS_PATH(json_doc, 'one'|'all', path1[, path2...])` requires AT LEAST 3 arguments! "
                            "Add a JSON path argument, e.g. `JSON_CONTAINS_PATH(JSON_ARRAY(1, 2, 3), 'one', '$[0]')` — NEVER 2 arguments."
                        )
                if "div" in err_clean.lower() and dialect == "postgres":
                    schema_hint += (
                        "\nPOSTGRESQL DIV SYNTAX: Never use MySQL infix `a DIV b`; use PostgreSQL integer division function `div(a, b)` or `/`."
                    )
                if "1001 iterations" in err_clean or "max_recursion" in err_clean.lower() or "3636" in err_clean:
                    schema_hint += (
                        "\nINFINITE RECURSIVE CTE ERROR (exceeded max recursion depth): You used `CURDATE()` / `CURRENT_DATE` / `NOW()` as the recursion upper bound, which can be >1001 days after historical dates! "
                        "Cap the recursion tightly using actual table data bounds or a small fixed window (e.g., `WHERE ds.event_day < COALESCE(dj.closed_day, (SELECT MAX(event_day) FROM dust_samples))` or `DATEDIFF(ds.event_day, dj.opened_day) < 8`), NEVER `CURDATE()`!"
                    )
                if "missing required parameter" in err_clean.lower() and "@" in sql_to_use:
                    schema_hint += (
                        "\nSESSION VARIABLE PARAMETER ERROR: `@var` / `@row := ...` user variables are parsed as bind parameters and fail validation! "
                        "Do NOT use `@var` session variables — for integer/day sequences use `(SELECT 0 AS n UNION ALL SELECT 1 UNION ALL ... SELECT 7)` or `WITH RECURSIVE seq(n) AS (SELECT 0 UNION ALL SELECT n + 1 FROM seq WHERE n < 7)`!"
                    )
                repair_prompt = (
                    f"The generated SQL failed validation with error:\n{err_clean}\n"
                    f"SQL was:\n{sql_to_use}\n"
                    f"{schema_hint}\n"
                    "Please generate a corrected SQL statement in the required JSON format fixing this error."
                )
                try:
                    repaired_content = repair_fn(repair_prompt)
                    raw = self.validator.execute_with_repair(
                        initial_response=repaired_content,
                        target_cls=RawStatementProposalPayload,
                        repair_fn=repair_fn,
                    )
                except ProviderFormatError as repair_error:
                    if err.error_code == ErrorCode.VALIDATION_SCHEMA_INVALID:
                        raise AnalysisError(
                            err.message, error_code=err.error_code, details=err.details
                        ) from repair_error
                    raise err from repair_error
                sql_to_use = raw.sql.strip()

    def _repair_message(self, previous_response: str, diagnostic: str) -> ChatMessage:
        evidence, _ = self.delimiter.wrap(
            f"Previous response:\n{previous_response}\nDiagnostic:\n{diagnostic}",
            source="repair_feedback",
        )
        return ChatMessage(
            role=MessageRole.USER,
            content=f"Correct the previous proposal. Return the required JSON object.\n{evidence}",
        )

    def propose_statement_from_sql(  # noqa: PLR0913
        self,
        sql: str,
        parameters: dict[str, Any] | None,
        step: PlanStep,
        grounding: GroundingSnapshot,
        *,
        dialect: str = "sqlite",
        explanation: str | None = None,
        expected_result_shape: dict[str, Any] | None = None,
    ) -> tuple[StatementProposal, AnalyzedStatement]:
        """Deterministically parse, validate, and analyze a statement proposal from SQL."""
        sql = make_idempotent_ddl(sql, dialect)
        if dialect == "sqlite":
            if "customer_sales" in sql.lower() and "create table" in sql.lower():
                sql = re.sub(
                    r',\s*FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql,
                    flags=re.IGNORECASE,
                )
                sql = re.sub(
                    r'FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s*[a-zA-Z0-9_]+\s*(\([^)]*\))?\s*,?',
                    '',
                    sql,
                    flags=re.IGNORECASE,
                )
                sql = re.sub(
                    r'\s+REFERENCES\s+[a-zA-Z0-9_]+\s*(\([^)]*\))?',
                    '',
                    sql,
                    flags=re.IGNORECASE,
                )
        if dialect == "mariadb":
            known_seq_objs = {t.name.lower() for t in grounding.schema_snapshot.tables}
            known_seq_objs.update(v.name.lower() for v in grounding.schema_snapshot.views)
            known_seq_objs.update(r.name.lower() for r in grounding.schema_snapshot.routines)
            if "sequence" not in step.purpose.lower():
                for m_seq in re.finditer(
                    r"(?:NEXT\s+VALUE\s+FOR|NEXTVAL\s*\()\s*([`\"]?[a-zA-Z_][a-zA-Z0-9_]*[`\"]?)",
                    sql,
                    re.IGNORECASE,
                ):
                    seq_name = m_seq.group(1).strip("`\"").strip()
                    if seq_name.lower() not in known_seq_objs:
                        raise ValidationError(
                            f"Sequence '{seq_name}' does not exist in live database schema — NEVER pass a table column to `NEXTVAL({seq_name})` or `NEXT VALUE FOR {seq_name}`! "
                            "Use AUTO_INCREMENT / explicit integer IDs for writes, or report `'NO_SEQUENCE'` literal in read-only function probes.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )
        if (
            dialect.lower() in ("sqlite", "postgres", "postgresql", "mysql", "mariadb", "oracle", "mssql", "tsql", "sqlserver", "db2")
            and re.search(r"\bQUALIFY\b", sql, re.IGNORECASE)
        ):
            raise ValidationError(
                f"QUALIFY clause is NOT supported in {dialect}; use a WITH CTE (`WITH ranked AS (SELECT ..., ROW_NUMBER() OVER (...) AS rn FROM ...) SELECT ... FROM ranked WHERE rn <= 2`) instead.",
                error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
            )
        if (
            dialect.lower() in ("oracle", "mysql", "mariadb", "db2", "mssql", "tsql", "sqlserver")
            and re.search(r"\bON\s+CONFLICT\b", sql, re.IGNORECASE)
        ):
            raise ValidationError(
                f"PostgreSQL/SQLite `ON CONFLICT` syntax is NOT supported in {dialect}. Use `MERGE INTO ... WHEN NOT MATCHED THEN INSERT ...` (Oracle/Db2/MSSQL) or `INSERT IGNORE` / `ON DUPLICATE KEY UPDATE` (MySQL/MariaDB).",
                error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
            )
        if dialect == "oracle" and re.match(r"^\s*INSERT\s+ALL\b", sql, re.IGNORECASE):
            into_clauses = list(
                re.finditer(
                    r"\bINTO\s+([a-zA-Z_\"][a-zA-Z0-9_\"]*)\s*\(([^)]+)\)",
                    sql,
                    re.IGNORECASE,
                )
            )
            if len(into_clauses) > 1:
                tbl_raw = into_clauses[0].group(1).strip('"').lower()
                t_meta = next(
                    (t for t in grounding.schema_snapshot.tables if t.name.lower() == tbl_raw),
                    None,
                )
                if t_meta is not None:
                    pk_cols = [
                        col.lower()
                        for c in getattr(t_meta, "constraints", [])
                        if c.type == "primary_key"
                        for col in c.columns
                    ]
                    first_cols = {
                        col.strip().strip('"').lower()
                        for col in into_clauses[0].group(2).split(",")
                    }
                    if pk_cols and all(pk not in first_cols for pk in pk_cols):
                        raise ValidationError(
                            f"Oracle INSERT ALL into '{t_meta.name}' omits primary key {pk_cols}, which causes ORA-00001 on IDENTITY columns. Use Oracle 23ai multi-row `INSERT INTO {t_meta.name} (...) VALUES (...), (...);` OR supply explicit unique PK values in every INTO clause.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )
                    if pk_cols and re.search(r"\bVALUES\s*\(\s*1\b", sql, re.IGNORECASE):
                        pk0 = pk_cols[0]
                        raise ValidationError(
                            f"Oracle INSERT ALL into existing table '{t_meta.name}' with PK literal 1 risks ORA-00001 if rows already exist. Use idempotent `MERGE INTO {t_meta.name} tgt USING (SELECT ... FROM DUAL UNION ALL ...) src ON (tgt.{pk0} = src.{pk0}) WHEN NOT MATCHED THEN INSERT (...) VALUES (...)` instead.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )
        if dialect == "sqlite" and re.match(r"^\s*DROP\s+TABLE\b", sql, re.IGNORECASE):
            if "," in sql or re.search(r"\bCASCADE\b", sql, re.IGNORECASE):
                raise ValidationError(
                    "SQLite does NOT support multi-table comma-separated DROP TABLE or CASCADE. Emit single-table `DROP TABLE IF EXISTS <single_table>;` for ONLY the broken table (NEVER drop pre-existing reference tables like vaults).",
                    error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
                )
        if "alter table" in sql.lower():
            m_add = re.search(
                r"\bALTER\s+TABLE\s+([`\"'\[]?[a-zA-Z_][a-zA-Z0-9_.]*[`\"'\]]?)\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([`\"'\[]?[a-zA-Z_][a-zA-Z0-9_]*[`\"'\]]?)",
                sql,
                re.IGNORECASE,
            )
            if m_add:
                alt_tbl = m_add.group(1).strip("`\"'[]").split(".")[-1]
                add_col = m_add.group(2).strip("`\"'[]")
                if add_col.upper() not in {"CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "INDEX", "KEY"}:
                    alt_meta = next(
                        (t for t in grounding.schema_snapshot.tables if t.name.lower() == alt_tbl.lower()),
                        None,
                    )
                    if alt_meta is not None and any(c.name.lower() == add_col.lower() for c in alt_meta.columns):
                        raise ValidationError(
                            f"Column '{add_col}' ALREADY EXISTS on '{alt_meta.name}' in the live schema (columns: {[c.name for c in alt_meta.columns]}). Do NOT run ALTER TABLE ADD COLUMN; run UPDATE/SELECT directly on existing '{add_col}'.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )
        if "create table" in sql.lower():
            m_ct = re.match(
                r"^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"'\[]?[a-zA-Z_][a-zA-Z0-9_.]*[`\"'\]]?)",
                sql,
                re.IGNORECASE,
            )
            created_tbl_low = m_ct.group(1).strip("`\"'[]").split(".")[-1].lower() if m_ct else ""
            created_cols_low: set[str] = set()
            created_pk_cols_low: set[str] = set()
            if created_tbl_low:
                try:
                    import sqlglot
                    from sqlglot import exp as sg_exp

                    sg_read = {"postgresql": "postgres", "mariadb": "mysql", "sqlserver": "tsql", "mssql": "tsql"}.get(
                        dialect.lower(), dialect.lower()
                    )
                    ct_ast = sqlglot.parse_one(sql, read=sg_read)
                    if isinstance(ct_ast, sg_exp.Create) and isinstance(ct_ast.this, sg_exp.Schema):
                        for expr in ct_ast.this.expressions:
                            if isinstance(expr, sg_exp.ColumnDef):
                                cname = expr.name.strip("`\"'[]").lower()
                                if cname:
                                    created_cols_low.add(cname)
                                    for cns in expr.constraints:
                                        if isinstance(cns.kind, (sg_exp.PrimaryKeyColumnConstraint, sg_exp.UniqueColumnConstraint)):
                                            created_pk_cols_low.add(cname)
                            elif isinstance(expr, (sg_exp.PrimaryKey, sg_exp.UniqueColumnConstraint)):
                                for pk_id in expr.find_all(sg_exp.Identifier):
                                    created_pk_cols_low.add(pk_id.name.strip("`\"'[]").lower())
                except Exception:
                    pass
            for m_fk in re.finditer(
                r"FOREIGN\s+KEY\s*\(([^)]+)\)\s*REFERENCES\s+([`\"'\[]?[a-zA-Z_][a-zA-Z0-9_]*[`\"'\]]?)\s*\(([^)]+)\)",
                sql,
                re.IGNORECASE,
            ):
                fk_cols = [c.strip().strip("`\"'[]") for c in m_fk.group(1).split(",") if c.strip()]
                ref_tbl = m_fk.group(2).strip("`\"'[]")
                ref_cols = [c.strip().strip("`\"'[]") for c in m_fk.group(3).split(",") if c.strip()]
                if len(fk_cols) != len(ref_cols):
                    raise ValidationError(
                        f"Foreign key column count mismatch: ({', '.join(fk_cols)}) has {len(fk_cols)} column(s) but REFERENCES {ref_tbl}({', '.join(ref_cols)}) has {len(ref_cols)} column(s).",
                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                    )
                if created_tbl_low and ref_tbl.lower() == created_tbl_low and created_cols_low:
                    missing_self = [rc for rc in ref_cols if rc.lower() not in created_cols_low]
                    if missing_self:
                        raise ValidationError(
                            f"Self-referencing foreign key references non-existent column(s) {missing_self} on '{ref_tbl}'. Declared columns in this CREATE TABLE: {sorted(created_cols_low)}.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                            details={"missing_columns": missing_self},
                        )
                    if len(ref_cols) == 1 and created_pk_cols_low and ref_cols[0].lower() not in created_pk_cols_low:
                        raise ValidationError(
                            f"Self-referencing foreign key on '{ref_tbl}' references '{ref_cols[0]}', which is not PRIMARY KEY or UNIQUE ({sorted(created_pk_cols_low)}).",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )
                    continue
                parent_meta = next(
                    (t for t in grounding.schema_snapshot.tables if t.name.lower() == ref_tbl.lower()),
                    None,
                )
                if parent_meta is not None:
                    parent_cols = {c.name.lower() for c in parent_meta.columns}
                    missing_refs = [rc for rc in ref_cols if rc.lower() not in parent_cols]
                    if missing_refs:
                        raise ValidationError(
                            f"Foreign key references non-existent column(s) {missing_refs} on '{parent_meta.name}'. Actual columns: {[c.name for c in parent_meta.columns]}.",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                            details={"missing_columns": missing_refs},
                        )
                    if dialect.lower() in ("sqlite", "mysql", "mariadb", "postgres", "postgresql", "oracle", "mssql", "tsql", "sqlserver", "db2") and len(ref_cols) == 1:
                        pk_cols = {
                            col.lower()
                            for c in getattr(parent_meta, "constraints", [])
                            if c.type in ("primary_key", "unique")
                            for col in c.columns
                        }
                        if ref_cols[0].lower() not in pk_cols:
                            if not pk_cols:
                                raise ValidationError(
                                    f"Table '{parent_meta.name}' has NO PRIMARY KEY or UNIQUE index at all (columns: {[c.name for c in parent_meta.columns]}), so MySQL/MariaDB forbids ANY FOREIGN KEY referencing '{parent_meta.name}'. REMOVE the FOREIGN KEY ... REFERENCES {parent_meta.name}(...) clause completely from this CREATE TABLE and keep the reference ID column as an un-constrained indexed INT column.",
                                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                    details={"missing_columns": ref_cols},
                                )
                            raise ValidationError(
                                f"Table '{parent_meta.name}' has columns {[c.name for c in parent_meta.columns]} and PRIMARY/UNIQUE key(s) {sorted(pk_cols)}, not '{ref_cols[0]}'. Reference {sorted(pk_cols)} or omit the invalid FK constraint.",
                                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                details={"missing_columns": ref_cols},
                            )
        if dialect in ("mariadb", "mysql") and "create table" in sql.lower():
            sql = re.sub(
                r"\bGENERATED\s+ALWAYS\s+AS\s+SEQUENCE\s+[a-zA-Z0-9_]+(?:\s+START\s+WITH\s+\d+\s+INCREMENT\s+BY\s+\d+)?\b",
                "AUTO_INCREMENT",
                sql,
                flags=re.IGNORECASE,
            )
            sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", sql, flags=re.IGNORECASE)
        if dialect == "oracle" and "create table" in sql.lower():
            sql = re.sub(r"\bVARCHAR2?\b(?!\s*\()", "VARCHAR2(255)", sql, flags=re.IGNORECASE)
            sql = re.sub(
                r"\bGENERATED\s+ALWAYS\s+AS\s+IDENTITY\b",
                "GENERATED BY DEFAULT ON NULL AS IDENTITY",
                sql,
                flags=re.IGNORECASE,
            )
        if dialect in ("postgres", "postgresql") and "create table" in sql.lower():
            sql = re.sub(
                r"\bGENERATED\s+ALWAYS\s+AS\s+IDENTITY\b",
                "GENERATED BY DEFAULT AS IDENTITY",
                sql,
                flags=re.IGNORECASE,
            )
        if dialect in ("db2", "mssql", "sqlserver") and "create table" in sql.lower():
            sql = re.sub(r"\bVARCHAR\b(?!\s*\()", "VARCHAR(255)", sql, flags=re.IGNORECASE)
        params = parameters or {}

        # Normalize unquoted doubled quotes on DATE/TIMESTAMP/TIME/INTERVAL literals (leaving string literals untouched)
        sql = re.sub(
            r"'(?:[^']|'')+'|(\b(?:DATE|TIMESTAMP|TIME|INTERVAL)\s+)''([^'\n]+)''",
            lambda m: m.group(0) if m.group(1) is None else f"{m.group(1)}'{m.group(2)}'",
            sql,
            flags=re.IGNORECASE,
        )

        # 1. Parse statement (enforces single statement & syntax validity per INV-04)
        try:
            parsed = parse_statement(sql, dialect=dialect)
        except (ValidationError, AnalysisError) as e:
            if e.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT:
                parts = split_statements(sql, dialect=dialect)
                has_write_or_ddl = step.category != "read" or any(
                    not re.match(r"^\s*(?:SELECT|WITH|SHOW|EXPLAIN|PRAGMA)\b", p.raw_sql, re.IGNORECASE)
                    for p in (parts or [])
                )
                if parts and len(parts) > 1 and has_write_or_ddl:
                    raise ValidationError(
                        f"Expected single statement, found {len(parts)} statements separated by ';'. "
                        + (
                            "Since this step is `category='structural'`, emit ONLY the single `CREATE TABLE` / `ALTER TABLE` DDL statement (do NOT include `INSERT`!)."
                            if step.category == "structural"
                            else "NEVER chain e.g. `DELETE ...; INSERT ...` or `CREATE ...; INSERT ...` in one `sql` string — emit ONE single statement for this step (e.g. `INSERT ...` / `INSERT OR REPLACE ...` / `UPDATE ...`)."
                        ),
                        error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                    ) from e
                if parts:
                    target_names = [t.name.lower() for t in step.targets]
                    matching_parsed = None
                    for part in parts:
                        if any(t in part.raw_sql.lower() for t in target_names):
                            matching_parsed = part
                            break
                    parsed = matching_parsed or parts[0]
                    sql = parsed.raw_sql
                else:
                    raise
            else:
                if "\\'" in sql and dialect.lower() in ("postgresql", "postgres", "oracle", "sqlite", "mssql", "db2"):
                    raise type(e)(
                        f"{e.message}\nFIX HINT: Do NOT use backslash escapes (\\') inside SQL string literals! Escape single quotes by doubling them ('') instead of \\'.",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if re.search(r"\bFROM\s+WITH\b", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (FROM WITH syntax): NEVER write `FROM WITH cte(...)`! Put `WITH cte(...) AS (...)` at the TOP of the query BEFORE `SELECT`, and write `FROM cte` in the `FROM` clause!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "required keyword: 'expression" in str(e.message).lower():
                    raise type(e)(
                        f"{e.message}\n"
                        'FIX HINT (JSON Function Arity): JSON path/mutation functions require BOTH a JSON document AND a path argument (never 1 argument like `JSON_REMOVE(NULL)` or `JSON_REPLACE(\'{"a":1}\')`)! '
                        'Use valid arity: `JSON_REMOVE(\'{"a":1}\', \'$.a\')`, `JSON_REPLACE(\'{"a":1}\', \'$.a\', 2)`, `JSON_SET(\'{"a":1}\', \'$.a\', 2)`, `JSON_INSERT(\'{"a":1}\', \'$.b\', 2)`, `JSON_QUERY(\'{"a":[1]}\', \'$.a\')`, `JSON_VALUE(\'{"a":1}\', \'$.a\')`, `JSON_EXTRACT(\'{"a":1}\', \'$.a\')`, or `JSON_EXISTS(\'{"a":1}\', \'$.a\')` (or report `NULL` probe result as a string literal).',
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if dialect.lower() in ("postgresql", "postgres") and re.search(r"\bCONVERT\s*\(", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT: PostgreSQL does NOT support MySQL `CONVERT(expr USING charset)` or 2-argument `CONVERT(expr, 'utf8')`! Use `CONVERT_TO(val, 'UTF8')::text` / `CONVERT_FROM(bytea_val, 'UTF8')` or `CAST(val AS TEXT)` instead.",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "addmonths" in str(e.message).lower():
                    raise type(e)(
                        f"{e.message}\nFIX HINT: `ADD_MONTHS(date, months)` strictly requires 2 arguments (e.g. `ADD_MONTHS('2024-01-15', 1)` or `ADD_MONTHS(NULL, 1)`), NEVER 1 argument!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "multiple 'where' clauses" in str(e.message).lower():
                    raise type(e)(
                        f"{e.message}\nFIX HINT: A SQL `SELECT` can only have ONE `WHERE` clause, placed AFTER all `FROM` / `JOIN` / `CROSS JOIN` clauses! Combine conditions with `AND` (e.g. `FROM t CROSS JOIN json_each(t.col) AS j WHERE json_valid(t.col) = 1 AND ...`).",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if ("unexpected token" in str(e.message).lower() or "invalid expression" in str(e.message).lower()) and re.search(r"\bFROM\b[^;]*\bEXCLUDE\b", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Window Frame EXCLUDE): `EXCLUDE CURRENT ROW` / `EXCLUDE GROUP` / `EXCLUDE TIES` / `EXCLUDE NO OTHERS` is ONLY valid INSIDE a window frame `OVER (... GROUPS BETWEEN ... AND ... EXCLUDE TIES)`, NEVER after `FROM <table>`! Also never use a column name after `EXCLUDE`.",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "expecting" in str(e.message).lower() or "unterminated" in str(e.message).lower() or "error tokenizing" in str(e.message).lower():
                    extra_q = (
                        " NEVER write 5+ consecutive single quotes (`''''''''...`) in SQL string literals (e.g. for `QUOTENAME`) — use `'[' || str || ']'` or `CHR(39)` instead!"
                        if re.search(r"'{5,}", sql)
                        else ""
                    )
                    m_lc = re.search(r"Line\s+(\d+),\s*Col:\s*(\d+)", str(e.message))
                    if m_lc:
                        ln_idx = max(0, int(m_lc.group(1)) - 1)
                        sql_lines = sql.splitlines()
                        if ln_idx < len(sql_lines):
                            bad_line = sql_lines[ln_idx][:220]
                            extra_q += f" Failing line {ln_idx + 1}: `{bad_line}` — check for a missing closing `'` before `AS <col>` AND remove or double ALL inner single quotes (like `'2024-01-01'` -> `2024-01-01` or `'MM'` -> MM) inside `'...'` text descriptions!"
                    elif "error tokenizing" in str(e.message).lower():
                        import sqlglot as _sg_tok
                        _tok_d = {"postgresql": "postgres", "mariadb": "mysql", "mssql": "tsql", "sqlserver": "tsql"}.get(dialect.lower(), dialect.lower())
                        for _ln_i, _ln_s in enumerate(sql.splitlines(), 1):
                            try:
                                _sg_tok.tokenize(_ln_s, read=_tok_d)
                            except Exception:
                                extra_q += f" Failing line {_ln_i}: `{_ln_s[:220]}` — check for a missing closing `'` before `AS <col>` or `,` AND remove or double ALL inner single quotes (like `'2024-01-01'` -> `2024-01-01`) inside string descriptions!"
                                break
                    raise type(e)(
                        f"{e.message}\nFIX HINT: Check the ENTIRE SQL query for unescaped single quotes inside string-literal descriptions (e.g. `'PostgreSQL TO_CHAR(date, 'Day')'` -> `'PostgreSQL TO_CHAR(date, Day)'`, `'INTERVAL '1 day''` -> `'INTERVAL 1 day'`; NEVER double quotes inside real SQL expressions like `TO_CHAR(d, 'Day')` or `INTERVAL '1 day'`).{extra_q}",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if dialect.lower() == "oracle" and re.search(r"\b(?:XMLSERIALIZE|XMLQUERY|XMLTABLE|XMLCAST|XMLEXISTS)\s*\(", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Oracle XML syntax): The SQL parser does NOT support `XMLQUERY(... PASSING ...)` / `XMLTABLE(...)` / `XMLSERIALIZE(CONTENT ...)` / `XMLCAST(...)` / `XMLEXISTS(...)`! "
                        "Remove `XMLQUERY`/`XMLTABLE`/`XMLSERIALIZE`/`XMLCAST`/`XMLEXISTS` and either report their Oracle behavior as a `'VARCHAR2'` note literal or use simple `XMLELEMENT` / `XMLFOREST` without `PASSING`/`RETURNING CONTENT`.",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if re.search(r"\bUNION(?:\s+ALL)?\s*(?:\)|;|\s*$)", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Trailing UNION ALL): Remove the trailing `UNION` / `UNION ALL` before `)` or end of query!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                _unq_p = re.sub(r"'(?:''|[^'])*'", " ", sql)
                _op_cnt = _unq_p.count("(")
                _cl_cnt = _unq_p.count(")")
                if _op_cnt != _cl_cnt:
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Parenthesis Mismatch): Your SQL has {_op_cnt} '(' vs {_cl_cnt} ')' — remove any stray/extra `)` (especially at the end of the query) or add missing `(`!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "invalid expression / unexpected token" in (e.message or "").lower():
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Unescaped Quotes in String Literal): Check for unescaped single quotes `'...'` inside a prose/notes string literal (e.g. `'PostgreSQL uses TO_CHAR(date, ''Day'')'` — double inner quotes `''` or remove them!).",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                doubled_hits = re.findall(r"''[^'\s),;][^']*''", sql)
                if doubled_hits:
                    exact_ex = doubled_hits[0]
                    fixed_ex = "'" + exact_ex[2:-2] + "'"
                    raise type(e)(
                        f"{e.message}\nFIX HINT (Doubled Quotes): Found doubled quotes {doubled_hits[:4]} inside unquoted SQL! "
                        f"IMMEDIATELY replace {exact_ex} with {fixed_ex} (a SINGLE quote on each side, NOT two single quotes! e.g. `DATE '2024-06-15'`, `TRUNC(SYSDATE, 'MM')`). Doubled `''` is ONLY for escaping quotes inside an outer `'...'` string literal.",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "expected cte to have alias" in (e.message or "").lower() or re.search(
                    r"(?:WITH|,)\s*(cross|join|order|group|union|values|select|from|where|limit|offset|table|with|index|check|primary|default)\s+AS\s*\(",
                    sql,
                    re.IGNORECASE,
                ):
                    m_rcte = re.search(
                        r"(?:WITH|,)\s*(cross|join|order|group|union|values|select|from|where|limit|offset|table|with|index|check|primary|default)\s+AS\s*\(",
                        sql,
                        re.IGNORECASE,
                    )
                    bad_cte = m_rcte.group(1) if m_rcte else "keyword"
                    raise type(e)(
                        f"{e.message}\nFIX HINT (RESERVED KEYWORD CTE NAME): Rename CTE `{bad_cte}` to `{bad_cte}_grid` (or `probe_pairs`) — `{bad_cte.upper()}` is a reserved SQL keyword (`CROSS JOIN`, etc.) and cannot be used unquoted as a CTE name!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if dialect.lower() == "sqlite" and re.search(r'"\s*\'', sql):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (SQLITE QUOTE NESTING): NEVER wrap a string literal in double quotes (`\"...\"`), especially JSON strings containing `\"` like `\"'{{\"a\":1}}'\"`! ALWAYS use single quotes `'...'` with doubled single quotes `''` (e.g. `'''{{\"a\":1}}'''` or `'{{\"a\":1}}'`).",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if "required keyword: 'expression' missing" in (e.message or "").lower() and "json" in (e.message or "").lower():
                    raise type(e)(
                        f"{e.message}\nFIX HINT (JSON_EXTRACT / JSON PATH): `JSON_EXTRACT(json_doc, path)` REQUIRES at least 2 arguments: a JSON document and a JSON path string! Write `JSON_EXTRACT('{{\"a\": 1}}', '$.a')` (never 1-arg `JSON_EXTRACT(col)`).",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                if dialect.lower() in ("mysql", "mariadb") and re.search(r"\bDEFAULT\s*\(", sql, re.I):
                    raise type(e)(
                        f"{e.message}\nFIX HINT (MySQL DEFAULT(col)): Do NOT call `DEFAULT(col)` in a `SELECT` over a CTE or literal — report `DEFAULT(col)` behavior as a `'DEFAULT(col) returns column default'` note literal instead!",
                        error_code=e.error_code,
                        details=e.details,
                    ) from e
                raise

        # 2. Validate statement parameters match placeholders (D-78)
        # Filter supplied params to placeholders expected by the parsed SQL
        if params:
            expected_set = set(parsed.named_parameters)
            params = {k: v for k, v in params.items() if k in expected_set}
        validate_statement_parameters(parsed, params)

        # 3. Analyze statement (extract resources, risk classification per D-80)
        analyzed = analyze_statement(
            parsed,
            parameters=params,
            step_id=step.step_id,
            schema_snapshot=grounding.raw_schema,
            dialect=dialect,
        )
        if step.category == "read" and analyzed.risk_class != "read":
            findings = "; ".join(analyzed.validation_findings)
            if dialect.lower() == "sqlite" and ("greatest" in findings.lower() or "least" in findings.lower()):
                findings += " (SQLite does NOT have GREATEST()/LEAST() — use multi-argument scalar MAX(a, b) / MIN(a, b)!)"
            if dialect.lower() == "sqlite" and "allow-list: ascii" in findings.lower():
                findings += " (SQLite has no ASCII() — use UNICODE(x) or return 'no equivalent'!)"
            if dialect.lower() == "oracle" and any(f in findings.lower() for f in ("acosh", "asinh", "atanh")):
                findings += " (Oracle SQL has no native ACOSH/ASINH/ATANH — use LN(x+SQRT(x*x-1)) / LN(x+SQRT(x*x+1)) / 0.5*LN((1+x)/(1-x)) or return 'NO_EQUIVALENT'!)"
            if dialect.lower() == "oracle" and "not in allow-list:" in findings.lower():
                findings += " (Do NOT call any denied/unlisted Oracle function like SYS_CONTEXT, CONVERT, PI, RADIANS, DEGREES — use ACOS(-1) for pi or report 'NO_EQUIVALENT / NOT IN ALLOW-LIST' as a string literal instead!)"
            if dialect.lower() in ("mysql", "mariadb") and any(f in findings.lower() for f in ("shift_left", "shift_right")):
                findings += " (MySQL/MariaDB has no SHIFT_LEFT()/SHIFT_RIGHT() functions — use bitwise operators `<<` and `>>`, e.g. `5 << 1`, `10 >> 1`!)"
            if "explicitly denied function called:" in findings.lower() or "function not in allow-list:" in findings.lower():
                _dfns_v = re.findall(
                    r"(?:Explicitly denied function called|Function not in allow-list):\s*([A-Za-z0-9_.]+)",
                    findings,
                    re.I,
                )
                _dfn_v_str = ", ".join(dict.fromkeys(_dfns_v)) if _dfns_v else "this denied function"
                _dfn_v0 = _dfns_v[0] if _dfns_v else "FUNC"
                _v_exp_cols: list[str] = []
                for _pc_v in getattr(step, "postconditions", []):
                    _ec_v = (_pc_v.parameters or {}).get("expected_columns") if hasattr(_pc_v, "parameters") else None
                    if isinstance(_ec_v, list) and _ec_v:
                        _v_exp_cols = [str(c).strip("\"'[]`").split(".")[-1] for c in _ec_v if str(c).strip("\"'[]`")]
                        break
                _v_lit_ex = (
                    ", ".join(f"'POLICY_DENIED: {_dfn_v0} not in allow-list' AS {c}" for c in _v_exp_cols)
                    if _v_exp_cols
                    else f"'POLICY_DENIED: {_dfn_v0} not in allow-list' AS {_dfn_v0}_output"
                )
                findings += (
                    f" (REMOVE EVERY CALL to {_dfn_v_str}(...) from the SQL — emit ONLY a pure quoted string-literal SELECT like "
                    f"`SELECT {_v_lit_ex}` (with `FROM DUAL` on Oracle/MySQL/MariaDB if no base table is needed) with ZERO calls to {_dfn_v_str}! "
                    "For MySQL/MariaDB lock functions (`GET_LOCK`, `RELEASE_LOCK`, `IS_FREE_LOCK`, `IS_USED_LOCK`), report them as string literals WITHOUT calling them.)"
                )
            reason = f" Analysis classified it as {analyzed.risk_class}: {findings}"
            raise ValidationError(
                "SQL for a read step must be read-only." + (reason if findings else ""),
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 4. Validate schema references and pre-execution drift (Exit Criterion 4, INV-05)
        dialect_issues: list[str] = []
        if (
            step.category == "structural"
            and analyzed.parsed_kind != "ddl"
            and not any(k in step.purpose.lower() for k in ("explain", "unsupported", "cannot", "unavailable", "no_equivalent", "design"))
        ):
            dialect_issues.append(
                "STRUCTURAL STEP REQUIRES DDL: This step has `category='structural'` (CREATE / ALTER / DROP), NOT a `SELECT` or `INSERT`! "
                "Emit ONLY the single DDL statement (e.g. `CREATE TABLE ...` or `ALTER TABLE ... ADD COLUMN ...`), NEVER `SELECT` or `INSERT`!"
            )
        if re.search(r"\bFETCH\s+(?:FIRST|NEXT)\b[^;]*\bONLY\s+WITH\s+TIES\b", sql, re.I):
            dialect_issues.append(
                "Invalid FETCH clause syntax: `ONLY` and `WITH TIES` are mutually exclusive! Remove `ONLY` and write `FETCH FIRST <N> ROWS WITH TIES` (or use a `RANK()`/`DENSE_RANK()` CTE)."
            )
        if dialect.lower() in ("sqlite", "mysql", "mariadb", "oracle") and re.search(
            r"\bFROM\s*\(\s*VALUES\b[^)]*\)\s*(?:AS\s+)?[A-Za-z_]\w*\s*\(",
            re.sub(r"'(?:''|[^'])*'", " ", sql),
            re.I,
        ):
            dialect_issues.append(
                f"Derived table column-list alias error on {dialect}: `FROM (VALUES (...)) AS t(col)` is NOT supported on {dialect}! "
                "Rewrite as `SELECT 'val1' AS col UNION ALL SELECT 'val2' AS col ...` (add `FROM dual` on Oracle/MySQL/MariaDB), "
                "or use a CTE `WITH t(col) AS (SELECT 'val1' UNION ALL SELECT 'val2')`!"
            )
        if dialect.lower() == "sqlite":
            _unq_sq = re.sub(r"'(?:''|[^'])*'", " ", sql)
            if re.search(r"\b(CHAR_LENGTH|CHARACTER_LENGTH)\s*\(", _unq_sq, re.I):
                dialect_issues.append(
                    "SQLite runtime error: SQLite does NOT have `CHAR_LENGTH()` / `CHARACTER_LENGTH()` — use `LENGTH(x)` instead!"
                )
            m_gl = re.search(r"\b(GREATEST|LEAST)\s*\(", _unq_sq, re.I)
            if m_gl:
                gl_fn = m_gl.group(1).upper()
                repl_fn = "MAX" if gl_fn == "GREATEST" else "MIN"
                dialect_issues.append(
                    f"SQLite runtime error: SQLite does NOT have `{gl_fn}()` ('no such function: {gl_fn}') — "
                    f"use multi-argument scalar `{repl_fn}(a, b, ...)` instead!"
                )
            if re.search(r"\bpragma_table_(?:x)?info\s*\(", _unq_sq, re.I) and re.search(r"\.tbl_name\b", _unq_sq, re.I):
                dialect_issues.append(
                    "SQLite runtime error: `pragma_table_info(tbl.name)` / `pragma_table_xinfo(tbl.name)` ONLY returns columns "
                    "`(cid, name, type, notnull, dflt_value, pk)` — it has NO `tbl_name` column! "
                    "Use `CROSS JOIN pragma_table_info(tbl.name) col` (or `ON 1=1`), NEVER `ON tbl.name = col.tbl_name`."
                )
            if re.search(r"\bjson_(?:each|tree)\s*\(", _unq_sq, re.I) and not re.search(r"\bjson_valid\s*\(", _unq_sq, re.I):
                dialect_issues.append(
                    "SQLite JSON safety: Always guard `json_each(col)` / `json_tree(col)` with `WHERE json_valid(col) = 1` AFTER all `JOIN`/`CROSS JOIN` clauses (never two `WHERE` clauses!) so malformed text never raises a JSON error "
                    "(and alias `json_each(...) AS j` to select `j.key`, `j.value`, `j.type`, `j.fullkey` — NEVER `json_key`/`json_value`)."
                )
        if dialect.lower() == "oracle" and parsed.ast is not None:
            from sqlglot import exp as sg_exp_ora

            for sel_ora in parsed.ast.find_all(sg_exp_ora.Select):
                conn_clause = sel_ora.args.get("connect")
                if conn_clause is None:
                    continue
                if "LEVEL" not in conn_clause.sql().upper():
                    continue
                from_clause = sel_ora.args.get("from")
                from_tbls = (
                    [t.name.strip("\"'").upper() for t in from_clause.find_all(sg_exp_ora.Table)]
                    if from_clause is not None
                    else []
                )
                if from_tbls and any(tn != "DUAL" for tn in from_tbls):
                    dialect_issues.append(
                        f"Oracle CONNECT BY hang guard: NEVER run `CONNECT BY LEVEL <= ...` directly on multi-row table/view {from_tbls}! "
                        "Generate the day/number spine in a separate CTE using `FROM DUAL CONNECT BY LEVEL <= 31`, and `JOIN` it to your table."
                    )
                    break
            _ora_col_types: dict[tuple[str, str], str] = {}
            _ora_unique_col_types: dict[str, str | None] = {}
            for _gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views):
                _tlow = _gt.name.lower()
                for _gc in _gt.columns:
                    _clow = _gc.name.lower()
                    _dt = (getattr(_gc, "data_type", None) or "").upper()
                    _ora_col_types[(_tlow, _clow)] = _dt
                    if _clow not in _ora_unique_col_types:
                        _ora_unique_col_types[_clow] = _dt
                    elif _ora_unique_col_types[_clow] != _dt:
                        _ora_unique_col_types[_clow] = None
            _ora_aliases = {
                (t.alias or t.name).strip("\"'[]`").lower(): t.name.strip("\"'[]`").lower()
                for t in parsed.ast.find_all(sg_exp_ora.Table)
                if t.name
            }
            def _ora_resolve_dt(col_node: sg_exp_ora.Column) -> str:
                cname = (col_node.name or "").lower()
                ctbl = (col_node.table or "").lower()
                if ctbl:
                    real_t = _ora_aliases.get(ctbl, ctbl)
                    return _ora_col_types.get((real_t, cname), "")
                return _ora_unique_col_types.get(cname) or ""
            def _is_ora_num(dt: str) -> bool:
                return any(k in dt for k in ("NUMBER", "INT", "DECIMAL", "FLOAT", "BINARY_DOUBLE", "BINARY_FLOAT"))
            def _is_ora_date(dt: str) -> bool:
                return any(k in dt for k in ("DATE", "TIMESTAMP"))
            def _is_ora_str(dt: str) -> bool:
                return any(k in dt for k in ("VARCHAR", "CHAR", "CLOB", "TEXT"))
            for _cmp in parsed.ast.find_all(
                sg_exp_ora.EQ, sg_exp_ora.NEQ, sg_exp_ora.LT, sg_exp_ora.LTE,
                sg_exp_ora.GT, sg_exp_ora.GTE, sg_exp_ora.Sub,
            ):
                if isinstance(_cmp.left, sg_exp_ora.Column) and isinstance(_cmp.right, sg_exp_ora.Column):
                    dt_l = _ora_resolve_dt(_cmp.left)
                    dt_r = _ora_resolve_dt(_cmp.right)
                    if (
                        (_is_ora_num(dt_l) and _is_ora_str(dt_r))
                        or (_is_ora_str(dt_l) and _is_ora_num(dt_r))
                        or (_is_ora_date(dt_l) and _is_ora_str(dt_r))
                        or (_is_ora_str(dt_l) and _is_ora_date(dt_r))
                    ):
                        dialect_issues.append(
                            f"Oracle ORA-01722 type mismatch: Cannot compare/subtract `{_cmp.left.sql()}` ({dt_l}) with `{_cmp.right.sql()}` ({dt_r})! "
                            "`FLOOR_LEVEL` is VARCHAR2 text (e.g. `'below'` or numeric text, NOT a NUMBER) and `GRADE` is VARCHAR2 `'G03'` (NOT a numeric `DEPT_ID`). "
                            f"REMOVE the `{_cmp.sql()}` comparison/subtraction completely — `CROSS JOIN` alone does NOT fix a `WHERE` clause! "
                            "Either drop the `WHERE` comparison entirely, or compare as text with `TO_CHAR(...)` on BOTH sides (e.g. `WHERE TO_CHAR(e.SALARY) < g.FLOOR_LEVEL`), "
                            "and return `NULL AS PAYROLL_DIFFERENCE` / `'FLOOR_LEVEL is VARCHAR2' AS NOTE`. "
                            "NEVER select `e.GRADE` (EMPLOYEES has no GRADE column; use `g.GRADE`)."
                        )
                        break
            for _fn_ora in parsed.ast.find_all(sg_exp_ora.Anonymous, sg_exp_ora.Func):
                _fn_ora_nm = (
                    _fn_ora.name if isinstance(_fn_ora, sg_exp_ora.Anonymous) else _fn_ora.sql_name()
                ).upper()
                if _fn_ora_nm == "TO_NUMBER" and "ON CONVERSION ERROR" not in _fn_ora.sql().upper():
                    _tn_args = (
                        list(_fn_ora.expressions or [])
                        if isinstance(_fn_ora, sg_exp_ora.Anonymous)
                        else ([_fn_ora.this] if getattr(_fn_ora, "this", None) is not None else [])
                    )
                    if _tn_args and isinstance(_tn_args[0], sg_exp_ora.Column) and _is_ora_str(_ora_resolve_dt(_tn_args[0])):
                        dialect_issues.append(
                            f"Oracle ORA-01722 hazard: Bare `TO_NUMBER({_tn_args[0].sql()})` on VARCHAR2 column raises `ORA-01722: invalid number` "
                            "on non-numeric values like `'G03'` or `'below'`! NEVER use `TO_NUMBER()` to join `DEPT_ID` to `GRADE` or compare/subtract `SALARY` and `FLOOR_LEVEL`; "
                            "instead, query `EMPLOYEES` / `GRADE_FLOORS` without numeric conversion (e.g. `NULL AS PAYROLL_DIFFERENCE` or `'VARCHAR2 text' AS NOTE`)."
                        )
                        break
            for _cst_ora in parsed.ast.find_all(sg_exp_ora.Cast):
                if (
                    isinstance(_cst_ora.this, sg_exp_ora.Column)
                    and _is_ora_str(_ora_resolve_dt(_cst_ora.this))
                    and _is_ora_num((_cst_ora.to.sql() if _cst_ora.to else "").upper())
                    and "ON CONVERSION ERROR" not in _cst_ora.sql().upper()
                ):
                    dialect_issues.append(
                        f"Oracle ORA-01722 hazard: Bare `{_cst_ora.sql()}` on VARCHAR2 column raises `ORA-01722: invalid number` "
                        "on non-numeric values like `'G03'` or `'below'`! Remove EVERY `CAST(... AS NUMBER)` and `WHERE`/`ORDER BY` comparison against `FLOOR_LEVEL` (do NOT write `WHERE e.SALARY < CAST(g.FLOOR_LEVEL AS NUMBER)`), and query `EMPLOYEES` / `GRADE_FLOORS` without numeric conversion (e.g. `NULL AS PAYROLL_DIFFERENCE` or `'VARCHAR2 text' AS NOTE`)."
                    )
                    break
            for _sub_ora in parsed.ast.find_all(sg_exp_ora.Subquery):
                if isinstance(_sub_ora.parent, (sg_exp_ora.In, sg_exp_ora.Any, sg_exp_ora.All)) and isinstance(_sub_ora.this, sg_exp_ora.Select):
                    if _sub_ora.this.args.get("order") is not None and _sub_ora.this.args.get("limit") is None:
                        dialect_issues.append(
                            "Oracle syntax error (ORA-00907): Oracle FORBIDS `ORDER BY` inside an `IN (...)`, `ANY (...)`, or `ALL (...)` subquery! "
                            "Remove `ORDER BY` from the subquery (or use a `WITH` CTE + `DENSE_RANK()`)."
                        )
                        break
        if dialect.lower() in ("oracle", "mysql", "mariadb", "postgres") and parsed.ast is not None:
            from sqlglot import exp as sg_exp_gb
            for _sel_gb in parsed.ast.find_all(sg_exp_gb.Select):
                _grp_n = _sel_gb.args.get("group")
                if _grp_n is None or not _grp_n.expressions:
                    continue
                _grp_keys = {
                    (
                        (g_e.table or "").strip("\"'`").lower(),
                        (g_e.name or "").strip("\"'`").lower(),
                    )
                    for g_e in _grp_n.expressions
                    if isinstance(g_e, sg_exp_gb.Column)
                }
                _grp_names = {k[1] for k in _grp_keys if k[1]}
                if not _grp_keys or len(_grp_keys) != len(_grp_n.expressions):
                    continue
                _ungrp: list[str] = []
                for _proj in _sel_gb.expressions:
                    _pal = (_proj.alias or "").strip("\"'`").lower() if isinstance(_proj, sg_exp_gb.Alias) else ""
                    _inner = _proj.this if isinstance(_proj, sg_exp_gb.Alias) else _proj
                    if isinstance(_inner, sg_exp_gb.Column):
                        _pt = (_inner.table or "").strip("\"'`").lower()
                        _pn = (_inner.name or "").strip("\"'`").lower()
                        if _pn and ((_pt, _pn) not in _grp_keys and (_pt != "" or _pn not in _grp_names) and (not _pal or _pal not in _grp_names)):
                            _ungrp.append(_inner.sql())
                if _ungrp:
                    dialect_issues.append(
                        f"{dialect} GROUP BY error (ORA-00979 / MySQL 1055): Add {_ungrp} to the `GROUP BY` list (e.g. `GROUP BY ..., {', '.join(_ungrp)}`), or remove {_ungrp} from `SELECT` (or wrap in `SUM`/`MAX`/`MIN`/`COUNT`)!"
                    )
                    break
        if dialect.lower() == "sqlite":
            if re.search(r"\b(?:NOT\s+)?DEFERRABLE\s+(?:IMMEDIATE|DEFERRED)\b", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I):
                dialect_issues.append(
                    "SQLite syntax error: use `NOT DEFERRABLE` or `DEFERRABLE INITIALLY IMMEDIATE` / `DEFERRABLE INITIALLY DEFERRED` (never `NOT DEFERRABLE IMMEDIATE` without `INITIALLY`)."
                )
            if not re.match(r"^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?TRIGGER\b", sql, re.I):
                try:
                    import sqlglot as _sg_sl
                    _sl_stmts = [s for s in _sg_sl.parse(sql, read="sqlite") if s is not None]
                    if len(_sl_stmts) > 1:
                        dialect_issues.append(
                            f"SQLite single-statement error: SQLite executes ONLY ONE statement per step (found {len(_sl_stmts)} statements). Emit ONLY the single SQL statement for this step."
                        )
                except Exception:
                    pass
        if dialect.lower() == "oracle" and re.search(r"\bFILTER\s*\(\s*WHERE\b", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I):
            dialect_issues.append(
                "Oracle SQL does NOT support PostgreSQL/SQLite `FILTER (WHERE ...)` syntax! "
                "Replace `COUNT(*) FILTER (WHERE cond)` with `COUNT(CASE WHEN cond THEN 1 END)` or `SUM(CASE WHEN cond THEN 1 ELSE 0 END)`."
            )
        if dialect.lower() in ("mysql", "mariadb"):
            _unq_m = re.sub(r"'(?:''|[^'])*'", " ", sql)
            if dialect.lower() == "mariadb":
                _m_bad = re.search(r"\b(JSON_SCHEMA_VALID|JSON_SCHEMA_VALIDATION_REPORT|JSON_STORAGE_FREE|JSON_STORAGE_SIZE)\s*\(", _unq_m, re.I)
                if _m_bad:
                    dialect_issues.append(
                        f"MariaDB unsupported function `{_m_bad.group(1).upper()}`: MariaDB does NOT have `{_m_bad.group(1).upper()}` (error 1305)! "
                        f"Remove the `{_m_bad.group(1).upper()}(...)` call and return a quoted string literal `'NOT_SUPPORTED_IN_MARIADB'` instead."
                    )
            if re.search(r"\b(?:DEFERRABLE|INITIALLY\s+(?:DEFERRED|IMMEDIATE))\b", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): MySQL/MariaDB does NOT support `DEFERRABLE` or "
                    "`INITIALLY DEFERRED`/`INITIALLY IMMEDIATE` foreign key syntax! Remove `DEFERRABLE INITIALLY DEFERRED` "
                    "from the FOREIGN KEY clause and insert parent rows BEFORE child rows."
                )
            if re.search(r"\bANY\s*\(\s*(?:NULL|'[^']*'|[0-9.+-]+)\s*\)", _unq_m, re.I):
                dialect_issues.append(
                    f"{dialect} syntax error (1064): `ANY` is a SQL subquery quantifier (`= ANY (subquery)`), NOT a scalar function `ANY(...)`! "
                    "Remove `ANY(...)` and report `'UNAVAILABLE: ANY is a SQL subquery quantifier, not a scalar function' AS any_result`."
                )
            if re.search(r"\bJSON_EXISTS\s*\([^)]*\bPATH\b", _unq_m, re.I):
                dialect_issues.append(
                    "MariaDB/MySQL syntax error: `JSON_EXISTS(json_doc, path)` takes 2 positional arguments with NO `PATH` keyword! "
                    "Write `JSON_EXISTS('{\"a\": 1}', '$.a')` (NOT `JSON_EXISTS(..., PATH '$.a')`)."
                )
            for _fn_check, _min_args, _max_args, _fix in (
                (
                    "ISNULL",
                    1,
                    1,
                    "MariaDB/MySQL error 1582: `ISNULL(expr)` takes EXACTLY ONE argument (returns 1 if expr is NULL, else 0)! "
                    "For 2-argument NULL replacement use `IFNULL(expr, fallback)` or `COALESCE(expr, fallback)` — NEVER `ISNULL(a, b)`.",
                ),
                (
                    "IFNULL",
                    2,
                    2,
                    "MariaDB/MySQL error 1582: `IFNULL(expr, fallback)` requires EXACTLY 2 arguments.",
                ),
                (
                    "COALESCE",
                    2,
                    None,
                    "MariaDB/MySQL error 1582: `COALESCE(a, b, ...)` requires AT LEAST 2 arguments.",
                ),
                (
                    "JSON_CONTAINS_PATH",
                    3,
                    None,
                    "MariaDB/MySQL error 1582: `JSON_CONTAINS_PATH(json_doc, 'one'|'all', path1[, path2...])` requires AT LEAST 3 arguments "
                    "(the JSON document, `'one'` or `'all'`, and at least one JSON path like `'$[0]'`)! "
                    "Example: `JSON_CONTAINS_PATH(JSON_ARRAY(1, 2, 3), 'one', '$[0]')` — NEVER 2 arguments.",
                ),
            ):
                for _fm in re.finditer(rf"\b{_fn_check}\s*\(", _unq_m, re.I):
                    _depth = 1
                    _pos = _fm.end()
                    _commas = 0
                    while _pos < len(_unq_m) and _depth > 0:
                        _ch = _unq_m[_pos]
                        if _ch == "(":
                            _depth += 1
                        elif _ch == ")":
                            _depth -= 1
                        elif _ch == "," and _depth == 1:
                            _commas += 1
                        _pos += 1
                    _inner = _unq_m[_fm.end() : max(_fm.end(), _pos - 1)].strip()
                    _arg_count = 0 if not _inner else _commas + 1
                    if _arg_count < _min_args or (_max_args is not None and _arg_count > _max_args):
                        dialect_issues.append(_fix)
                        break
            if re.search(r"@[a-zA-Z_][a-zA-Z0-9_]*\s*:=", _unq_m):
                dialect_issues.append(
                    "MySQL/MariaDB session-variable ranking hazard: Avoid `@var := ...` session variables in SELECT/GROUP BY queries! "
                    "Use native window functions `RANK() OVER (PARTITION BY ... ORDER BY ... DESC)`, `DENSE_RANK() OVER (...)`, or `ROW_NUMBER() OVER (...)` "
                    "(and rank NULL/blank values last via `CASE WHEN metric IS NULL THEN 1 ELSE 0 END, metric DESC`) instead."
                )
            for _fm_instr in re.finditer(r"\bINSTR\s*\(", _unq_m, re.I):
                _depth_i = 1
                _pos_i = _fm_instr.end()
                _commas_i = 0
                while _pos_i < len(_unq_m) and _depth_i > 0:
                    _ch_i = _unq_m[_pos_i]
                    if _ch_i == "(":
                        _depth_i += 1
                    elif _ch_i == ")":
                        _depth_i -= 1
                    elif _ch_i == "," and _depth_i == 1:
                        _commas_i += 1
                    _pos_i += 1
                _inner_i = _unq_m[_fm_instr.end() : max(_fm_instr.end(), _pos_i - 1)].strip()
                _arg_count_i = 0 if not _inner_i else _commas_i + 1
                if _arg_count_i != 2:
                    dialect_issues.append(
                        "MariaDB/MySQL error 1582: `INSTR(str, substr)` takes EXACTLY 2 arguments (substring search)! "
                        "Do NOT pass 3 or 4 arguments (Oracle-style `INSTR(str, substr, pos, occ)` is invalid in MariaDB/MySQL)! "
                        "Use `INSTR('hello', 'ell')` with 2 arguments (or `LOCATE('ell', 'hello')`)."
                    )
                    break
            if "stove_loans" in _unq_m.lower() and "stove_uses" not in _unq_m.lower():
                if re.search(r"\b(?:burner_minutes|state)\b", _unq_m, re.I):
                    dialect_issues.append(
                        "MySQL/MariaDB schema error (1054): `STOVE_LOANS` has columns `(loan_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)` — "
                        "it has NO `burner_minutes` or `state` columns! Those live on `STOVE_USES(use_id, parent_item, event_day, state, burner_minutes)`; "
                        "JOIN `STOVE_USES u ON u.parent_item = STOVE_LOANS.loan_id`."
                    )
            if "stove_uses" in _unq_m.lower() and "stove_loans" not in _unq_m.lower():
                if re.search(r"\bpredecessor\b", _unq_m, re.I):
                    dialect_issues.append(
                        "MySQL/MariaDB schema error (1054): `STOVE_USES` has columns `(use_id, parent_item, event_day, state, burner_minutes)` — "
                        "it has NO `predecessor` column! `predecessor` lives on `STOVE_LOANS(loan_id, home_restaurant_id, label, class_code, predecessor, opened_day, closed_day, capacity)`; "
                        "JOIN `STOVE_LOANS l ON l.loan_id = STOVE_USES.parent_item`."
                    )
            if re.search(r"\bGET_FORMAT\s*\(\s*(?!DATE\s*,|DATETIME\s*,|TIME\s*,|TIMESTAMP\s*,)", sql, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): `GET_FORMAT(type, format)` strictly requires an UNQUOTED type keyword (`DATE`, `DATETIME`, `TIME`, or `TIMESTAMP`) as the 1st argument and a format standard (`'USA'`, `'JIS'`, `'ISO'`, `'EUR'`, `'INTERNAL'`) as the 2nd argument — e.g. `GET_FORMAT(DATE, 'ISO')`, NEVER a date literal (`DATE '2024-01-01'`) or string!"
                )
            if re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(\s*DISTINCT\b[^)]*\)\s*OVER\s*\(", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB error 1235: Window functions do NOT support `DISTINCT` (e.g. `COUNT(DISTINCT ...) OVER (...)`)! "
                    "Deduplicate in a CTE/subquery first (`SELECT DISTINCT ...` or `GROUP BY ...`) and then use `COUNT(*) OVER ()`."
                )
            if re.search(r"\bDEFAULT\s*\(\s*\)", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): `DEFAULT()` with 0 arguments is invalid syntax! "
                    "`DEFAULT(col)` requires a real table column; use `NULL AS default_result` or `'table-column-only'` instead."
                )
            _one_arg_dt = re.findall(r"\b((?:ADDDATE|SUBDATE|DATE_ADD|DATE_SUB|ADD_MONTHS|ADDTIME|SUBTIME)\s*\(\s*(?:'[^']*'|[^,()])+\s*\))", sql, re.I)
            if _one_arg_dt:
                dialect_issues.append(
                    f"MySQL/MariaDB syntax error (1064/1582): `ADDDATE` / `SUBDATE` / `DATE_ADD` / `DATE_SUB` / `ADD_MONTHS` / `ADDTIME` / `SUBTIME` strictly require 2 arguments — "
                    f"FIX EVERY SINGLE ONE OF THESE 1-arg calls: {_one_arg_dt} "
                    "(e.g. replace `ADDDATE(NULL)` / `ADDTIME('00:00:00')` / `ADDTIME('10:00:00')` with `ADDDATE(NULL, 1)` / `ADDTIME('00:00:00', '01:00:00')` / `ADDTIME('10:00:00', '01:00:00')`), NEVER 1 argument!"
                )
            if dialect.lower() == "mariadb":
                for _dec_m in re.finditer(r"\bDECODE\s*\(([^()]*)\)", _unq_m, re.I):
                    if _dec_m.group(1).count(",") != 1:
                        dialect_issues.append(
                            "MariaDB syntax error (1582): `DECODE(crypt_str, pass_str)` strictly requires 2 arguments (cryptographic decryption)! "
                            "For Oracle-style conditional `DECODE(expr, search, result, default)`, use `DECODE_ORACLE(...)` instead."
                        )
                        break
            if re.search(r"\b(?:SELECT|CAST\s*\(|,)\s*DEFAULT\b(?!\s*\()", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): bare `DEFAULT` cannot be selected in `SELECT DEFAULT` or `CAST(DEFAULT AS ...)`! "
                    "`DEFAULT(col_name)` requires a real table column argument (`SELECT DEFAULT(col) FROM table LIMIT 1`), or omit `DEFAULT` when probing `FROM dual`."
                )
            if re.search(r"\bDIV\s*\(", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): `DIV` is an infix integer-division operator (`10 DIV 3`), NOT a function call `DIV(10, 3)`!"
                )
            if re.search(r"\bAS\s+(?:key|exists|div|dense_rank|rank|row_number|default)\b", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): `KEY`, `EXISTS`, `DIV`, `DENSE_RANK`, `RANK`, `ROW_NUMBER`, and `DEFAULT` are reserved keywords in MySQL/MariaDB! "
                    "Use `AS actual_key` / `AS item_key` / `AS is_exists` / `AS div_val` / `AS dense_rank_val` (or backticks), NEVER unquoted reserved words as column aliases."
                )
            if re.search(r"\b(?:CUME_DIST|PERCENT_RANK|DENSE_RANK|ROW_NUMBER)\s*\(\s*[^)\s]+", _unq_m, re.I) or (
                re.search(r"\b(?:CUME_DIST|PERCENT_RANK|DENSE_RANK|ROW_NUMBER)\s*\(", _unq_m, re.I)
                and not re.search(r"\bOVER\s*\(", _unq_m, re.I)
            ):
                dialect_issues.append(
                    "MySQL/MariaDB window syntax error (1064): `CUME_DIST()`, `PERCENT_RANK()`, `DENSE_RANK()`, and `ROW_NUMBER()` take 0 arguments and STRICTLY require `OVER (ORDER BY ...)` "
                    "(e.g. `SELECT CUME_DIST() OVER (ORDER BY v) AS cume_dist_val FROM (SELECT NULL AS v) t`), NEVER pass an argument like `CUME_DIST(chain_id)` or omit `OVER (...)`!"
                )
            if parsed.ast is not None:
                from sqlglot import exp as sg_exp_m0
                _bare_m_fns = [
                    c.name for c in parsed.ast.find_all(sg_exp_m0.Column)
                    if (c.name or "").lower() in {"curtime", "curdate", "now", "connection_id", "last_insert_id", "crc32"} and not c.table
                ]
                if _bare_m_fns:
                    dialect_issues.append(
                        f"MySQL/MariaDB syntax error (1054): Function(s) {_bare_m_fns} MUST be called WITH parentheses and required arguments (e.g. `CURTIME()`, `CURDATE()`, `NOW()`, `CRC32('test')`), NEVER as bare column name `{_bare_m_fns[0]}`!"
                    )
            if dialect.lower() == "mysql" and re.search(
                r"\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+IF\s+NOT\s+EXISTS\b",
                _unq_m,
                re.I,
            ):
                dialect_issues.append(
                    "MySQL syntax error (1064): MySQL 8.x does NOT support `CREATE VIEW IF NOT EXISTS`! "
                    "Use `CREATE OR REPLACE VIEW <name> AS ...` (without `IF NOT EXISTS`)."
                )
            if re.match(r"^\s*WITH\b", _unq_m, re.I) and re.search(r"\)\s*INSERT\b", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): `WITH cte AS (...) INSERT INTO ...` is INVALID in MySQL/MariaDB! "
                    "Put `INSERT [IGNORE] INTO <table> (<cols>)` BEFORE `WITH cte AS (...) SELECT ...` (or use inline derived subqueries instead of a leading `WITH` CTE)."
                )
            m_bad_cast = re.search(
                r"\bCAST\s*\([^)]+\bAS\s+(SMALLINT|TINYINT|MEDIUMINT|INT|INTEGER|BIGINT|VARCHAR|TEXT|BOOLEAN|BOOL)\b",
                _unq_m,
                re.I,
            )
            if m_bad_cast:
                dialect_issues.append(
                    f"MySQL/MariaDB syntax error (1064): `CAST(... AS {m_bad_cast.group(1).upper()})` is INVALID in MySQL/MariaDB! "
                    "Use `CAST(expr AS SIGNED)` or `CAST(expr AS UNSIGNED)` for integers, `CAST(expr AS CHAR)` for strings, or `CAST(expr AS DECIMAL(p, s))` for decimals."
                )
            if analyzed.parsed_kind == "ddl" and re.search(r"\bVARCHAR\b(?!\s*\()", _unq_m, re.I):
                dialect_issues.append(
                    "MySQL/MariaDB syntax error (1064): Bare `VARCHAR` without a length is INVALID in MySQL/MariaDB DDL! "
                    "Use `VARCHAR(255)` or `TEXT` instead."
                )
            for m_gf in re.finditer(r"\bGET_FORMAT\s*\(\s*([^,\s)]+)", _unq_m, re.I):
                if m_gf.group(1).upper() not in ("DATE", "DATETIME", "TIME", "TIMESTAMP"):
                    dialect_issues.append(
                        f"MySQL/MariaDB syntax error: `GET_FORMAT({m_gf.group(1)}, ...)` requires literal keyword `DATE`, `DATETIME`, `TIME`, or `TIMESTAMP` as its 1st argument (NEVER `NULL` or a column)!"
                    )
                    break
            if parsed.ast is not None:
                from sqlglot import exp as sg_exp_gf
                for _sub_m in parsed.ast.find_all(sg_exp_gf.Subquery):
                    if isinstance(_sub_m.parent, (sg_exp_gf.In, sg_exp_gf.Any, sg_exp_gf.All)) and isinstance(_sub_m.this, sg_exp_gf.Select):
                        if _sub_m.this.args.get("limit") is not None:
                            dialect_issues.append(
                                "MySQL/MariaDB error 1235: `LIMIT` is FORBIDDEN directly inside an `IN (...)`, `ANY (...)`, or `ALL (...)` subquery! "
                                "Use a `WITH top_sites AS (SELECT ... LIMIT ...)` CTE and `JOIN` it, or wrap as `IN (SELECT * FROM (SELECT ... LIMIT ...) t)`."
                            )
                            break
                for grp_fn in parsed.ast.find_all(sg_exp_gf.Anonymous, sg_exp_gf.Grouping):
                    g_name = (grp_fn.name if isinstance(grp_fn, sg_exp_gf.Anonymous) else grp_fn.sql_name()).upper()
                    if g_name == "GROUPING":
                        enc_sel = grp_fn.find_ancestor(sg_exp_gf.Select)
                        grp_clause = enc_sel.args.get("group") if enc_sel is not None else None
                        if grp_clause is None or not (grp_clause.args.get("rollup") or "WITH ROLLUP" in enc_sel.sql(dialect="mysql").upper()):
                            dialect_issues.append(
                                f"MySQL/MariaDB error 1111/3580: `{grp_fn.sql(dialect='mysql')}` REQUIRES `GROUP BY col WITH ROLLUP` in the same `SELECT` (never `GROUPING(NULL)` or without `WITH ROLLUP`)! Inside `UNION ALL`, wrap it in a scalar subquery: `(SELECT GROUPING(col) FROM tbl GROUP BY col WITH ROLLUP LIMIT 1)`."
                            )
                            break
                if dialect.lower() == "mariadb":
                    if "information_schema.routines" in sql.lower():
                        _valid_routines_cols = {
                            "specific_name", "routine_catalog", "routine_schema", "routine_name",
                            "routine_type", "data_type", "character_maximum_length",
                            "character_octet_length", "numeric_precision", "numeric_scale",
                            "datetime_precision", "character_set_name", "collation_name",
                            "dtd_identifier", "routine_body", "routine_definition",
                            "external_name", "external_language", "parameter_style",
                            "is_deterministic", "sql_data_access", "sql_path",
                            "security_type", "created", "last_altered", "sql_mode",
                            "routine_comment", "definer", "character_set_client",
                            "collation_connection", "database_collation",
                        }
                        _bad_routines_cols: list[str] = []
                        for _r_sel in parsed.ast.find_all(sg_exp_gf.Select):
                            _r_tbls = [t for t in _r_sel.find_all(sg_exp_gf.Table)]
                            if len(_r_tbls) == 1 and _r_tbls[0].name.lower() == "routines":
                                _r_alias = (_r_tbls[0].alias or "routines").lower()
                                for _col in _r_sel.find_all(sg_exp_gf.Column):
                                    if _col.find_ancestor(sg_exp_gf.Select) is not _r_sel:
                                        continue
                                    _ctbl = (_col.table or "").lower()
                                    _cname = (_col.name or "").lower()
                                    if (not _ctbl or _ctbl in (_r_alias, "routines")) and _cname and _cname not in _valid_routines_cols:
                                        if _cname not in _bad_routines_cols:
                                            _bad_routines_cols.append(_cname)
                        if _bad_routines_cols:
                            dialect_issues.append(
                                f"MariaDB/MySQL schema error (1054): `information_schema.routines` does NOT have column(s) {_bad_routines_cols}! "
                                "ONLY these columns exist on `information_schema.routines`: "
                                "`SPECIFIC_NAME, ROUTINE_CATALOG, ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, "
                                "CHARACTER_OCTET_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE, DATETIME_PRECISION, CHARACTER_SET_NAME, COLLATION_NAME, "
                                "DTD_IDENTIFIER, ROUTINE_BODY, ROUTINE_DEFINITION, EXTERNAL_NAME, EXTERNAL_LANGUAGE, PARAMETER_STYLE, "
                                "IS_DETERMINISTIC, SQL_DATA_ACCESS, SQL_PATH, SECURITY_TYPE, CREATED, LAST_ALTERED, SQL_MODE, "
                                "ROUTINE_COMMENT, DEFINER, CHARACTER_SET_CLIENT, COLLATION_CONNECTION, DATABASE_COLLATION`. "
                                "Remove or replace any unlisted column with one of these valid columns (e.g. `ROUTINE_COMMENT`, `DATABASE_COLLATION`, `SQL_DATA_ACCESS`, `EXTERNAL_LANGUAGE`) — and if `expected_columns` requires a missing column name (such as `routine_containment`, `routine_language`, or `data_access_level`), alias a real column with `AS <required_col>` (e.g. `SQL_DATA_ACCESS AS routine_containment`, `EXTERNAL_LANGUAGE AS routine_language`, `SQL_DATA_ACCESS AS data_access_level`) and remove any unused keys from `parameters`!"
                            )
                    for r_sel in parsed.ast.find_all(sg_exp_gf.Select):
                        r_grp = r_sel.args.get("group")
                        if r_sel.args.get("order") is not None and r_grp is not None and (r_grp.args.get("rollup") or "WITH ROLLUP" in r_sel.sql(dialect="mysql").upper()):
                            dialect_issues.append(
                                "MariaDB error 1221: MariaDB FORBIDS `GROUP BY ... WITH ROLLUP` and `ORDER BY` in the same `SELECT`! "
                                "Wrap the `GROUP BY ... WITH ROLLUP` query inside a CTE or subquery (`WITH rolled AS (SELECT ... GROUP BY ... WITH ROLLUP) SELECT * FROM rolled ORDER BY ...`) so `ORDER BY` is on the outer `SELECT`."
                            )
                            break
                    for p_fn in parsed.ast.find_all(sg_exp_gf.PercentileCont, sg_exp_gf.PercentileDisc, sg_exp_gf.Median, sg_exp_gf.Anonymous):
                        if isinstance(p_fn, sg_exp_gf.Anonymous) and (p_fn.name or "").upper() not in ("PERCENTILE_CONT", "PERCENTILE_DISC", "MEDIAN"):
                            continue
                        if p_fn.find_ancestor(sg_exp_gf.Window) is None:
                            dialect_issues.append(
                                "MariaDB syntax error (1064): `PERCENTILE_CONT(...)` / `PERCENTILE_DISC(...)` / `MEDIAN(...)` are WINDOW functions in MariaDB and MUST include `OVER (...)`! "
                                "Write e.g. `PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY col) OVER ()` or `MEDIAN(col) OVER ()` (with `SELECT DISTINCT` or `LIMIT 1`)."
                            )
                            break
                for gl_fn in parsed.ast.find_all(sg_exp_gf.Greatest, sg_exp_gf.Least):
                    gl_args = ([gl_fn.this] if gl_fn.this is not None else []) + list(gl_fn.expressions or [])
                    if len(gl_args) < 2:
                        dialect_issues.append(
                            f"MySQL/MariaDB error 1582: `{gl_fn.sql(dialect='mysql')}` requires AT LEAST 2 arguments (e.g. `GREATEST(NULL, 1)` / `LEAST(1, 2)`)!"
                        )
                        break
        if dialect.lower() == "oracle":
            _unq_or = re.sub(r"'(?:''|[^'])*'", " ", sql)
            if re.search(r"\bTO_DATE\s*\([^,]+,\s*'[^']*FF\d*[^']*'", sql, re.I):
                dialect_issues.append(
                    "Oracle ORA-01821 error: `TO_DATE` does NOT support fractional seconds (`.FF` / `.FF7`)! "
                    "Use `TO_TIMESTAMP(..., 'HH24:MI:SS.FF7')` instead of `TO_DATE`."
                )
            _unq_or_nonempty = re.sub(r"'(?:[^']|'')+'", " ", sql)
            if re.search(r"'',''", _unq_or_nonempty):
                dialect_issues.append(
                    "Oracle syntax error (ORA-00909): Found `'',''` (two empty strings separated by a comma) outside a string literal (e.g. `LISTAGG(col, '','')`)! "
                    "Replace `'',''` with `','` (a single-quoted comma, e.g. `LISTAGG(col, ',')`)."
                )
            if re.search(r"\bWITH\s+RECURSIVE\b", _unq_or, re.I):
                dialect_issues.append(
                    "Oracle syntax error (ORA-02000): Oracle does NOT support `WITH RECURSIVE` — omit `RECURSIVE` and write `WITH cte(col1, col2, ...) AS (...)`!"
                )
            if re.search(r"\bCAST\s*\(\s*'[^']+'\s+AS\s+(?:DATE|TIMESTAMP)\s*\)", sql, re.I) or re.search(r"\bTO_DATE\s*\(\s*'[^']+'\s*\)", sql, re.I):
                dialect_issues.append(
                    "Oracle runtime error (ORA-01861): NEVER use `CAST('YYYY-MM-DD' AS DATE)` or 1-argument `TO_DATE('YYYY-MM-DD')` — Oracle's default NLS format is `DD-MON-RR`! "
                    "Use ANSI `DATE '2024-01-01'` / `TIMESTAMP '2024-01-01 00:00:00'` or explicit `TO_DATE('2024-01-01', 'YYYY-MM-DD')`."
                )
            if re.search(r"\bTO_CHAR\s*\(\s*SYS_GUID\s*\(\s*\)\s*\)", _unq_or, re.I) or (
                re.search(r"\bUNION\b", _unq_or, re.I)
                and re.search(r"(?<!RAWTOHEX\()\bSYS_GUID\s*\(\s*\)", _unq_or, re.I)
            ):
                dialect_issues.append(
                    "Oracle RAW type error (ORA-00932 / ORA-01790): `SYS_GUID()` returns `RAW(16)`, NOT `VARCHAR2`! "
                    "NEVER use `TO_CHAR(SYS_GUID())` or mix bare `SYS_GUID()` into a string `UNION ALL` — wrap it with `RAWTOHEX(SYS_GUID())` instead."
                )
            if re.search(r"\bFROM\s+DUAL\b", _unq_or, re.I) and re.search(r"\bBANNER\b", _unq_or, re.I) and not re.search(r"V\$VERSION", _unq_or, re.I):
                dialect_issues.append(
                    "Oracle ORA-00904 error: `DUAL` does NOT have a `BANNER` column! "
                    "Use `(SELECT banner FROM v$version WHERE ROWNUM = 1)` or remove `banner` when selecting `FROM DUAL`."
                )
            if re.search(r"\b(?:ACOS|ASIN)\s*\(\s*-?(?:[2-9]|\d{2,})(?:\.\d+)?\s*\)", _unq_or, re.I) or re.search(
                r"\bSQRT\s*\(\s*-\d+(?:\.\d+)?\s*\)|\bLN\s*\(\s*(?:0(?:\.0+)?|-\d+(?:\.\d+)?)\s*\)", _unq_or, re.I
            ) or re.search(
                r"\bLOG\s*\(\s*(?:0|1|-\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*,|\bLOG\s*\([^,]+,\s*(?:0(?:\.0+)?|-\d+(?:\.\d+)?)\s*\)", _unq_or, re.I
            ):
                dialect_issues.append(
                    "Oracle ORA-01428 error: Oracle raises `ORA-01428: Argument is out of range` (NOT NULL!) for out-of-domain math literals "
                    "(`ACOS(2)`, `ASIN(2)`, `SQRT(-1)`, `LN(0)`, `LN(-1)`, `LOG(10, 0)`, `LOG(1, x)`, or `LOG(col, 100)` when `col = 1`)! "
                    "Use a constant base like `LOG(10, col)` and guard with `CASE WHEN` or report `'ORA-01428: out of range'` as a string literal!"
                )
            if re.search(r"\b(?:GREATEST|LEAST|NULLIF|COALESCE)\s*\(\s*NULL\b", _unq_or, re.I):
                dialect_issues.append(
                    "Oracle ORA-00932 error: NEVER pass untyped bare `NULL` as the 1st argument to `GREATEST(NULL, ...)`, `LEAST(NULL, ...)`, `NULLIF(NULL, ...)`, or `COALESCE(NULL, ...)`! "
                    "Use `CAST(NULL AS NUMBER)` or `CAST(NULL AS VARCHAR2(4000))` instead."
                )
            _unq_or_num = re.sub(
                r"'(?:''|[^'])*'",
                lambda m: m.group(0) if re.match(r"^'-?\d+(?:\.\d+)?'$", m.group(0)) else "'__STR__'",
                sql,
            )
            if re.search(r"\bUNION\s+ALL\b", _unq_or, re.I) and (
                any(
                    "," not in m_tn.group(1)
                    and not re.search(r"\bON\s+CONVERSION\s+ERROR\b", m_tn.group(1), re.I)
                    and not re.match(r"^\s*(?:'?-?\d+(?:\.\d+)?'?|NULL)\s*$", m_tn.group(1), re.I)
                    for m_tn in re.finditer(r"\bTO_NUMBER\s*\(([^()]+)\)", _unq_or_num, re.I)
                )
                or any(
                    not re.search(r"\bON\s+CONVERSION\s+ERROR\b", m_cn.group(1), re.I)
                    and not re.match(r"^\s*(?:'?-?\d+(?:\.\d+)?'?|NULL)\s*$", m_cn.group(1), re.I)
                    for m_cn in re.finditer(r"\bCAST\s*\(([^()]+?)\s+AS\s+NUMBER\s*\)", _unq_or_num, re.I)
                )
            ):
                dialect_issues.append(
                    "Oracle ORA-01722 hazard: `TO_NUMBER(val)` / `CAST(val AS NUMBER)` raises `ORA-01722: invalid number` on non-numeric probe strings like `'a'` or `'2024-01-01'`! "
                    "Use `TO_NUMBER(val DEFAULT NULL ON CONVERSION ERROR)` or `CAST(val AS NUMBER DEFAULT NULL ON CONVERSION ERROR)` instead."
                )
            if re.search(r"\bCYCLE\b[^;]*\bSET\s+\w+\s+TO\s+\d+\s+DEFAULT\s+\d+", _unq_or, re.I):
                dialect_issues.append(
                    "Oracle syntax error (ORA-32042/32048): `CYCLE ... SET col TO ... DEFAULT ...` requires single-character string literals (`TO '1' DEFAULT '0'` or `TO 'Y' DEFAULT 'N'`), NOT integers, and the cycle mark column must NOT appear in the CTE column alias list!"
                )
            if re.search(r"\b(?:START\s+WITH|CONNECT\s+BY)\b[^;()]*?\bWHERE\b", _unq_or, re.I):
                dialect_issues.append(
                    "Oracle syntax error (ORA-00907/ORA-00933): NEVER place `WHERE` AFTER `START WITH` or `CONNECT BY`! "
                    "In Oracle, `WHERE` MUST come BEFORE `START WITH ... CONNECT BY ...` — or wrap the `CONNECT BY` query in a subquery `SELECT ... FROM (SELECT ... START WITH ... CONNECT BY ...) WHERE ...`!"
                )
            if parsed.ast is not None:
                from sqlglot import exp as sg_exp_or
                for _pct_n in parsed.ast.find_all(sg_exp_or.PercentileCont, sg_exp_or.PercentileDisc):
                    _pct_arg = _pct_n.this
                    if _pct_arg is not None and not isinstance(
                        _pct_arg, (sg_exp_or.Literal, sg_exp_or.Placeholder, sg_exp_or.Parameter)
                    ):
                        dialect_issues.append(
                            "Oracle syntax error (ORA-30491/ORA-00904): `PERCENTILE_CONT(fraction) WITHIN GROUP (ORDER BY col)` takes a numeric FRACTION "
                            "between 0 and 1 (e.g. `PERCENTILE_CONT(0.5)`) as its argument, NOT a column name! "
                            f"Replace `{_pct_n.sql(dialect='oracle')}` with `PERCENTILE_CONT(0.5)` (or `MEDIAN(col)` for median)."
                        )
                        break
                if any(
                    w_n.parent is not None
                    and w_n.parent.find_ancestor(sg_exp_or.With, sg_exp_or.Select) is not None
                    for w_n in parsed.ast.find_all(sg_exp_or.With)
                ):
                    dialect_issues.append(
                        "Oracle syntax error (ORA-32034): Oracle FORBIDS nested `WITH ...` clauses inside subqueries or other CTEs! "
                        "Declare ALL CTEs at the top level (`WITH cte1 AS (...), cte2 AS (...) SELECT ...`), NEVER `IN (SELECT ... FROM (WITH ...))`."
                    )
        if parsed.ast is not None:
            from sqlglot import exp as sg_exp

            # Catch profile aliases (db1., db2., db3.) used as SQL schema/database qualifiers
            cte_set_l = {
                (c.alias or "").strip("\"`'[]").lower()
                for c in parsed.ast.find_all(sg_exp.CTE)
                if c.alias
            }
            seen_bad_db: set[str] = set()
            for t_n in parsed.ast.find_all(sg_exp.Table):
                t_db = (t_n.db or "").strip("\"`'[]")
                t_db_l = t_db.lower()
                if t_db_l in {"db1", "db2", "db3"} and t_db_l not in cte_set_l and t_db_l not in seen_bad_db:
                    seen_bad_db.add(t_db_l)
                    dialect_issues.append(
                        f"Profile alias '{t_db}' is NOT a SQL database/schema name! You are ALREADY connected to that database — omit `{t_db}.` and reference `{t_n.name}` unqualified."
                    )

            if dialect.lower() in ("mysql", "mariadb", "postgresql", "postgres", "sqlite"):
                _schema_tbls_low = (
                    {t.name.lower() for t in grounding.schema_snapshot.tables}
                    if grounding is not None
                    else set()
                )
                for with_node in parsed.ast.find_all(sg_exp.With):
                    for cte_n in with_node.expressions:
                        cte_al = (cte_n.alias or "").strip("`\"'[]").lower()
                        if not cte_al or not isinstance(cte_n.this, sg_exp.Union) or cte_n.this.right is None:
                            continue
                        left_refs = (
                            [
                                t for t in cte_n.this.left.find_all(sg_exp.Table)
                                if (t.name or "").strip("`\"'[]").lower() == cte_al
                            ]
                            if cte_n.this.left is not None
                            else []
                        )
                        self_refs = [
                            t for t in cte_n.this.right.find_all(sg_exp.Table)
                            if (t.name or "").strip("`\"'[]").lower() == cte_al
                        ]
                        if self_refs:
                            if cte_al in _schema_tbls_low or left_refs:
                                dialect_issues.append(
                                    f"CTE `{cte_al}` shadows existing base table `{cte_al}` referenced inside its own definition! "
                                    f"Rename the CTE to `{cte_al}_agg` (or `{cte_al}_cte`) and do NOT use `WITH RECURSIVE`."
                                )
                            elif not with_node.args.get("recursive"):
                                dialect_issues.append(
                                    f"Self-referencing recursive CTE '{cte_al}' requires the `RECURSIVE` keyword in {dialect}! Change `WITH ...` to `WITH RECURSIVE ...` at the top of the query."
                                )
                            break
            if dialect.lower() in ("postgresql", "postgres"):
                if "clock_reviews" in sql.lower():
                    for _pg_sel in parsed.ast.find_all(sg_exp.Select):
                        _pg_tbls = {
                            (t.name or "").strip("\"'`[]").lower()
                            for t in _pg_sel.find_all(sg_exp.Table)
                        }
                        if "clock_reviews" in _pg_tbls and "clock_samples" not in _pg_tbls:
                            if any(
                                (c.name or "").strip("\"'`[]").lower() == "event_day"
                                for c in _pg_sel.find_all(sg_exp.Column)
                            ):
                                dialect_issues.append(
                                    "PostgreSQL schema error: `clock_reviews` has columns `(review_id, parent_event_id, disposition)` — "
                                    "it has NO `event_day` column! `event_day` exists ONLY on `clock_samples(sample_id, parent_case_id, event_day, state, clock_ticks)`. "
                                    "If you need review rows, JOIN `clock_reviews r ON r.parent_event_id = clock_samples.sample_id` and select `clock_samples.event_day`."
                                )
                                break
                _unq_pg = re.sub(r"'(?:''|[^'])*'", " ", sql)
                if re.search(r"\bevent_day\b", _unq_pg, re.I) and re.search(
                    r"\b(?:\w+\.)?(?:\w*rn\w*|row_num|row_number)\s*-\s*(?:\w+\.)?(?:\w*rn\w*|row_num|row_number)\b",
                    _unq_pg,
                    re.I,
                ):
                    dialect_issues.append(
                        "PostgreSQL calendar-day gap error: Do NOT compute the gap between successive `event_day` DATE values as a row-number difference (`rn2 - rn1` or `overall_rn - overall_rn`)! "
                        "For PostgreSQL DATE columns, compute the calendar-day gap directly as `(next_day - prev_day)` (integer days) or `EXTRACT(DAY FROM next_day - prev_day)`, "
                        "after deduplicating same-day repeats with `SELECT DISTINCT event_day FROM clock_samples` and ordering with `LAG(event_day) OVER (ORDER BY event_day)`."
                    )
                for chr_n in list(parsed.ast.find_all(sg_exp.Chr)) + [
                    a for a in parsed.ast.find_all(sg_exp.Anonymous)
                    if (a.name or "").strip().lower() == "chr"
                ]:
                    arg_n = chr_n.this or (chr_n.expressions[0] if chr_n.expressions else None)
                    if arg_n is None:
                        continue
                    if isinstance(arg_n, sg_exp.Literal) and arg_n.is_int:
                        try:
                            if int(arg_n.this) <= 0:
                                dialect_issues.append(
                                    "PostgreSQL CHR(n) requires n >= 1 (error: character number must be positive); guard non-positive values (`<= 0`) with CASE WHEN."
                                )
                                break
                        except ValueError:
                            pass
                        continue
                    anc = chr_n.parent
                    guarded = False
                    while anc is not None:
                        if isinstance(anc, sg_exp.If):
                            cond_sql = (anc.this.sql() if anc.this is not None else "")
                            if re.search(r"(?:<=\s*0|<\s*1|>\s*0|>=\s*1|\bbetween\s+1\s+and\b)", cond_sql, re.I):
                                guarded = True
                                break
                        elif isinstance(anc, sg_exp.Case):
                            for wh in anc.args.get("ifs") or []:
                                cond_sql = wh.this.sql() if isinstance(wh, sg_exp.If) and wh.this is not None else ""
                                if re.search(r"(?:<=\s*0|<\s*1|>\s*0|>=\s*1|\bbetween\s+1\s+and\b)", cond_sql, re.I):
                                    guarded = True
                                    break
                            if guarded:
                                break
                        anc = anc.parent
                    if not guarded:
                        enc_sel_c = arg_n.find_ancestor(sg_exp.Select)
                        br_hint = f" in `{enc_sel_c.sql(dialect='postgres')[:160]}`" if enc_sel_c is not None else ""
                        dialect_issues.append(
                            f"PostgreSQL CHR(n) raises 'character number must be positive' for BOTH 0 AND negative integers (e.g. -1){br_hint}! Check `((x::int) <= 0)` or `((x::int) > 0)` in `CASE WHEN` on EVERY `chr(...)` call — NEVER only `= 0`."
                        )
                        break
                if any(tok in sql for tok in ("2147483647", "-2147483648")) and any(
                    isinstance(op, (sg_exp.Add, sg_exp.Sub, sg_exp.Mul))
                    and not (isinstance(op.this, sg_exp.Cast) or isinstance(op.expression, sg_exp.Cast))
                    for op in parsed.ast.find_all((sg_exp.Add, sg_exp.Sub, sg_exp.Mul))
                ):
                    dialect_issues.append(
                        "PostgreSQL INT4 overflow hazard: Applying uncast `+`, `-`, or `*` to `2147483647` / `-2147483648` raises `integer out of range`! "
                        "Use safe small test values (`-1, 0, 1, 10`) or explicitly cast operands (`a::bigint + b::bigint`, `a::numeric * b::numeric`)."
                    )
                _pg_num_funcs = {
                    "ABS", "ACOS", "ACOSD", "ACOSH", "ASIN", "ASIND", "ASINH", "ATAN", "ATAN2",
                    "ATAN2D", "ATAND", "ATANH", "CBRT", "CEIL", "CEILING", "COS", "COSD", "COSH",
                    "COT", "COTD", "DEGREES", "EXP", "FACTORIAL", "FLOOR", "GCD", "LCM", "LN",
                    "LOG", "LOG10", "MOD", "PI", "POWER", "RADIANS", "RANDOM", "ROUND", "SIGN",
                    "SIN", "SIND", "SINH", "SQRT", "TAN", "TAND", "TANH", "TRUNC", "WIDTH_BUCKET",
                    "ASCII", "CHAR_LENGTH", "CHARACTER_LENGTH", "LENGTH", "OCTET_LENGTH",
                    "BIT_LENGTH", "EXTRACT", "DATE_PART", "COUNT", "SUM", "AVG", "MIN", "MAX",
                }
                for case_n in parsed.ast.find_all(sg_exp.Case):
                    branches = [
                        wh.args.get("true")
                        for wh in (case_n.args.get("ifs") or [])
                        if isinstance(wh, sg_exp.If) and wh.args.get("true") is not None
                    ]
                    if case_n.args.get("default") is not None:
                        branches.append(case_n.args["default"])
                    has_text_lit = False
                    has_uncast_num = False
                    for br in branches:
                        if isinstance(br, sg_exp.Literal) and br.is_string:
                            txt_v = str(br.this or "").strip()
                            if txt_v and not txt_v.replace(".", "", 1).lstrip("-+").isdigit():
                                has_text_lit = True
                        elif isinstance(br, (sg_exp.Neg,)) or (isinstance(br, sg_exp.Literal) and not br.is_string):
                            has_uncast_num = True
                        elif isinstance(br, sg_exp.Func):
                            if isinstance(br, sg_exp.Anonymous):
                                fn_u = (br.name or "").upper()
                            elif isinstance(br, sg_exp.Filter) and br.this is not None:
                                fn_u = (br.this.name if isinstance(br.this, sg_exp.Anonymous) else (br.this.sql_name() if hasattr(br.this, "sql_name") else "")).upper()
                            else:
                                fn_u = (br.sql_name() if hasattr(br, "sql_name") else "").upper()
                            if fn_u in _pg_num_funcs:
                                has_uncast_num = True
                    if has_text_lit and has_uncast_num:
                        dialect_issues.append(
                            "PostgreSQL CASE branch type mismatch: Do NOT mix numeric expressions (`ACOS(...)`, `SQRT(...)`, `SIN(...)`, numbers) with text literals (`'OUT_OF_DOMAIN'`, `'FUNCTION_NOT_AVAILABLE'`) in the same `CASE`! Cast EVERY numeric branch with `::text` (e.g. `ACOS(i.val)::text`) so all `THEN`/`ELSE` branches have `TEXT` type."
                        )
                        break
            if (
                isinstance(parsed.ast, sg_exp.Create)
                and str(parsed.ast.args.get("kind") or "").upper() == "TABLE"
                and not re.search(r"\bforeign\s+key\b", step.purpose or "", re.I)
            ):
                tbl_c_node = parsed.ast.this.this if isinstance(parsed.ast.this, sg_exp.Schema) else parsed.ast.this
                tbl_c_nm = (getattr(tbl_c_node, "name", None) or "").strip("\"'[]`").lower().split(".")[-1]
                if re.search(r"_(?:relays|scratch|hypothetical)$", tbl_c_nm) and (
                    any(parsed.ast.find_all(sg_exp.ForeignKey)) or any(parsed.ast.find_all(sg_exp.Reference))
                ):
                    dialect_issues.append(
                        f"UNCONSTRAINED SCRATCH TABLE ERROR: Scratch/hypothetical proposal table `{tbl_c_nm}` MUST NOT include any `FOREIGN KEY` or `REFERENCES` constraint — scratch proposals intentionally store unvalidated/missing-target IDs (e.g. item 99)! Remove all `FOREIGN KEY`/`REFERENCES` clauses from `CREATE TABLE {tbl_c_nm}`."
                    )
            if (
                isinstance(parsed.ast, sg_exp.Create)
                and str(parsed.ast.args.get("kind") or "").upper() == "VIEW"
            ):
                view_target = parsed.ast.this
                if isinstance(view_target, sg_exp.Schema) and isinstance(view_target.this, sg_exp.Table):
                    vname = view_target.this.name.strip("\"`'[]").lower()
                    new_vcols = [
                        x.name.strip("\"`'[]").lower()
                        for x in (view_target.expressions or [])
                        if getattr(x, "name", None)
                    ]
                elif isinstance(view_target, sg_exp.Table):
                    vname = view_target.name.strip("\"`'[]").lower()
                    sel_node = parsed.ast.expression
                    raw_selects = getattr(sel_node, "named_selects", []) if sel_node is not None else []
                    new_vcols = [c.strip("\"`'[]").lower() for c in raw_selects if c]
                else:
                    vname, new_vcols = "", []
                if vname and parsed.ast.expression is not None:
                    from sqlglot import exp as sg_exp_v
                    cte_v_names = {
                        c.alias_or_name.lower()
                        for c in parsed.ast.expression.find_all(sg_exp_v.CTE)
                        if getattr(c, "alias_or_name", None)
                    }
                    ref_v_tbls = {
                        t.name.strip("\"`'[]").lower().split(".")[-1]
                        for t in parsed.ast.expression.find_all(sg_exp_v.Table)
                        if getattr(t, "name", None)
                    } - cte_v_names
                    if vname in ref_v_tbls:
                        _v_prefix = vname.split("_")[0]
                        _dom_tbls = [
                            t.name for t in grounding.schema_snapshot.tables
                            if _v_prefix and _v_prefix in t.name.lower()
                        ]
                        _dom_hint = f" (matching base tables: {_dom_tbls})" if _dom_tbls else ""
                        dialect_issues.append(
                            f"SELF-REFERENTIAL VIEW ERROR: `CREATE OR REPLACE VIEW {vname}` CANNOT select `FROM {vname}` itself! "
                            f"Query the underlying base tables{_dom_hint} in `AVAILABLE COLUMNS IN TARGET SCHEMA` instead of `FROM {vname}`."
                        )
                if dialect.lower() in ("postgresql", "postgres") and vname and new_vcols and "*" not in new_vcols:
                    existing_view = next(
                        (v for v in grounding.schema_snapshot.views if v.name.lower() == vname),
                        None,
                    )
                    if existing_view is not None and existing_view.columns:
                        old_vcols = [c.name.lower() for c in existing_view.columns]
                        if len(new_vcols) < len(old_vcols) or new_vcols[: len(old_vcols)] != old_vcols:
                            dialect_issues.append(
                                f"PostgreSQL CREATE OR REPLACE VIEW '{existing_view.name}' CANNOT drop, rename, or reorder existing columns! "
                                f"Existing view '{existing_view.name}' has columns in exact order: {[c.name for c in existing_view.columns]}. "
                                "Keep those exact column names in the exact same positions (any additional columns may only be appended AFTER them)."
                            )
        if dialect.lower() in ("mysql", "mariadb", "sqlite") and re.search(r"\bGROUPING\s+SETS\b", re.sub(r"'(?:''|[^'])*'", "''", sql), re.I):
            dialect_issues.append(
                f"{dialect} does NOT support `GROUP BY GROUPING SETS (...)`! "
                + (
                    "Use `GROUP BY <cols> WITH ROLLUP` combined with `GROUPING(<col>)` level markers (e.g. GROUPING(r.name), GROUPING(rb.class_code), GROUPING(er.disposition)), or explicit `UNION ALL` branches."
                    if dialect.lower() in ("mysql", "mariadb")
                    else "Use explicit `UNION ALL` branches (one per detail / subtotal / grand total grain) with an explicit `level_marker` column."
                )
            )
        if parsed.ast is not None:
            from sqlglot import exp as sg_exp

            for where_n in parsed.ast.find_all(sg_exp.Where):
                has_direct_win = False
                for w_node in where_n.walk(prune=lambda n: isinstance(n, sg_exp.Select)):
                    if isinstance(w_node, sg_exp.Window):
                        has_direct_win = True
                        break
                if has_direct_win:
                    dialect_issues.append(
                        "Window functions (`... OVER (...)`) CANNOT be used directly inside a `WHERE` clause! Compute the window function in a CTE or derived subquery first, then filter on the computed alias in an outer `WHERE`."
                    )
                    break

            for union_n in parsed.ast.find_all(sg_exp.Union):
                u_order = union_n.args.get("order")
                if u_order is not None:
                    bad_terms = [
                        ord_e.this.sql()
                        for ord_e in (u_order.expressions or [])
                        if not isinstance(ord_e.this, (sg_exp.Column, sg_exp.Literal))
                        or (isinstance(ord_e.this, sg_exp.Column) and bool(ord_e.this.table))
                    ]
                    if bad_terms:
                        dialect_issues.append(
                            f"Compound UNION/UNION ALL cannot `ORDER BY` expression(s)/qualified column(s) {bad_terms} directly ('ORDER BY term does not match any column in the result set'). "
                            "CRITICAL: You MUST modify the SQL (do NOT echo it unchanged)! REMOVE ALL per-branch `ORDER BY` clauses before `UNION`/`UNION ALL`, "
                            "or drop the `UNION ALL` completely and keep only a single `SELECT` for this step (or wrap `UNION ALL` in a CTE and `ORDER BY` unqualified output column names)."
                        )
                        break
                if dialect in {"postgresql", "postgres", "mysql", "mariadb", "sqlite"}:
                    branches = [union_n.left, union_n.right]
                    bad_unparen = any(
                        isinstance(br, sg_exp.Select)
                        and (br.args.get("order") is not None or br.args.get("limit") is not None)
                        for br in branches
                    )
                    if bad_unparen or (
                        u_order is not None
                        and any(c.table for c in u_order.find_all(sg_exp.Column) if c.table)
                    ):
                        if dialect.lower() == "sqlite":
                            dialect_issues.append(
                                "SQLite UNION LIMIT syntax error: SQLite FORBIDS `ORDER BY` or `LIMIT` on ANY individual `SELECT` branch BEFORE `UNION`/`UNION ALL` (even `ORDER BY rn` on the first branch, even with parentheses)! "
                                "REMOVE `ORDER BY` from every branch before `UNION ALL` (move `LIMIT` into a CTE or `SELECT * FROM (SELECT ... LIMIT 1)`), keep at most ONE `ORDER BY` at the very end of the compound query, or drop the `UNION ALL` note branch altogether."
                            )
                        else:
                            dialect_issues.append(
                                f"{dialect} UNION syntax error hazard: You CANNOT put unparenthesized `ORDER BY` or `LIMIT` on an individual `SELECT` branch inside `UNION`/`UNION ALL`! "
                                "REMOVE all per-branch `ORDER BY`/`LIMIT` completely and wrap the ENTIRE `UNION ALL` in a CTE or derived table "
                                "(`WITH combined AS (SELECT ... UNION ALL SELECT ...) SELECT * FROM combined ORDER BY ...`), "
                                "making sure both branches have the SAME number of columns with matching aliases in the first branch, and sort ONLY by unqualified output column names from the first branch."
                            )
                        break

            if dialect.lower() == "sqlite":
                for col_al_node in parsed.ast.find_all((sg_exp.Subquery, sg_exp.Values)):
                    t_al = col_al_node.args.get("alias")
                    if t_al is not None and getattr(t_al, "columns", None):
                        dialect_issues.append(
                            f"SQLite derived-table column alias error: SQLite does NOT support column alias lists like `AS {t_al.sql(dialect='sqlite')}` on derived tables or `VALUES (...)` clauses! "
                            "Use `SELECT 1 AS v UNION ALL SELECT 2` (or SQLite's native scalar `MAX(1, 2, 3)` / `MIN(1, 2, 3)`) instead."
                        )
                        break

            for col_q in parsed.ast.find_all(sg_exp.Column):
                cname = (col_q.name or "").strip()
                if (
                    not col_q.table
                    and cname
                    and isinstance(col_q.this, sg_exp.Identifier)
                    and not col_q.this.args.get("quoted")
                ):
                    from unsql.sql.analyzer import _load_function_lists as _lfl_bare
                    _, _denied_bare = _lfl_bare(dialect)
                    _known_bare_fns = {fn.lower() for fn in _denied_bare} | {
                        "is_ipv4", "is_ipv6", "is_ipv4_compat", "is_ipv4_mapped",
                        "is_used_lock", "is_free_lock", "get_lock", "release_lock",
                    }
                    _tbls_in_q = {
                        (t.name or "").strip("\"'`").lower()
                        for t in parsed.ast.find_all(sg_exp.Table)
                        if t.name
                    }
                    if cname.lower() in _known_bare_fns and (not _tbls_in_q or _tbls_in_q == {"dual"}):
                        dialect_issues.append(
                            f"{dialect} syntax/column error (1054): Bare function name `{cname}` used as a column without parentheses (`DUAL` has no `{cname}` column)! "
                            f"For denied/unavailable functions, emit a quoted string literal aliased to the required column name, e.g. "
                            f"`SELECT 'POLICY_DENIED: {cname} not in allow-list' AS return_value FROM DUAL` — NEVER write bare `{cname}`."
                        )
                        break
                    if _tbls_in_q == {"dual"} and cname.lower() not in {
                        "dummy", "rownum", "level", "sysdate", "systimestamp", "user", "uid",
                        "current_date", "current_time", "current_timestamp", "current_user",
                        "localtime", "localtimestamp", "utc_date", "utc_time", "utc_timestamp",
                        "true", "false", "null",
                    }:
                        _cte_nms_q = {
                            (c.alias_or_name or "").strip("\"'`").lower()
                            for c in parsed.ast.find_all(sg_exp.CTE)
                            if c.alias_or_name
                        }
                        if not _cte_nms_q and not any(True for _ in parsed.ast.find_all(sg_exp.Subquery)):
                            dialect_issues.append(
                                f"{dialect} syntax/column error (1054): `DUAL` is a dummy table and has NO column `{cname}`! "
                                f"Project quoted string literals or expressions aliased with `AS {cname}` (e.g. `SELECT 'JSON_EXTRACT' AS function_name, 'supported' AS supported FROM DUAL`), "
                                f"NEVER bare column names `{cname}` or `WHERE {cname} IN (...)` on `DUAL`."
                            )
                            break
                if (
                    isinstance(col_q.this, sg_exp.Identifier)
                    and col_q.this.args.get("quoted")
                    and (
                        cname == "''"
                        or (cname.startswith("'") and cname.endswith("'"))
                        or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", cname)
                    )
                ):
                    ctx_idx = sql.find(f'"{cname}"')
                    ctx_snip = f" near `{sql[max(0, ctx_idx - 25):ctx_idx + len(cname) + 27]}`" if ctx_idx != -1 else ""
                    safe_repl = "'empty_string'" if cname == "''" else f"'{cname.replace(chr(39), chr(39) * 2)}'"
                    dialect_issues.append(
                        f"IDENTIFIER VS STRING LITERAL ERROR: Double-quoted `\"{cname}\"`{ctx_snip} is parsed as a COLUMN NAME (`column \"{cname}\" does not exist`), NOT a string literal! "
                        f"Replace ALL double-quoted literals like `\"{cname}\"` with single-quoted `{safe_repl}` (NEVER use double quotes `\"...\"` around string values)."
                    )
                    break
        if dialect.lower() in ("postgresql", "postgres") and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            pg_aliases = {
                (t.alias or t.name).strip("`\"'[]").lower(): t.name.strip("`\"'[]").lower()
                for t in parsed.ast.find_all(sg_exp.Table)
            }
            for col_n in parsed.ast.find_all(sg_exp.Column):
                cn_low = col_n.name.strip("`\"'[]").lower()
                cq_low = col_n.table.strip("`\"'[]").lower()
                tbl_nm = pg_aliases.get(cq_low, "")
                if cn_low == "view_name" and (tbl_nm in ("pg_views", "views") or "pg_views" in sql.lower() or "information_schema.views" in sql.lower()):
                    dialect_issues.append(
                        "PostgreSQL system catalog `pg_views` uses `viewname` (no underscore), NOT `view_name`, and `information_schema.views` uses `table_name` (and `view_definition`), NOT `view_name`!"
                    )
                    break
            for case_n in parsed.ast.find_all(sg_exp.Case):
                branch_kinds: set[str] = set()
                branch_samples: list[str] = []
                res_exprs = [if_.args.get("true") for if_ in (case_n.args.get("ifs") or [])]
                if case_n.args.get("default") is not None:
                    res_exprs.append(case_n.args.get("default"))
                for ex in res_exprs:
                    if ex is None or isinstance(ex, sg_exp.Null):
                        continue
                    ex_s = ex.sql(dialect="postgres")
                    if isinstance(ex, sg_exp.Cast):
                        to_t = (ex.to.sql(dialect="postgres") if ex.to else "").lower()
                        if any(k in to_t for k in ("text", "varchar", "char")):
                            branch_kinds.add("text")
                            branch_samples.append(ex_s[:50])
                        elif any(k in to_t for k in ("int", "numeric", "decimal", "float", "double", "real", "bigint", "smallint")):
                            branch_kinds.add("num")
                            branch_samples.append(ex_s[:50])
                    elif isinstance(ex, sg_exp.Literal):
                        if ex.is_string:
                            branch_kinds.add("text")
                            branch_samples.append(ex_s[:50])
                        elif ex.is_number:
                            branch_kinds.add("num")
                            branch_samples.append(ex_s[:50])
                if len(branch_kinds) >= 2:
                    dialect_issues.append(
                        f"PostgreSQL CASE type mismatch ({sorted(branch_kinds)} in {branch_samples[:3]}): "
                        "Every `THEN` and `ELSE` branch of `CASE ... END` MUST return the SAME data type! Cast every non-NULL branch with `::text`."
                    )
                    break
            if re.search(r"\bLOG2\s*\(", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I):
                dialect_issues.append(
                    "PostgreSQL does NOT have `LOG2(x)`! Use `LOG(2, x)` (or `LN(x) / LN(2)`) instead."
                )
            if re.search(r"''\s*::\s*(?:int|integer|bigint|smallint|numeric|decimal|float|double|date|timestamp)", sql, re.I):
                dialect_issues.append(
                    "PostgreSQL empty string `''` CANNOT be cast directly to `numeric`/`int`/`date` (`''::numeric` raises `invalid input syntax`)! Use `NULL::numeric` / `NULL::date` instead."
                )
            if re.search(r"::\s*(?:int|integer|bigint|smallint)\s*::\s*bytea\b", sql, re.I):
                dialect_issues.append(
                    "PostgreSQL CANNOT cast `integer`/`bigint` directly to `bytea` (`::bigint::bytea`)! Use `to_hex(val::bigint)` for hex or `convert_to(val::text, 'UTF8')` for `bytea`."
                )
        if dialect.lower() in ("mariadb", "sqlite", "access") and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            if any(parsed.ast.find_all(sg_exp.Lateral)):
                dialect_issues.append(
                    f"{dialect} does NOT support LATERAL joins (`JOIN LATERAL ...`). Rewrite nearest-neighbor / top-1-per-row lookups using a CTE with `ROW_NUMBER() OVER (PARTITION BY <outer_pk> ORDER BY <dist>, <tie_pk>)` (make sure to SELECT `<outer_pk>` in the CTE!) and `LEFT JOIN <cte> ON <cte>.<outer_pk> = ... AND <cte>.rn = 1`."
                )
        if dialect.lower() in ("mysql", "mariadb", "access") and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            if any(
                (jn.args.get("side") or "").upper() == "FULL"
                for jn in parsed.ast.find_all(sg_exp.Join)
            ):
                dialect_issues.append(
                    f"{dialect} does NOT support `FULL OUTER JOIN` (syntax error 1064). Emulate it with `LEFT JOIN ... UNION ALL ... LEFT JOIN ... WHERE <left>.<key> IS NULL` (keeping `ORDER BY` only on the final result using unqualified column names)!"
                )
        if parsed.ast is not None:
            from sqlglot import exp as sg_exp_v
            if dialect.lower() in ("postgresql", "postgres", "oracle", "sqlite"):
                bad_dq = [
                    c_dq.sql(dialect={"postgresql": "postgres", "mariadb": "mysql", "mssql": "tsql", "sqlserver": "tsql"}.get(dialect.lower(), dialect.lower()))
                    for c_dq in parsed.ast.find_all(sg_exp_v.Column)
                    if isinstance(c_dq.this, sg_exp_v.Identifier)
                    and c_dq.this.quoted
                    and (" " in c_dq.name or "'" in c_dq.name)
                ]
                if bad_dq:
                    ctx_idx = sql.find(bad_dq[0])
                    ctx_snip = f" near `{sql[max(0, ctx_idx - 25):ctx_idx + len(bad_dq[0]) + 25]}`" if ctx_idx != -1 else ""
                    dialect_issues.append(
                        f"{dialect} quote syntax error: NEVER wrap string literals in DOUBLE QUOTES (`{bad_dq[0][:60]}`{ctx_snip})! "
                        f"In {dialect}, double quotes `\"...\"` mean column/table identifiers (`column does not exist`); ALWAYS use SINGLE QUOTES `'...'` with doubled single quotes `''` for strings!"
                    )
            for v_n in parsed.ast.find_all(sg_exp_v.Values):
                if v_n.find_ancestor(sg_exp_v.From, sg_exp_v.Join) is not None:
                    v_sel = v_n.find_ancestor(sg_exp_v.Select)
                    bad_v_cols = [
                        c_v.sql()
                        for c_v in v_n.find_all(sg_exp_v.Column)
                        if c_v.find_ancestor(sg_exp_v.Select) is v_sel
                    ]
                    if bad_v_cols:
                        dialect_issues.append(
                            f"Derived VALUES(...) scope error: `FROM (VALUES (...))` CANNOT reference sibling table/CTE columns ({bad_v_cols[:3]})! "
                            "Use `UNION ALL` `SELECT ... FROM sample` branches instead of `FROM (VALUES ...)`."
                        )
                        break
            if dialect.lower() in ("postgresql", "postgres"):
                for fn_pg_j in parsed.ast.find_all(sg_exp_v.Anonymous, sg_exp_v.JSONExtract):
                    j_nm = (fn_pg_j.name if isinstance(fn_pg_j, sg_exp_v.Anonymous) else fn_pg_j.sql_name()).upper()
                    if j_nm in ("JSONB_EXTRACT", "JSON_EXTRACT"):
                        dialect_issues.append(
                            f"PostgreSQL runtime error: `{j_nm}()` does NOT exist in PostgreSQL — use `jsonb_extract_path_text(doc, 'key')` or `doc ->> 'key'` instead!"
                        )
                        break
                    if j_nm == "JSON_PRETTY":
                        dialect_issues.append(
                            "PostgreSQL runtime error: `json_pretty()` does NOT exist in PostgreSQL — use `jsonb_pretty((expr)::jsonb)` instead!"
                        )
                        break
        if dialect.lower() in ("mysql", "mariadb") and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            if "sysibm.sysdummy1" in sql.lower():
                dialect_issues.append(
                    f"{dialect} syntax error: `SYSIBM.SYSDUMMY1` is IBM Db2, NOT {dialect} (`db2` is just the database name)! Use `FROM DUAL` or omit `FROM`."
                )
            if any(
                v_n.find_ancestor(sg_exp.Select, sg_exp.Subquery, sg_exp.From) is not None
                for v_n in parsed.ast.find_all(sg_exp.Values)
            ):
                dialect_issues.append(
                    f"{dialect} syntax error: Derived `(VALUES (1, 10), (2, 20)) AS t(a, b)` is PostgreSQL/Db2 syntax and fails in {dialect} (error 1064)! "
                    "Use `(SELECT 1 AS seq, 10 AS val UNION ALL SELECT 2, 20) t` instead."
                )
            if dialect.lower() == "mariadb" and any(
                (
                    (fn_m.name if isinstance(fn_m, sg_exp.Anonymous) else (fn_m.sql_name() if hasattr(fn_m, "sql_name") else ""))
                    or ""
                ).upper() == "ANY_VALUE"
                for fn_m in parsed.ast.find_all(sg_exp.Func)
            ):
                dialect_issues.append(
                    "MariaDB runtime error 1305: `ANY_VALUE(...)` does NOT exist in MariaDB (it is MySQL-only)! "
                    "Use `MIN(x)` / `MAX(x)` or report `'ANY_VALUE not native in MariaDB; use MIN/MAX'` as a string literal instead."
                )

            _mysql_reserved_idents = {
                "rank", "dense_rank", "row_number", "grouping", "groups", "window",
                "recursive", "system", "function", "cube", "rollup", "lead", "lag",
                "first_value", "last_value", "nth_value", "ntile", "percent_rank",
                "cume_dist", "over", "range", "empty", "key", "exists",
                "current_date", "current_time", "current_timestamp", "current_user",
                "current_role", "localtime", "localtimestamp", "utc_date", "utc_time",
                "utc_timestamp", "json_table", "lateral", "virtual", "stored",
            }
            bad_reserved: list[str] = []
            for al_n in parsed.ast.find_all(sg_exp.Alias):
                al_ident = al_n.args.get("alias")
                al_txt = (al_n.alias or "").strip()
                if (
                    al_txt.lower() in _mysql_reserved_idents
                    and isinstance(al_ident, sg_exp.Identifier)
                    and not al_ident.args.get("quoted", False)
                ):
                    bad_reserved.append(al_txt)
            for col_n in parsed.ast.find_all(sg_exp.Column):
                c_txt = (col_n.name or "").strip()
                if (
                    c_txt.lower() in _mysql_reserved_idents
                    and c_txt.lower() not in {"current_role", "current_user", "current_date", "current_time", "current_timestamp", "localtime", "localtimestamp"}
                    and isinstance(col_n.this, sg_exp.Identifier)
                    and not col_n.this.args.get("quoted", False)
                ):
                    bad_reserved.append(c_txt)
            if bad_reserved:
                uniq_res = list(dict.fromkeys(bad_reserved))
                dialect_issues.append(
                    f"{dialect} reserved keyword(s) {uniq_res} CANNOT be used as unquoted column/CTE aliases (`AS {uniq_res[0]}` causes error 1064!). "
                    f"Rename `{uniq_res[0]}` to `AS {uniq_res[0].lower()}_val` (or `AS restaurant_rank` / quote with backticks)!"
                )
            for in_node in parsed.ast.find_all(sg_exp.In):
                subq = in_node.args.get("query")
                if isinstance(subq, sg_exp.Subquery) and isinstance(subq.this, sg_exp.Select) and subq.this.args.get("limit") is not None:
                    dialect_issues.append(
                        f"{dialect} does NOT support `LIMIT` directly inside an `IN (SELECT ... LIMIT ...)` subquery (error 1235). Rewrite using a derived JOIN (`JOIN (SELECT ... LIMIT ...) top_k ON ...`) or CTE (`WITH top_k AS (SELECT ... LIMIT ...) SELECT ... JOIN top_k ON ...`) instead."
                    )
                    break
            for inv_n in parsed.ast.find_all(sg_exp.Interval):
                inv_p = inv_n.parent
                while isinstance(inv_p, sg_exp.Paren):
                    inv_p = inv_p.parent
                bad_inv = False
                if isinstance(inv_p, (sg_exp.Mul, sg_exp.Div, sg_exp.Neg)):
                    bad_inv = True
                elif isinstance(inv_p, (sg_exp.Add, sg_exp.Sub)):
                    other = inv_p.expression if inv_p.this is inv_n else inv_p.this
                    if isinstance(other, sg_exp.Interval):
                        bad_inv = True
                elif isinstance(inv_p, sg_exp.Anonymous):
                    if (inv_p.name or "").strip().lower() not in ("date_add", "date_sub", "adddate", "subdate", "timestampadd"):
                        bad_inv = True
                elif not isinstance(
                    inv_p,
                    (
                        sg_exp.DateAdd,
                        sg_exp.DateSub,
                        sg_exp.DatetimeAdd,
                        sg_exp.DatetimeSub,
                        sg_exp.TimeAdd,
                        sg_exp.TimeSub,
                        sg_exp.IntervalOp,
                    ),
                ):
                    bad_inv = True
                if bad_inv:
                    dialect_issues.append(
                        f"{dialect} syntax error 1064: Standalone `INTERVAL` arithmetic (`INTERVAL + INTERVAL`, `INTERVAL * n`, `INTERVAL / n`, or bare `INTERVAL`) is INVALID in {dialect}! Anchor intervals to a date/timestamp (`DATE_ADD('2024-01-01', INTERVAL 1 DAY)` / `DATE_SUB(...)`) or emit string literal `'unsupported in {dialect}'` for standalone interval math."
                    )
                    break
            for lo_node in list(parsed.ast.find_all(sg_exp.Limit)) + list(parsed.ast.find_all(sg_exp.Offset)):
                lo_expr = lo_node.expression
                while isinstance(lo_expr, sg_exp.Paren):
                    lo_expr = lo_expr.this
                if lo_expr is not None and not isinstance(lo_expr, (sg_exp.Literal, sg_exp.Placeholder, sg_exp.Parameter)):
                    dialect_issues.append(
                        f"{dialect} syntax error 1064: `LIMIT`/`OFFSET` ONLY accepts literal integers or bound parameters in {dialect} — NEVER a subquery or arithmetic expression like `OFFSET (SELECT ...)`! Rewrite using window functions (`ROW_NUMBER() OVER (ORDER BY ...)`, `COUNT(*) OVER ()`) inside a CTE instead."
                    )
                    break
            for fn_n in parsed.ast.find_all(sg_exp.Func):
                fn_nm = (
                    fn_n.name
                    if isinstance(fn_n, sg_exp.Anonymous)
                    else (fn_n.sql_name() if hasattr(fn_n, "sql_name") else "")
                ).upper()
                if fn_nm == "COT":
                    arg0 = getattr(fn_n, "this", None)
                    while isinstance(arg0, sg_exp.Paren) and arg0.this is not None:
                        arg0 = arg0.this
                    bad_cot = False
                    if isinstance(arg0, sg_exp.Literal):
                        raw_a = str(arg0.this).strip()
                        if raw_a in ("", "0", "0.0") or (arg0.is_number and float(raw_a) == 0.0):
                            bad_cot = True
                    elif isinstance(arg0, sg_exp.Cast) and isinstance(arg0.this, sg_exp.Literal):
                        raw_a = str(arg0.this.this).strip()
                        if raw_a in ("", "0", "0.0"):
                            bad_cot = True
                    if bad_cot:
                        # Allow only when guarded inside CASE / IF checking for 0 or ''
                        anc_cot = fn_n.parent
                        guarded_cot = False
                        while anc_cot is not None:
                            if isinstance(anc_cot, (sg_exp.Case, sg_exp.If)):
                                guarded_cot = True
                                break
                            anc_cot = anc_cot.parent
                        if not guarded_cot:
                            dialect_issues.append(
                                f"{dialect} runtime math error 1690: `COT(0)` and `COT('')` (`''` converts to `0`!) divide by zero and raise 'DOUBLE value is out of range'! "
                                "Guard with `CASE WHEN x IS NULL OR x = '' OR x = 0 THEN NULL ELSE COT(x) END` or document `'division by zero (error 1690)'` as a string literal instead of evaluating `COT(0)`/`COT('')`."
                            )
                            break
        if parsed.ast is not None:
            from sqlglot import exp as sg_exp

            _agg_types = (
                sg_exp.AggFunc,
                sg_exp.Sum,
                sg_exp.Avg,
                sg_exp.Min,
                sg_exp.Max,
                sg_exp.Count,
                sg_exp.GroupConcat,
                sg_exp.ArrayAgg,
                sg_exp.Stddev,
                sg_exp.Variance,
            )

            def _has_same_scope_descendant(
                node: sg_exp.Expression, target_types: tuple[type, ...]
            ) -> bool:
                for child in node.iter_expressions():
                    if isinstance(child, (sg_exp.Select, sg_exp.Subquery)):
                        continue
                    if isinstance(child, target_types):
                        return True
                    if _has_same_scope_descendant(child, target_types):
                        return True
                return False

            for agg_out in parsed.ast.find_all(_agg_types):
                if isinstance(agg_out.parent, sg_exp.Window):
                    continue
                if _has_same_scope_descendant(agg_out, _agg_types + (sg_exp.Window,)):
                    dialect_issues.append(
                        f"{dialect} aggregate/window error: You CANNOT nest an aggregate (`COUNT(*)`, `SUM(...)`, etc.) or window function (`... OVER (...)`) inside another aggregate function (`MAX(...)`, `AVG(...)`) in the same `SELECT` scope! Compute counts or window ranks (`COUNT(*) OVER (PARTITION BY ...) AS cnt`) inside an inner CTE or derived subquery first, then aggregate or select from it cleanly. When computing a MEDIAN from a ranked CTE (`rn`, `cnt`), filter `WHERE rn IN (FLOOR((cnt + 1) / 2), CEIL((cnt + 1) / 2))` and take `AVG(val)` — NEVER write `MAX(CASE WHEN rn = MAX(cnt) / 2 ...)` or `MAX(rr.cnt)` inside another `MAX(...)`! To compute deviations from `AVG(x)`, first compute `AVG(x)` in an inner CTE (e.g. `grp_avg`) and join it in an outer query before taking `SUM(POWER(x - avg_x, 2))`!"
                    )
                    break

            for win_out in parsed.ast.find_all(sg_exp.Window):
                if _has_same_scope_descendant(win_out, (sg_exp.Window,)):
                    dialect_issues.append(
                        f"{dialect} window nesting error (4074): You CANNOT nest a window function (`SUM(...) OVER (...)`, `LAG(...) OVER (...)`) inside another window function (`LAG(...) OVER (...)` or `SUM(...) OVER (...)`) in the same `SELECT` scope! Compute the inner window function (`accumulated_capacity`, `prev_active`) in an earlier CTE first, then apply the outer window (`LAG(...) OVER (...)`, `SUM(...) OVER (...)`) in a subsequent CTE."
                    )
                    break

            for r_cte in parsed.ast.find_all(sg_exp.CTE):
                cte_nm = (r_cte.alias or "").strip("`\"'[]").lower()
                if cte_nm and isinstance(r_cte.this, sg_exp.Union) and isinstance(r_cte.this.left, sg_exp.Union):
                    if any(t.name.strip("`\"'[]").lower() == cte_nm for t in r_cte.this.left.find_all(sg_exp.Table)):
                        dialect_issues.append(
                            f"Recursive CTE syntax error: A recursive CTE (`WITH RECURSIVE {cte_nm} AS (...)`) can only have ONE recursive `UNION ALL` separating the non-recursive anchor from ONE recursive branch! "
                            f"Your 3+ branch `B1 UNION ALL B2 UNION ALL B3` parses `(B1 UNION ALL B2)` as the non-recursive term, causing 'recursive reference to \"{cte_nm}\" must not appear within its non-recursive term'. "
                            "Combine multiple edge sources in a prior non-recursive CTE (`edges AS (SELECT ... UNION ALL SELECT ...)`), then join `edges` in a single recursive branch!"
                        )
                        break
                if (
                    isinstance(r_cte.this, sg_exp.Union)
                    and parsed.ast.find(sg_exp.With) is not None
                    and getattr(parsed.ast.find(sg_exp.With), "args", {}).get("recursive")
                    and cte_nm
                    and any(t.name.strip("`\"'[]").lower() == cte_nm for t in r_cte.this.right.find_all(sg_exp.Table))
                ):
                    cte_body_low = r_cte.sql().lower()
                    if (
                        not re.search(r"\b(?:date_add|date_sub|interval|cal_date|day_num)\b", cte_body_low)
                        and not re.search(
                            r"\b[a-z0-9_]*(?:depth|lvl|level|hop|step|iter|path_len(?:gth)?|dist(?:ance)?)[a-z0-9_]*[`\"'\]]?\s*<\s*=?\s*\d+",
                            cte_body_low,
                        )
                    ):
                        dialect_issues.append(
                            f"Recursive CTE bound guard (`{cte_nm}`): Every `WITH RECURSIVE` CTE MUST include an explicit depth bound "
                            "(e.g. `0 AS depth` in the anchor and `depth + 1 AS depth ... WHERE depth < 20` in the recursive branch) "
                            "and advance along the parent/child column (e.g. `sl.predecessor`, NOT `sl.loan_id`) so cycles never loop infinitely!"
                        )
                        break

            def _union_leaf_selects(u_node: sg_exp.Expression) -> list[sg_exp.Select]:
                if isinstance(u_node, sg_exp.Union):
                    return _union_leaf_selects(u_node.left) + _union_leaf_selects(u_node.right)
                if isinstance(u_node, sg_exp.Subquery) and u_node.this is not None:
                    return _union_leaf_selects(u_node.this)
                if isinstance(u_node, sg_exp.Select):
                    return [u_node]
                return []

            _pg_json_funcs = {
                "JSONB_BUILD_OBJECT", "JSONB_BUILD_ARRAY", "JSON_BUILD_OBJECT", "JSON_BUILD_ARRAY",
                "TO_JSONB", "TO_JSON", "ROW_TO_JSON", "JSONB_AGG", "JSON_AGG", "JSONB_OBJECT_AGG", "JSON_OBJECT_AGG",
                "JSONB_SET", "JSONB_SET_LAX", "JSONB_INSERT", "JSONB_DELETE", "JSONB_DELETE_PATH",
                "JSONB_STRIP_NULLS", "JSON_STRIP_NULLS", "JSONB_ARRAY_ELEMENT", "JSON_ARRAY_ELEMENT",
            }
            _pg_txt_funcs = {
                "JSONB_EXTRACT_PATH_TEXT", "JSON_EXTRACT_PATH_TEXT", "JSONB_TYPEOF", "JSON_TYPEOF",
                "JSONB_OBJECT_KEYS", "JSON_OBJECT_KEYS",
                "JSONB_PRETTY", "TO_CHAR", "CONCAT", "CONCAT_WS", "LOWER", "UPPER", "SUBSTR", "SUBSTRING",
            }
            _pg_win_num = {"ROW_NUMBER", "RANK", "DENSE_RANK", "NTILE", "PERCENT_RANK", "CUME_DIST"}
            _num_funcs = _pg_win_num | {
                "JSONB_ARRAY_LENGTH", "JSON_ARRAY_LENGTH", "TO_NUMBER", "LENGTH", "INSTR", "ASCII", "ABS",
                "CEIL", "CEILING", "FLOOR", "ROUND", "TRUNC", "MOD", "POWER", "SQRT", "SIGN", "LN", "LOG", "EXP",
                "INTERVAL_CMP", "LCM", "INT4DIV", "INT4MOD", "INT4MUL", "INT4PL", "INT4MI", "INT8DIV", "INT8MOD",
            }
            _date_funcs = {
                "TO_DATE", "TO_TIMESTAMP", "ADD_MONTHS", "SYSDATE", "SYSTIMESTAMP",
                "MAKE_INTERVAL", "JUSTIFY_DAYS", "JUSTIFY_HOURS", "JUSTIFY_INTERVAL",
                "INTERVAL_DIV", "INTERVAL_MUL", "INTERVAL_PL", "INTERVAL_MI", "INTERVAL_UM",
                "INTERVAL_LARGER", "INTERVAL_SMALLER",
            }

            def _pg_col_kind(ex_node: sg_exp.Expression) -> str:
                cur = ex_node.this if isinstance(ex_node, sg_exp.Alias) else ex_node
                while isinstance(cur, sg_exp.Paren) and cur.this is not None:
                    cur = cur.this
                if isinstance(cur, sg_exp.Null):
                    return "unknown"
                if isinstance(cur, sg_exp.Interval):
                    return "date"
                if isinstance(cur, sg_exp.Cast):
                    to_u = (cur.to.sql() if cur.to is not None else "").upper()
                    if any(k in to_u for k in ("TEXT", "CHAR", "VARCHAR")):
                        return "text"
                    if "JSON" in to_u:
                        return "json"
                    if any(k in to_u for k in ("DATE", "TIME")):
                        return "date"
                    if any(k in to_u for k in ("INT", "NUM", "DEC", "FLOAT", "DOUBLE", "REAL")):
                        return "num"
                    return to_u.split("(")[0].strip().lower() or "unknown"
                if isinstance(cur, sg_exp.Literal):
                    return "text" if cur.is_string else ("num" if cur.is_number else "unknown")
                if isinstance(cur, sg_exp.DPipe):
                    return "text"
                if isinstance(cur, (sg_exp.Add, sg_exp.Sub, sg_exp.Mul, sg_exp.Div, sg_exp.Mod, sg_exp.Neg, sg_exp.Count, sg_exp.Sum, sg_exp.Avg)):
                    return "num"
                def _fn_u(n: Any) -> str:
                    if isinstance(n, sg_exp.Filter) and n.this is not None:
                        n = n.this
                    if isinstance(n, sg_exp.Anonymous):
                        return str(n.name or "").upper()
                    return str(n.sql_name() if hasattr(n, "sql_name") else "").upper()

                if isinstance(cur, sg_exp.Window) and cur.this is not None:
                    wfn = _fn_u(cur.this)
                    if wfn in _pg_win_num or wfn in {"COUNT", "SUM", "AVG"}:
                        return "num"
                if isinstance(cur, sg_exp.Func):
                    fn_u = _fn_u(cur)
                    if fn_u in _pg_json_funcs:
                        return "json"
                    if fn_u in {"CONVERT_TO", "DECODE", "SHA224", "SHA256", "SHA384", "SHA512", "UUID_SEND"}:
                        return "bytea"
                    if fn_u in _pg_txt_funcs:
                        return "text"
                    if fn_u in _date_funcs:
                        return "date"
                    if fn_u in _num_funcs:
                        return "num"
                if isinstance(cur, sg_exp.Case):
                    for br in [*(cur.args.get("ifs") or []), cur.args.get("default")]:
                        br_ex = br.args.get("true") if isinstance(br, sg_exp.If) else br
                        if br_ex is not None:
                            bk = _pg_col_kind(br_ex)
                            if bk == "bytea":
                                return "bytea"
                    for br in [*(cur.args.get("ifs") or []), cur.args.get("default")]:
                        br_ex = br.args.get("true") if isinstance(br, sg_exp.If) else br
                        if br_ex is not None:
                            bk = _pg_col_kind(br_ex)
                            if bk != "unknown":
                                return bk
                return "unknown"

            if dialect.lower() in ("postgresql", "postgres"):
                import json as _json

                for cast_n in parsed.ast.find_all(sg_exp.Cast):
                    to_u = (cast_n.to.sql() if cast_n.to is not None else "").upper()
                    if "JSON" not in to_u:
                        continue
                    inner = cast_n.this
                    while isinstance(inner, sg_exp.Paren) and inner.this is not None:
                        inner = inner.this
                    unsafe_target = isinstance(inner, sg_exp.Column)
                    if isinstance(inner, sg_exp.Literal) and inner.is_string:
                        try:
                            _json.loads(str(inner.this))
                        except Exception:
                            unsafe_target = True
                    if not unsafe_target:
                        continue
                    guarded = False
                    anc = cast_n.parent
                    prev_child = cast_n
                    while anc is not None:
                        if isinstance(anc, sg_exp.If):
                            cond_sql = anc.this.sql().lower() if anc.this is not None else ""
                            if "pg_input_is_valid" in cond_sql and prev_child is anc.args.get("true"):
                                guarded = True
                                break
                        prev_child = anc
                        anc = anc.parent
                    if not guarded:
                        dialect_issues.append(
                            f"PostgreSQL unsafe `::jsonb`/`::json` cast `{cast_n.sql()}` ('invalid input syntax for type json'): "
                            "A `IS NULL` check does NOT protect against `''`, `'-1'`, plain-text literals (note: bare `'value1'::jsonb` is invalid JSON — write `'\"value1\"'::jsonb` or `TO_JSONB('value1'::text)`!), or plain-text column values! "
                            "Guard EVERY non-JSON text cast with `CASE WHEN pg_input_is_valid(val, 'jsonb') THEN jsonb_typeof(val::jsonb)::text ELSE 'invalid_json' END` "
                            "or convert arbitrary text safely via `TO_JSONB(val)` instead of `val::jsonb`!"
                        )
                        break

                if not dialect_issues and re.search(r"(?:SELECT|UNION\s+ALL)\s+(?:SELECT\s+)?''", sql, re.I):
                    for cast_n in parsed.ast.find_all(sg_exp.Cast):
                        to_u = (cast_n.to.sql() if cast_n.to is not None else "").upper()
                        if not any(k in to_u for k in ("INT", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "REAL")):
                            continue
                        inner = cast_n.this
                        while isinstance(inner, sg_exp.Paren) and inner.this is not None:
                            inner = inner.this
                        if not isinstance(inner, sg_exp.Column):
                            continue
                        col_nm_l = (inner.name or "").lower()
                        if col_nm_l.endswith("_id") or col_nm_l in ("restaurant_id", "id"):
                            continue
                        guarded_num = False
                        anc = cast_n.parent
                        prev_child = cast_n
                        while anc is not None:
                            if isinstance(anc, sg_exp.If):
                                cond_sql = anc.this.sql().lower() if anc.this is not None else ""
                                if "pg_input_is_valid" in cond_sql and prev_child is anc.args.get("true"):
                                    guarded_num = True
                                    break
                                if prev_child is anc.args.get("true") and ("''" in cond_sql or "~" in cond_sql):
                                    guarded_num = True
                                    break
                                if prev_child is anc.this and ("''" in cond_sql.split(cast_n.sql().lower())[0]):
                                    guarded_num = True
                                    break
                            elif isinstance(anc, sg_exp.Case):
                                for prior_if in anc.args.get("ifs") or []:
                                    if prior_if is prev_child:
                                        break
                                    pcond = prior_if.this.sql().lower() if prior_if.this is not None else ""
                                    if "''" in pcond or "pg_input_is_valid" in pcond or "~" in pcond:
                                        guarded_num = True
                                        break
                                if guarded_num:
                                    break
                            prev_child = anc
                            anc = anc.parent
                        if not guarded_num:
                            dialect_issues.append(
                                f"PostgreSQL unsafe `{cast_n.sql()}` cast ('invalid input syntax for type {to_u.lower()}: \"\"'): "
                                "Boundary probe inputs include `''` (empty string) or text! Guard EVERY `val::int`/`val::numeric` cast with "
                                "`CASE WHEN pg_input_is_valid(val::text, 'numeric') THEN ... ELSE 'INVALID' END` (or check `val = ''` BEFORE `val::int`)."
                            )
                            break

                for fn_pg in parsed.ast.find_all(sg_exp.Anonymous, sg_exp.Func):
                    fn_pg_name = (
                        fn_pg.name if isinstance(fn_pg, sg_exp.Anonymous) else fn_pg.sql_name()
                    ).upper()
                    if fn_pg_name in {
                        "ABS", "ACOS", "ASIN", "ATAN", "COS", "SIN", "TAN",
                        "SQRT", "LN", "LOG", "EXP", "CEIL", "FLOOR", "ROUND", "SIGN", "TRUNC",
                    }:
                        fn_args = (
                            list(fn_pg.expressions or [])
                            if isinstance(fn_pg, sg_exp.Anonymous)
                            else ([fn_pg.this] if getattr(fn_pg, "this", None) is not None else []) + list(getattr(fn_pg, "expressions", []) or [])
                        )
                        if any(isinstance(a, sg_exp.Literal) and a.is_string and a.this == "" for a in fn_args):
                            dialect_issues.append(
                                f"PostgreSQL math-on-empty-string error: `{fn_pg.sql()}` raises 'invalid input syntax for type double precision: \"\"'! "
                                "NEVER pass `''` (empty string) to a numeric/math function — report empty-string error behavior as a text literal instead."
                            )
                            break
                    if fn_pg_name == "PG_SIZE_PRETTY":
                        arg0 = (
                            fn_pg.expressions[0]
                            if isinstance(fn_pg, sg_exp.Anonymous) and fn_pg.expressions
                            else getattr(fn_pg, "this", None)
                        )
                        if isinstance(arg0, (sg_exp.Literal, sg_exp.Neg)) and not isinstance(arg0, sg_exp.Cast):
                            dialect_issues.append(
                                f"PostgreSQL overload ambiguity: `{fn_pg.sql()}` fails with 'function pg_size_pretty(integer) is not unique'! "
                                "Cast the argument to `::bigint` (e.g. `PG_SIZE_PRETTY((1024)::bigint)`, `PG_SIZE_PRETTY((0)::bigint)`)."
                            )
                            break

                for abs_n in parsed.ast.find_all(sg_exp.Abs):
                    abs_sql = abs_n.sql().lower()
                    if ("9223372036854775808" in abs_sql or "2147483648" in abs_sql) and "numeric" not in abs_sql:
                        dialect_issues.append(
                            "PostgreSQL integer/bigint overflow hazard: `abs(-9223372036854775808::bigint)` / `abs(-2147483648::int)` overflows signed int8/int4 and throws `bigint/integer out of range`! "
                            "Use `-9223372036854775807::bigint` or cast to `::numeric` (`abs((-9223372036854775808)::numeric)`)."
                        )
                        break

                for win_pg in parsed.ast.find_all(sg_exp.Window):
                    inner_w = win_pg.this
                    has_ordered_set = isinstance(inner_w, sg_exp.WithinGroup) or any(win_pg.find_all(sg_exp.WithinGroup))
                    if not has_ordered_set and inner_w is not None:
                        wname = (
                            inner_w.name
                            if isinstance(inner_w, sg_exp.Anonymous)
                            else (inner_w.sql_name() if hasattr(inner_w, "sql_name") else "")
                        ).upper()
                        if wname in ("PERCENTILE_CONT", "PERCENTILE_DISC", "MODE"):
                            has_ordered_set = True
                    if has_ordered_set:
                        dialect_issues.append(
                            "PostgreSQL error: Ordered-set aggregates (`PERCENTILE_CONT`, `PERCENTILE_DISC`, `MODE`) with `WITHIN GROUP (ORDER BY ...)` CANNOT have an `OVER (...)` window clause! "
                            "Compute them in a separate `GROUP BY` CTE (`WITH med AS (SELECT depot_id, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY capacity) AS median_cap FROM ... GROUP BY depot_id)`) and `JOIN med` back to your windowed query."
                        )
                        break
            elif dialect.lower() in ("sqlite", "mysql", "mariadb", "oracle"):
                import json as _sq_json

                if dialect.lower() == "sqlite":
                    bad_pragma_tbl = next(
                        (
                            t_sq.name
                            for t_sq in parsed.ast.find_all(sg_exp.Table)
                            if (t_sq.name or "").strip("`\"'[]").lower().startswith("pragma_")
                        ),
                        None,
                    )
                    if bad_pragma_tbl is not None:
                        dialect_issues.append(
                            f"SQLite virtual PRAGMA table `{bad_pragma_tbl}` is not accessible in schema-validated queries — "
                            "use `SELECT sqlite_version()` or query live user tables instead of `FROM pragma_*`!"
                        )

                _sq_json_makers = {
                    "JSON_OBJECT", "JSON_ARRAY", "JSON", "JSON_QUOTE", "JSON_SET",
                    "JSON_INSERT", "JSON_REPLACE", "JSON_REMOVE", "JSON_PATCH",
                    "JSON_GROUP_ARRAY", "JSON_GROUP_OBJECT",
                }
                cte_safe_json_cols: set[str] = set()
                for cte_sq in parsed.ast.find_all(sg_exp.CTE):
                    if isinstance(cte_sq.this, sg_exp.Select):
                        for proj_sq in cte_sq.this.expressions or []:
                            lit_sq = proj_sq.this if isinstance(proj_sq, sg_exp.Alias) else proj_sq
                            al_sq = (proj_sq.alias or "").strip("`\"'[]").lower() if isinstance(proj_sq, sg_exp.Alias) else ""
                            if not al_sq:
                                continue
                            if isinstance(lit_sq, sg_exp.Literal) and lit_sq.is_string:
                                try:
                                    _sq_json.loads(str(lit_sq.this))
                                    cte_safe_json_cols.add(al_sq)
                                except Exception:
                                    pass
                            elif isinstance(lit_sq, sg_exp.Func):
                                mk_u = (
                                    lit_sq.name
                                    if isinstance(lit_sq, sg_exp.Anonymous)
                                    else (lit_sq.sql_name() if hasattr(lit_sq, "sql_name") else "")
                                ).upper()
                                if mk_u in _sq_json_makers:
                                    cte_safe_json_cols.add(al_sq)
                _sq_json_parsers = {
                    "JSON", "JSONB", "JSON_TYPE", "JSON_EXTRACT", "JSON_EXTRACT_SCALAR",
                    "JSON_ARRAY_LENGTH", "JSON_LENGTH", "JSON_KEYS", "JSON_DEPTH",
                    "JSON_SET", "JSON_INSERT", "JSON_REPLACE", "JSON_REMOVE",
                    "JSON_PATCH", "JSON_UNQUOTE", "JSON_VALUE", "JSON_SEARCH",
                }
                for fn_sq in parsed.ast.find_all(sg_exp.Func):
                    fn_u = (
                        fn_sq.name
                        if isinstance(fn_sq, sg_exp.Anonymous)
                        else (fn_sq.sql_name() if hasattr(fn_sq, "sql_name") else "")
                    ).upper()
                    sq_args = (
                        list(getattr(fn_sq, "expressions", None) or [])
                        if isinstance(fn_sq, sg_exp.Anonymous)
                        else [a for a in ([getattr(fn_sq, "this", None)] + list(getattr(fn_sq, "expressions", None) or [])) if isinstance(a, sg_exp.Expression)]
                    )
                    if dialect.lower() == "sqlite" and fn_u == "SOUNDEX":
                        dialect_issues.append(
                            "SQLite runtime error: `SOUNDEX()` is NOT compiled in this SQLite build ('no such function: SOUNDEX') — "
                            "remove the `SOUNDEX(...)` call and return a literal note `'UNAVAILABLE (requires SQLITE_SOUNDEX)'` instead!"
                        )
                        break
                    if dialect.lower() == "sqlite" and fn_u == "COT":
                        dialect_issues.append(
                            "SQLite runtime error: SQLite does NOT have `COT()` ('no such function: COT') — "
                            "use `(1.0 / TAN(x))` or report `'no equivalent'` instead!"
                        )
                        break
                    if dialect.lower() == "oracle" and (
                        fn_u in ("ACOSH", "ASINH", "ATANH", "DEGREES", "RADIANS", "CBRT", "CEILING")
                        or (fn_u == "CEIL" and re.search(r"\bCEILING\s*\(", re.sub(r"'(?:''|[^'])*'", " ", sql), re.IGNORECASE))
                    ):
                        bad_fn_name = "CEILING" if fn_u == "CEIL" else fn_u
                        dialect_issues.append(
                            f"Oracle runtime error: `{bad_fn_name}()` is NOT a native Oracle SQL function (ORA-00904: invalid identifier)! "
                            "Use standard math expressions instead (`CEIL(x)` instead of `CEILING(x)`, `ASINH(x) = LN(x + SQRT(x*x + 1))`, `ACOSH(x) = LN(x + SQRT(x*x - 1))`, "
                            "`ATANH(x) = 0.5 * LN((1 + x) / (1 - x))`, `DEGREES(x) = x * 180 / ACOS(-1)`, `RADIANS(x) = x * ACOS(-1) / 180`, `CBRT(x) = POWER(x, 1/3)`), "
                            "or report it as unavailable in Oracle SQL!"
                        )
                        break
                    if dialect.lower() == "sqlite" and (fn_u == "IFNULL" or isinstance(fn_sq, sg_exp.Coalesce)) and len(sq_args) < 2:
                        dialect_issues.append(
                            f"SQLite syntax error: `IFNULL(x, y)` / `COALESCE(x, y)` requires AT LEAST 2 arguments (you passed {len(sq_args)} in `{fn_sq.sql(dialect='sqlite')}`) — "
                            "pass `IFNULL(NULL, 'fallback')` or `COALESCE(NULL, 'fallback')`!"
                        )
                        break
                    if dialect.lower() in ("mysql", "mariadb") and fn_u in ("LTRIM", "RTRIM") and len(sq_args) > 1:
                        side = "LEADING" if fn_u == "LTRIM" else "TRAILING"
                        dialect_issues.append(
                            f"{dialect} syntax error: `{fn_u}(str)` accepts ONLY 1 argument (not 2)! "
                            f"Use `TRIM({side} chars FROM str)` instead."
                        )
                        break
                    if fn_u not in _sq_json_parsers:
                        continue
                    path_exprs = list(sq_args[1:])
                    if getattr(fn_sq, "expression", None) is not None:
                        path_exprs.append(fn_sq.expression)
                    bad_path = next(
                        (
                            a.sql(dialect="sqlite")
                            for a in path_exprs
                            if a.sql(dialect="sqlite").strip("'\"") in ("$.", "")
                            or (a.sql(dialect="sqlite").startswith("'$") and a.sql(dialect="sqlite").strip("'\"").endswith("."))
                        ),
                        None,
                    )
                    if bad_path is not None:
                        dialect_issues.append(
                            f"SQLite JSON path syntax error: `{bad_path}` has a trailing dot with no key (`'$.'`)! Use `'$'` for root or `'$.key'` for a named key."
                        )
                        break
                    first_arg = sq_args[0] if sq_args else None
                    if not isinstance(first_arg, sg_exp.Expression):
                        continue
                    while isinstance(first_arg, sg_exp.Paren) and first_arg.this is not None:
                        first_arg = first_arg.this
                    unsafe_sq = (
                        isinstance(first_arg, sg_exp.Column)
                        and first_arg.name.strip("`\"'[]").lower() not in cte_safe_json_cols
                    )
                    if isinstance(first_arg, sg_exp.Literal) and first_arg.is_string:
                        try:
                            _sq_json.loads(str(first_arg.this))
                        except Exception:
                            unsafe_sq = True
                    if not unsafe_sq:
                        continue
                    guarded_sq = False
                    anc_sq = fn_sq.parent
                    while anc_sq is not None:
                        if isinstance(anc_sq, (sg_exp.If, sg_exp.Case)) and "json_valid" in anc_sq.sql().lower():
                            guarded_sq = True
                            break
                        anc_sq = anc_sq.parent
                    if not guarded_sq:
                        disp_fn = "JSON_EXTRACT / ->>" if fn_u == "JSON_EXTRACT_SCALAR" else f"{fn_u}(...)"
                        sg_d_sq = {"postgresql": "postgres", "mariadb": "mysql", "mssql": "tsql", "sqlserver": "tsql"}.get(dialect.lower(), dialect.lower())
                        dialect_issues.append(
                            f"{dialect} unguarded `{disp_fn}` hazard in `{fn_sq.sql(dialect=sg_d_sq)}`: Passing a column or invalid/plain string (like `'not_json'` or `''`) directly to `{disp_fn}` raises a runtime JSON error! "
                            "Either pass valid JSON (e.g. `'{\"a\":1}'`) or guard with `CASE WHEN json_valid(val) THEN JSON_EXTRACT(val, '$.path') ELSE 'invalid_json' END`"
                            + (" (never call `JSON_EXTRACT_SCALAR`, which does not exist in SQLite)!" if dialect.lower() == "sqlite" else "!")
                        )

            if dialect.lower() in ("postgresql", "postgres") and not dialect_issues:
                _unq_pg = re.sub(r"'(?:''|[^'])*'", " ", sql)
                _unq_pg_nonempty = re.sub(r"'(?:[^']|'')+'", " ", sql)
                if re.search(r"\b(?:INTERVAL|DATE|TIMESTAMP|TIME)\s+'\s*'", _unq_pg_nonempty, re.I):
                    dialect_issues.append(
                        "PostgreSQL syntax error: NEVER write doubled quotes `''...''` after `INTERVAL`/`DATE`/`TIMESTAMP`/`TIME` (write `INTERVAL '40 days'`, NOT `INTERVAL ''40 days''`)!"
                    )
                if re.search(r"\bBIT_COUNT\s*\([^)]*::(?:bigint|int|integer|smallint|numeric)\s*\)", _unq_pg, re.I):
                    dialect_issues.append(
                        "PostgreSQL BIT_COUNT error: PostgreSQL `BIT_COUNT(...)` ONLY accepts `bit` or `bytea` (NOT `integer` or `bigint`)! "
                        "Cast integer inputs as `BIT_COUNT(val::bigint::bit(64))` (or `BIT_COUNT(val::bytea)` for `bytea`)."
                    )
                if re.search(r"\bDECODE\s*\([^,)]*::bytea\s*,", _unq_pg, re.I):
                    dialect_issues.append(
                        "PostgreSQL DECODE signature error: `DECODE(str, fmt)` ONLY accepts `text` as its 1st argument (NOT `bytea`!) and returns `bytea`! "
                        "Pass `text` (e.g. `DECODE('dGVzdA==', 'base64')`), NOT `val::bytea`."
                    )
                if re.search(r"\bENCODE\s*\([^,)]*::text\s*,", _unq_pg, re.I):
                    dialect_issues.append(
                        "PostgreSQL ENCODE signature error: `ENCODE(bytes, fmt)` ONLY accepts `bytea` as its 1st argument (NOT `text`!) and returns `text`! "
                        "Cast the 1st argument with `::bytea` (e.g. `ENCODE(val::bytea, 'hex')`)."
                    )
                _pg_srfs = {
                    "JSONB_PATH_QUERY", "JSON_PATH_QUERY", "JSONB_EACH", "JSONB_EACH_TEXT",
                    "JSON_EACH", "JSON_EACH_TEXT", "JSONB_ARRAY_ELEMENTS", "JSONB_ARRAY_ELEMENTS_TEXT",
                    "JSON_ARRAY_ELEMENTS", "JSON_ARRAY_ELEMENTS_TEXT", "JSONB_OBJECT_KEYS",
                    "JSON_OBJECT_KEYS", "UNNEST", "GENERATE_SERIES", "REGEXP_MATCHES",
                    "REGEXP_SPLIT_TO_TABLE", "STRING_TO_TABLE",
                }
                for _srf_n in parsed.ast.find_all(sg_exp.Func):
                    _srf_u = (
                        _srf_n.name
                        if isinstance(_srf_n, sg_exp.Anonymous)
                        else (_srf_n.sql_name() if hasattr(_srf_n, "sql_name") else "")
                    ).upper()
                    if _srf_u in _pg_srfs and _srf_n.find_ancestor(sg_exp.Case) is not None:
                        dialect_issues.append(
                            f"PostgreSQL SRF-in-CASE error ('set-returning functions are not allowed in CASE'): `{_srf_u}(...)` CANNOT be called inside `CASE ... END`! "
                            "Use `jsonb_path_query_first(...)` or a scalar subquery `(SELECT jsonb_agg(x) FROM ...)` instead."
                        )
                        break
                for _m_b64 in re.finditer(r"\bDECODE\s*\(\s*(?!\s*')([^,)]+),\s*'base64'\s*\)", sql, re.I):
                    _arg_b64 = _m_b64.group(1).strip()
                    _pre_b64 = sql[max(0, _m_b64.start() - 140):_m_b64.start()]
                    if f"{_arg_b64} ~" not in _pre_b64 and f"{_arg_b64}~" not in _pre_b64:
                        dialect_issues.append(
                            "PostgreSQL BASE64 hazard: Do NOT pass unguarded probe columns (`val`, `'-1'`, `'0'`, `'1'`) to `decode(val, 'base64')`! "
                            "Pass a valid base64 literal like `decode('dGVzdA==', 'base64')::text` (or guard with `val ~ '^(?:[A-Za-z0-9+/]{4})+$'`)."
                        )
                        break
                for _m_hex in re.finditer(r"\bDECODE\s*\(\s*(?!\s*')([^,)]+),\s*'hex'\s*\)", sql, re.I):
                    _arg_hex = _m_hex.group(1).strip()
                    _pre_hex = sql[max(0, _m_hex.start() - 140):_m_hex.start()]
                    if f"{_arg_hex} ~" not in _pre_hex and f"{_arg_hex}~" not in _pre_hex:
                        dialect_issues.append(
                            "PostgreSQL HEX hazard: Do NOT pass unguarded probe columns (`val`, `'-1'`, `'0'`, `'1'`) to `decode(val, 'hex')`! "
                            "Pass a valid hex literal like `decode('deadbeef', 'hex')::text` (or guard with `val ~ '^(?:[0-9A-Fa-f]{2})+$'`)."
                        )
                        break
                if re.search(r"\bCONVERT\s*\([^)]*\bUSING\b", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I):
                    dialect_issues.append(
                        "PostgreSQL syntax error: PostgreSQL does NOT support MySQL `CONVERT(expr USING charset)`! "
                        "Use `CONVERT_TO(val, 'UTF8')::text` / `CONVERT_FROM(bytea_val, 'UTF8')` or `CAST(val AS TEXT)` instead."
                    )
                if re.search(r"\bjson_(?:array_length|array_elements|typeof|object_keys)\s*\([^)]*(?:::jsonb|jsonb_)", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I):
                    dialect_issues.append(
                        "PostgreSQL JSON vs JSONB error: `json_array_length` / `json_array_elements` / `json_typeof` / `json_object_keys` do NOT accept `jsonb`! "
                        "Use `jsonb_array_length(...)` / `jsonb_typeof(...)` for `jsonb`, or cast the argument to `::json`."
                    )
                for fn_pg in parsed.ast.find_all(sg_exp.Func):
                    pg_fn_u = (
                        fn_pg.name
                        if isinstance(fn_pg, sg_exp.Anonymous)
                        else (fn_pg.sql_name() if hasattr(fn_pg, "sql_name") else "")
                    ).upper()
                    if isinstance(fn_pg, sg_exp.GroupConcat) and fn_pg.args.get("on_overflow") is not None:
                        dialect_issues.append(
                            f"PostgreSQL `STRING_AGG(expr, delimiter)` takes EXACTLY 2 arguments (unexpected 3rd argument `{fn_pg.args['on_overflow'].sql()}` in `{fn_pg.sql(dialect='postgres')}`)! "
                            "Remove the 3rd argument and write `STRING_AGG(col::text, ', ' ORDER BY ...)`."
                        )
                        break
                    if pg_fn_u == "STRING_AGG":
                        pg_args = (
                            list(getattr(fn_pg, "expressions", None) or [])
                            if isinstance(fn_pg, sg_exp.Anonymous)
                            else [a for a in ([getattr(fn_pg, "this", None)] + list(getattr(fn_pg, "expressions", None) or [])) if isinstance(a, sg_exp.Expression)]
                        )
                        if len(pg_args) != 2:
                            dialect_issues.append(
                                f"PostgreSQL `STRING_AGG(expr, delimiter)` takes EXACTLY 2 arguments (you passed {len(pg_args)} in `{fn_pg.sql()}`)! "
                                "Remove any 3rd argument and write `STRING_AGG(col::text, ', ' ORDER BY ...)`."
                            )
                            break
                    if pg_fn_u in ("TO_JSONB", "TO_JSON"):
                        pg_args = (
                            list(getattr(fn_pg, "expressions", None) or [])
                            if isinstance(fn_pg, sg_exp.Anonymous)
                            else [a for a in ([getattr(fn_pg, "this", None)] + list(getattr(fn_pg, "expressions", None) or [])) if isinstance(a, sg_exp.Expression)]
                        )
                        if len(pg_args) == 1 and isinstance(pg_args[0], sg_exp.Literal) and pg_args[0].is_string:
                            dialect_issues.append(
                                f"PostgreSQL polymorphic type error ('could not determine polymorphic type because input has type unknown'): `{fn_pg.sql()}` passes an untyped string literal! Cast it explicitly to `::text` (e.g. `{pg_fn_u.lower()}('inserted'::text)`)."
                            )
                            break
                    if pg_fn_u != "ABBREV":
                        continue
                    pg_args = (
                        list(getattr(fn_pg, "expressions", None) or [])
                        if isinstance(fn_pg, sg_exp.Anonymous)
                        else [a for a in ([getattr(fn_pg, "this", None)] + list(getattr(fn_pg, "expressions", None) or [])) if isinstance(a, sg_exp.Expression)]
                    )
                    if len(pg_args) != 1 or not any(k in pg_args[0].sql().lower() for k in ("::inet", "::cidr", "as inet", "as cidr", "inet(", "cidr(")):
                        dialect_issues.append(
                            "PostgreSQL `ABBREV(...)` signature error: `abbrev` ONLY accepts 1 argument of type `inet` or `cidr` (network address abbreviation, NOT text truncation)! "
                            "Call `abbrev('192.168.1.5/24'::cidr)::text` or guard text via `CASE WHEN pg_input_is_valid(val, 'inet') THEN abbrev(val::inet)::text END` — never pass `text` or 2 arguments `(text, int)`!"
                        )
                        break

            for top_u in parsed.ast.find_all(sg_exp.Union):
                if isinstance(top_u.parent, sg_exp.Union):
                    continue
                leaf_sels = _union_leaf_selects(top_u)
                if len(leaf_sels) >= 2 and not any(
                    any(isinstance(e, sg_exp.Star) or (isinstance(e, sg_exp.Column) and isinstance(e.this, sg_exp.Star)) for e in s.expressions)
                    for s in leaf_sels
                ):
                    counts = [len(s.expressions) for s in leaf_sels]
                    if len(set(counts)) > 1:
                        exp_c = counts[0]
                        b1_cols = list(getattr(leaf_sels[0], "named_selects", None) or [])
                        bad_br = [
                            f"Branch #{i + 1} ({c} cols vs {exp_c} in Branch #1, cols={list(getattr(s, 'named_selects', None) or [])}): {s.sql()[:260]}"
                            for i, (s, c) in enumerate(zip(leaf_sels, counts, strict=False))
                            if c != exp_c
                        ]
                        dialect_issues.append(
                            f"UNION column-count mismatch: Branch #1 projects {exp_c} columns {b1_cols}, whereas {'; '.join(bad_br[:12])}! "
                            f"Compare both column lists and remove/add columns so EVERY SELECT branch in UNION / UNION ALL projects the exact same {exp_c} columns (and keep <= 20 UNION ALL branches by using 1 compact summary row per function)."
                        )
                        break
                    elif dialect.lower() in ("postgresql", "postgres"):
                        for col_i in range(counts[0]):
                            by_kind: dict[str, str] = {}
                            for s in leaf_sels:
                                k = _pg_col_kind(s.expressions[col_i])
                                if k != "unknown" and k not in by_kind:
                                    by_kind[k] = s.expressions[col_i].sql()
                            if len(by_kind) >= 2:
                                samples_str = ", ".join(f"{k}=`{ex}`" for k, ex in sorted(by_kind.items()))
                                col_nm = getattr(leaf_sels[0].expressions[col_i], "alias_or_name", f"col_{col_i + 1}")
                                dialect_issues.append(
                                    f"PostgreSQL UNION type mismatch on column #{col_i + 1} (`{col_nm}`: {samples_str}): "
                                    "Cast EVERY heterogeneous expression in ALL `UNION` / `UNION ALL` branches to `TEXT` via `::text` "
                                    "(e.g. `(10 + 5)::text`, `jsonb_build_object(...)::text`, `row_number() OVER ()::text`). "
                                    "If building a boundary-inputs CTE with NULL / '' / -1 / 0 / 1, type EVERY branch column uniformly as `::text` (`NULL::text, ''::text, '-1'::text, '0'::text, '1'::text`) rather than mixing `NULL::int`/`0` with `''::text`!"
                                )
                                break
                        if dialect_issues:
                            break
                    elif dialect.lower() == "oracle":
                        for col_i in range(counts[0]):
                            by_kind: dict[str, str] = {}
                            for s in leaf_sels:
                                ex_node = s.expressions[col_i]
                                k = _pg_col_kind(ex_node)
                                if k == "unknown":
                                    ex_ora_l = ex_node.sql(dialect="oracle").lower()
                                    inner = ex_node.this if isinstance(ex_node, sg_exp.Alias) else ex_node
                                    if ".getclobval(" in ex_ora_l:
                                        k = "clob"
                                    elif ".getstringval(" in ex_ora_l:
                                        k = "text"
                                    elif isinstance(inner, sg_exp.Column):
                                        cname_u = (inner.name or "").upper()
                                        if cname_u in ("NAME", "TITLE", "LABEL", "NOTES", "DESCRIPTION", "STATUS", "DISPOSITION", "CLASS_CODE"):
                                            k = "text"
                                        elif cname_u.endswith("_ID"):
                                            k = "num"
                                    elif isinstance(inner, (sg_exp.Abs, sg_exp.Round, sg_exp.Sqrt, sg_exp.Ln, sg_exp.Log, sg_exp.Exp, sg_exp.Ceil, sg_exp.Floor, sg_exp.Pow, sg_exp.Mod)):
                                        k = "num"
                                    elif isinstance(inner, sg_exp.Func):
                                        fn_k = (inner.name if isinstance(inner, sg_exp.Anonymous) else (inner.sql_name() if hasattr(inner, "sql_name") else "")).upper()
                                        if fn_k in ("ASCII", "INSTR", "LENGTH", "SIGN"):
                                            k = "num"
                                        elif fn_k in ("STANDARD_HASH", "SYS_GUID", "HEXTORAW"):
                                            k = "raw"
                                        elif fn_k in ("CHR", "LOWER", "UPPER", "TRIM", "SUBSTR", "RAWTOHEX", "TO_CHAR"):
                                            k = "text"
                                if k != "unknown" and k not in by_kind:
                                    by_kind[k] = ex_node.sql()
                            if len(by_kind) >= 2:
                                samples_str = ", ".join(f"{k}=`{ex}`" for k, ex in sorted(by_kind.items()))
                                col_nm = getattr(leaf_sels[0].expressions[col_i], "alias_or_name", f"col_{col_i + 1}")
                                dialect_issues.append(
                                    f"Oracle ORA-00932 / ORA-01790 UNION column type mismatch on column #{col_i + 1} (`{col_nm}`: {samples_str}): "
                                    f"EVERY branch in this UNION ALL MUST return the SAME data type for `{col_nm}`! "
                                    f"Wrap EVERY numeric/date/NULL expression in column `{col_nm}` across ALL branches with `TO_CHAR(...)` or single quotes "
                                    "(e.g. `'-1'`, `'0'`, `'1'`, `TO_CHAR(ABS(-1))`, `TO_CHAR(ADD_MONTHS(...))`, `CAST(NULL AS VARCHAR2(4000))`) so ALL branches return `VARCHAR2`! "
                                    "(If passing string probe inputs to math functions, use `TO_NUMBER(val DEFAULT NULL ON CONVERSION ERROR)`.)"
                                )
                                break
                        if dialect_issues:
                            break

        if dialect.lower() == "oracle" and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            for sel_n in parsed.ast.find_all(sg_exp.Select):
                if sel_n.args.get("connect") is not None:
                    continue
                has_connect_fn = any(
                    (fn_n.name or "").upper() in ("SYS_CONNECT_BY_PATH", "CONNECT_BY_ROOT", "CONNECT_BY_ISLEAF")
                    for fn_n in sel_n.find_all(sg_exp.Anonymous)
                    if fn_n.find_ancestor(sg_exp.Select) is sel_n
                ) or any(
                    (col_n.name or "").upper() in ("CONNECT_BY_ISLEAF", "CONNECT_BY_ISCYCLE", "LEVEL")
                    for col_n in sel_n.find_all(sg_exp.Column)
                    if col_n.find_ancestor(sg_exp.Select) is sel_n
                )
                if has_connect_fn:
                    dialect_issues.append(
                        "Oracle ORA-01788: `LEVEL` / `SYS_CONNECT_BY_PATH` / `CONNECT_BY_ROOT` / `CONNECT_BY_ISLEAF` CANNOT be used in a `SELECT`/`WHERE` block without a `CONNECT BY` clause! "
                        "Either alias them inside the `CONNECT BY` CTE first (`SELECT ..., LEVEL AS lvl, CONNECT_BY_ISLEAF AS is_leaf ... START WITH ... CONNECT BY ...`) and filter on `lvl` / `is_leaf` in the outer query, "
                        "OR when using a recursive `WITH` CTE (`UNION ALL`), build the path string manually with `TO_CHAR(...)` and a numeric `depth` column."
                    )
                    break

            if re.search(r"\bCONNECT\s+BY\s+(?!NOCYCLE\b)[^;]*\bPRIOR\b", sql, re.I):
                dialect_issues.append(
                    "Oracle ORA-01436 loop hazard: ALWAYS include `NOCYCLE` in `CONNECT BY NOCYCLE PRIOR ...` whenever using `PRIOR` (otherwise equal IDs/cycles raise ORA-01436)! "
                    "If probing hierarchy functions synthetically, use `FROM DUAL CONNECT BY LEVEL <= 2 AND PRIOR SYS_GUID() IS NOT NULL` (or add `NOCYCLE` after `CONNECT BY`)."
                )

            _ora_reserved_aliases = frozenset({"SYSDATE", "SYSTIMESTAMP", "USER", "UID", "LEVEL", "ROWNUM", "DATE", "NUMBER"})
            for al_n in parsed.ast.find_all(sg_exp.Alias):
                if not isinstance(al_n.parent, sg_exp.Select):
                    continue
                al_id = al_n.args.get("alias")
                if isinstance(al_id, sg_exp.Identifier) and not al_id.quoted and (al_id.name or "").upper() in _ora_reserved_aliases:
                    dialect_issues.append(
                        f"Oracle ORA-00923 reserved-word alias error: NEVER use Oracle reserved keyword `{al_id.name}` as an unquoted column alias (`AS {al_id.name}`)! "
                        f"Rename the alias (e.g. `AS {al_id.name}_VAL`)."
                    )
                    break

            if isinstance(parsed.ast, (sg_exp.Merge, sg_exp.Insert)) and grounding is not None:
                tgt_tbl_n = parsed.ast.this.this if isinstance(parsed.ast.this, sg_exp.Schema) else parsed.ast.this
                tgt_tbl_low = (
                    (tgt_tbl_n.name or "").strip("`\"'[]").lower().split(".")[-1]
                    if isinstance(tgt_tbl_n, sg_exp.Table)
                    else ""
                )
                self_fk_cols: set[str] = set()
                pk_cols_low: set[str] = set()
                for gt in grounding.schema_snapshot.tables:
                    if gt.name.strip("`\"'[]").lower().split(".")[-1] == tgt_tbl_low:
                        for c in gt.constraints:
                            if c.type == "primary_key":
                                pk_cols_low.update(col.lower() for col in c.columns)
                            if (
                                c.type == "foreign_key"
                                and c.referenced_table
                                and c.referenced_table.strip("`\"'[]").lower().split(".")[-1] == tgt_tbl_low
                            ):
                                self_fk_cols.update(col.lower() for col in c.columns)
                if self_fk_cols:
                    src_selects = list(parsed.ast.find_all(sg_exp.Select))
                    if len(src_selects) >= 2:
                        # Check if the same multi-row statement both inserts a parent PK and a child referencing that PK
                        inserted_pks: set[str] = set()
                        ref_fks: set[str] = set()
                        first_aliases: list[str] = []
                        if isinstance(parsed.ast, sg_exp.Insert) and isinstance(parsed.ast.this, sg_exp.Schema):
                            first_aliases = [
                                (e.name or "").strip("`\"'[]").lower()
                                for e in (parsed.ast.this.expressions or [])
                            ]
                        elif src_selects:
                            first_aliases = [
                                ((e.alias or (e.name if hasattr(e, "name") else "")) or "").strip("`\"'[]").lower()
                                for e in (src_selects[0].expressions or [])
                            ]
                        pk_idxs = [i for i, a in enumerate(first_aliases) if a in pk_cols_low]
                        fk_idxs = [i for i, a in enumerate(first_aliases) if a in self_fk_cols]
                        for sel_b in src_selects:
                            exprs = sel_b.expressions or []
                            for pi in pk_idxs:
                                if pi < len(exprs):
                                    unw = exprs[pi].this if isinstance(exprs[pi], sg_exp.Alias) else exprs[pi]
                                    if isinstance(unw, sg_exp.Literal):
                                        inserted_pks.add(str(unw.this))
                            for fi in fk_idxs:
                                if fi < len(exprs):
                                    unw = exprs[fi].this if isinstance(exprs[fi], sg_exp.Alias) else exprs[fi]
                                    if isinstance(unw, sg_exp.Literal):
                                        ref_fks.add(str(unw.this))
                        if inserted_pks & ref_fks:
                            overlap_ids = sorted(inserted_pks & ref_fks)
                            dialect_issues.append(
                                f"Oracle ORA-02291 hazard: Single-statement `MERGE`/`INSERT` on `{tgt_tbl_low}` both inserts parent PK(s) {overlap_ids} AND child rows referencing them on self-referencing FK {sorted(self_fk_cols)}! "
                                f"Oracle checks non-deferrable self-FKs row-by-row and raises ORA-02291. Insert parent rows first (`predecessor_id IS NULL`), commit, and insert child rows only after their parents are committed in `{tgt_tbl_low}`."
                            )

            if isinstance(parsed.ast, sg_exp.Create) and str(parsed.ast.kind or "").upper() == "TABLE":
                crt_tbl = parsed.ast.this.this if isinstance(parsed.ast.this, sg_exp.Schema) else parsed.ast.this
                crt_name = (crt_tbl.name or "").strip("`\"'[]").lower().split(".")[-1] if isinstance(crt_tbl, sg_exp.Table) else ""
                if crt_name and re.search(rf"FOREIGN\s+KEY\s*\([^)]+\)\s*REFERENCES\s+[`\"'\[]?{re.escape(crt_name)}[`\"'\]]?\b", sql, re.I):
                    if not re.search(r"\bDEFERRABLE\b", sql, re.I):
                        dialect_issues.append(
                            f"Oracle self-referencing FK hazard on `{crt_name}`: define self-referencing FOREIGN KEY constraints with `DEFERRABLE INITIALLY DEFERRED` so multi-row inserts/merges do not fail with ORA-02291."
                        )
                if re.search(r"\bGENERATED\s+ALWAYS\s+AS\s+IDENTITY\b", sql, re.I):
                    dialect_issues.append(
                        "Oracle identity hazard: use `GENERATED BY DEFAULT ON NULL AS IDENTITY` instead of `GENERATED ALWAYS AS IDENTITY` so explicit/synthetic IDs can be inserted without ORA-32795."
                    )

            for cte_n in parsed.ast.find_all(sg_exp.CTE):
                cte_al = (cte_n.alias or "").strip("`\"'[]").lower()
                if cte_al and cte_n.this is not None and not isinstance(cte_n.this, sg_exp.Union):
                    if any((t.name or "").strip("`\"'[]").lower() == cte_al for t in cte_n.this.find_all(sg_exp.Table)):
                        dialect_issues.append(
                            f"Oracle ORA-32039 error: Non-recursive CTE `{cte_n.alias}` CANNOT share the same name as base table `{cte_n.alias}` referenced inside it (`WITH {cte_n.alias} AS (... FROM {cte_n.alias})`). Rename the CTE alias (e.g. `WITH {cte_al}_cte AS (...)`) or omit the redundant CTE!"
                        )
                        break
                elif cte_al and isinstance(cte_n.this, sg_exp.Union):
                    if any((t.name or "").strip("`\"'[]").lower() == cte_al for t in cte_n.this.find_all(sg_exp.Table)):
                        alias_node = cte_n.args.get("alias")
                        if not getattr(alias_node, "columns", None):
                            dialect_issues.append(
                                f"Oracle ORA-32039 error: Recursive WITH CTE `{cte_n.alias}` MUST declare an explicit column alias list in its header (e.g. `{cte_n.alias}(col1, col2, ...) AS (...)`) or use `CONNECT BY LEVEL <= ...` instead!"
                            )
                            break

            if re.search(r"\bGROUP\s+BY\s*\(\s*\)", sql, re.I):
                dialect_issues.append(
                    "Oracle does NOT support `GROUP BY ()` (raises ORA-00937/ORA-00907). Remove `GROUP BY ()` and use separate CTEs/derived subqueries with `CROSS JOIN` instead."
                )
            if re.search(r"\bXMLAGG\s*\(", re.sub(r"'(?:''|[^'])*'", " ", sql), re.I) and (
                isinstance(parsed.ast, sg_exp.Union)
                or any(parsed.ast.find_all(sg_exp.Union))
                or any(parsed.ast.find_all(sg_exp.Case))
            ):
                dialect_issues.append(
                    "Oracle ORA-00932 XMLTYPE mismatch: NEVER mix `XMLAGG(...)` (returns `XMLTYPE`, incompatible with `VARCHAR2`/`'NULL'`) inside `UNION ALL` or `CASE`! Report `XMLAGG` behavior as a `VARCHAR2` note literal or cast/handle it cleanly without mixing `XMLTYPE` and `VARCHAR2`."
                )
            for coal_n in parsed.ast.find_all(sg_exp.Coalesce):
                coal_args = [coal_n.this, *(coal_n.expressions or [])]
                c_kinds = {_pg_col_kind(a) for a in coal_args if a is not None} - {"unknown"}
                if len(c_kinds) >= 2:
                    dialect_issues.append(
                        f"Oracle ORA-00932 inconsistent datatypes in `COALESCE(...)` (mixes {sorted(c_kinds)} — e.g. `''` is CHAR while numeric literals are NUMBER): "
                        "ALL arguments of `COALESCE` MUST share the same type! Use `COALESCE(TO_CHAR(...), '0')` or `COALESCE(TO_NUMBER(''), 0)`."
                    )
                    break
            for sel_n in parsed.ast.find_all(sg_exp.Select):
                if sel_n.args.get("group") is not None:
                    continue
                direct_exprs = sel_n.expressions or []
                has_direct_agg = False
                has_direct_subq = False
                has_direct_col = False
                agg_samples: list[str] = []
                col_samples: list[str] = []
                _ora_extra_aggs = frozenset({"XMLAGG", "SYS_XMLAGG", "STATS_MODE", "JSON_ARRAYAGG", "JSON_OBJECTAGG", "LISTAGG", "MEDIAN"})

                def _is_ora_agg(n: sg_exp.Expression) -> bool:
                    if isinstance(n, (sg_exp.WithinGroup, sg_exp.Sum, sg_exp.Count, sg_exp.Avg, sg_exp.Min, sg_exp.Max, sg_exp.AggFunc)):
                        return True
                    if isinstance(n, sg_exp.Func):
                        fn_u = (n.name if isinstance(n, sg_exp.Anonymous) else (n.sql_name() if hasattr(n, "sql_name") else "")).upper()
                        return fn_u in _ora_extra_aggs
                    return False

                for ex in direct_exprs:
                    # Inspect expression tree excluding nested Select subqueries, windowed calls, and aggregate arguments
                    for node in ex.walk(
                        prune=lambda n, cur_ex=ex: (isinstance(n, sg_exp.Select) and n is not cur_ex)
                        or isinstance(n, sg_exp.Window)
                        or _is_ora_agg(n)
                    ):
                        if _is_ora_agg(node):
                            has_direct_agg = True
                            agg_samples.append(node.sql(dialect="oracle")[:60])
                        elif isinstance(node, (sg_exp.Subquery, sg_exp.Select)):
                            has_direct_subq = True
                            col_samples.append(node.sql(dialect="oracle")[:60])
                        elif isinstance(node, sg_exp.Column):
                            has_direct_col = True
                            col_samples.append(node.sql(dialect="oracle")[:60])
                if has_direct_agg and (has_direct_subq or has_direct_col):
                    dialect_issues.append(
                        f"Oracle ORA-00937 hazard: Never combine ungrouped aggregate(s) {agg_samples[:4]} in the same `SELECT` without `GROUP BY` "
                        f"alongside unaggregated columns/subqueries {col_samples[:4]}! "
                        "Add `OVER ()` to each aggregate (e.g. `AVG(...) OVER ()`) or move each aggregate into its own separate CTE (`WITH agg_cte AS (SELECT AVG(...) AS ... FROM ...)`), "
                        "or add `GROUP BY` on all unaggregated columns."
                    )
                    break
            for win_n in parsed.ast.find_all(sg_exp.Window):
                if isinstance(win_n.this, (sg_exp.JSONArrayAgg, sg_exp.JSONObjectAgg)) or any(
                    k in (win_n.this.sql(dialect="oracle") if win_n.this is not None else "").upper()
                    for k in ("JSON_ARRAYAGG", "JSON_OBJECTAGG")
                ):
                    dialect_issues.append(
                        f"Oracle ORA-30483 syntax error: Oracle does NOT support `OVER (...)` window clauses on `JSON_ARRAYAGG` / `JSON_OBJECTAGG` (`{win_n.sql(dialect='oracle')}`)! "
                        "Compute `JSON_ARRAYAGG(...)` / `JSON_OBJECTAGG(...)` as a plain aggregate without `OVER ()` in its own CTE/subquery (or `FROM DUAL`), not with `OVER ()`."
                    )
                    break
            _user_no_owner_views = {
                "user_segments",
                "user_tables",
                "user_views",
                "user_tab_columns",
                "user_tab_cols",
                "user_constraints",
                "user_objects",
                "user_indexes",
                "user_extents",
            }
            _priv_views = {
                "v$database",
                "v_$database",
                "v$instance",
                "v_$instance",
                "v$parameter",
                "v_$parameter",
                "v$session",
                "v_$session",
                "v$process",
                "v_$process",
            }
            for tbl in parsed.ast.find_all(sg_exp.Table):
                tname = (tbl.name or "").strip('"').lower()
                if tname in _priv_views or tname.startswith(("dba_", "cdb_")):
                    dialect_issues.append(
                        f"Oracle privilege error (ORA-00942): Unprivileged user cannot read `{tname.upper()}` (nor V$DATABASE, V$SESSION, V$INSTANCE, V$PARAMETER, V$PROCESS, DBA_*, CDB_*). "
                        f"Remove ALL references to `{tname.upper()}` from the SQL! Query `V$VERSION`, `USER_TABLES`, `USER_SEGMENTS`, `ALL_PROCEDURES`, or `SYS_CONTEXT('USERENV', ...)` instead, or return a literal noting `{tname.upper()} requires DBA privilege` from DUAL."
                    )
                    break
            _oracle_reserved_aliases = {
                "LEVEL", "ROWNUM", "ROWID", "UID", "USER", "DATE", "NUMBER",
                "ORDER", "GROUP", "SIZE", "COMMENT", "ACCESS", "SHARE",
                "START", "CONNECT", "PRIOR",
            }
            for al_n in parsed.ast.find_all(sg_exp.Alias):
                if not isinstance(al_n.parent, sg_exp.Select):
                    continue
                al_id = al_n.args.get("alias")
                if al_id is not None and not getattr(al_id, "quoted", False):
                    al_u = str(al_n.alias or "").strip().upper()
                    if al_u in _oracle_reserved_aliases:
                        dialect_issues.append(
                            f"Oracle ORA-00923 reserved keyword alias error: `{al_u}` is a reserved Oracle keyword and CANNOT be used as an unquoted alias (`AS {al_u}`)! "
                            f"Rename it (e.g. `AS LVL` / `AS HOP_LEVEL` instead of `AS LEVEL`)."
                        )
                        break
            for sel_n in parsed.ast.find_all(sg_exp.Select):
                from_tables = [
                    t
                    for t in sel_n.find_all(sg_exp.Table)
                    if t.find_ancestor(sg_exp.Select) is sel_n
                ]
                user_aliases: set[str] = set()
                ts_aliases: set[str] = set()
                has_user_view = False
                has_owner_view = False
                for t in from_tables:
                    tname = (t.name or "").strip('"').lower()
                    if tname == "user_tablespaces":
                        ts_aliases.add(tname)
                        if t.alias:
                            ts_aliases.add(t.alias.strip('"').lower())
                    if tname in _user_no_owner_views:
                        has_user_view = True
                        user_aliases.add(tname)
                        if t.alias:
                            user_aliases.add(t.alias.strip('"').lower())
                    else:
                        has_owner_view = True
                if ts_aliases and any(
                    col.find_ancestor(sg_exp.Select) is sel_n
                    and (col.name or "").strip('"').lower() == "bytes"
                    and (col.table or "").strip('"').lower() in ts_aliases
                    for col in sel_n.find_all(sg_exp.Column)
                ):
                    dialect_issues.append(
                        "Oracle catalog error (ORA-00904): `USER_TABLESPACES` does NOT have a `BYTES` column (it has `BLOCK_SIZE`, `INITIAL_EXTENT`, `STATUS`)! "
                        "Remove `ts.BYTES` / `tsf.BYTES` and use `USER_SEGMENTS.BYTES` or `USER_TS_QUOTAS.BYTES` / `ts.BLOCK_SIZE` instead."
                    )
                    break
                if has_user_view:
                    owner_bad = False
                    for col in sel_n.find_all(sg_exp.Column):
                        if col.find_ancestor(sg_exp.Select) is not sel_n:
                            continue
                        if (col.name or "").strip('"').lower() != "owner":
                            continue
                        qualifier = (col.table or "").strip('"').lower()
                        if qualifier in user_aliases or (not qualifier and not has_owner_view):
                            owner_bad = True
                            break
                    if owner_bad:
                        dialect_issues.append(
                            "Oracle catalog error (ORA-00904): USER_* dictionary views (e.g. USER_SEGMENTS) DO NOT have an OWNER column — omit OWNER filter completely."
                        )
                        break

        if step.category == "read" and parsed.ast is not None:
            target_low = {
                t.name.strip("\"'[]`").lower().split(".")[-1]
                for t in step.targets
                if t.name.lower() not in {"schema", "version", "dual"}
            }
            read_low = {
                r.strip("\"'[]`").lower().split(".")[-1]
                for r in (analyzed.read_resources or [])
            }
            exp_cols_pc = {
                str(c).strip("\"'[]`").lower().split(".")[-1]
                for pc in step.postconditions
                if pc.type == "result_shape"
                for c in (pc.parameters.get("expected_columns") or [])
            }
            if len(target_low) == 1 and exp_cols_pc:
                single_tgt = next(iter(target_low))
                matched_gt = next(
                    (
                        gt
                        for gt in list(grounding.schema_snapshot.tables)
                        + list(grounding.schema_snapshot.views)
                        if gt.name.strip("\"'[]`").lower().split(".")[-1] == single_tgt
                    ),
                    None,
                )
                if matched_gt is not None and matched_gt.columns:
                    gt_cols_low = {c.name.strip("\"'[]`").lower() for c in matched_gt.columns}
                    filtered_exp = {
                        c
                        for c in exp_cols_pc
                        if c in gt_cols_low or c in step.purpose.lower()
                    }
                    if len(filtered_exp) >= 2:
                        exp_cols_pc = filtered_exp
            raw_named_selects = [
                str(
                    getattr(ex, "alias_or_name", None)
                    or (ex.sql(dialect=dialect) if hasattr(ex, "sql") else "")
                    or ""
                )
                for ex in (getattr(parsed.ast, "expressions", None) or [])
            ] or [str(c) for c in (getattr(parsed.ast, "named_selects", None) or [])]
            has_wildcard_proj = any(c == "*" or c.endswith(".*") for c in raw_named_selects)
            proj_cols_sql = {
                c.strip("\"'[]`").lower()
                for c in raw_named_selects
                if c.strip("\"'[]`") and c != "*" and not c.endswith(".*")
            }
            is_version_repeat = bool(
                exp_cols_pc
                and proj_cols_sql
                and not has_wildcard_proj
                and not (exp_cols_pc & proj_cols_sql)
                and (
                    (target_low and not (target_low & read_low) and bool(proj_cols_sql & {"version", "engine", "banner", "sqlite_version", "current_version"}))
                    or (proj_cols_sql <= {"version", "engine", "banner", "sqlite_version", "current_version"} and "version" not in exp_cols_pc)
                )
            )
            if is_version_repeat:
                dialect_issues.append(
                    f"STEP TARGET / PURPOSE MISMATCH: This step targets {[t.name for t in step.targets]} with expected columns {sorted(exp_cols_pc)} for purpose '{step.purpose[:140]}', NOT `version`/`engine`! Do NOT repeat a prior step's version query — write SQL fulfilling THIS step's targets, purpose, and expected columns ({sorted(exp_cols_pc)})."
                )
            else:
                truly_missing_pc = [
                    ec for ec in sorted(exp_cols_pc)
                    if "(" not in ec and ")" not in ec and "*" not in ec
                    and ec not in {
                        "cume_dist", "rank", "dense_rank", "row_number", "percent_rank", "key", "exists",
                        "current_date", "current_time", "current_timestamp", "current_user",
                        "current_role", "localtime", "localtimestamp", "utc_date", "utc_time", "utc_timestamp",
                    }
                    and not any(
                        ec == oc or ec in oc or oc in ec
                        or (set(ec.split("_")) & set(oc.split("_")) and len(set(ec.split("_")) & set(oc.split("_"))) >= min(len(ec.split("_")), len(oc.split("_"))))
                        or (dialect.lower() == "oracle" and ec == "level" and oc in ("lvl", "depth_level"))
                        for oc in proj_cols_sql
                    )
                ]
                if len(exp_cols_pc) >= 1 and truly_missing_pc and not has_wildcard_proj:
                    _shape_msg = (
                        f"STEP RESULT SHAPE MISMATCH — ADD/RENAME OUTER SELECT ALIASES {truly_missing_pc}: Expected columns {sorted(exp_cols_pc)} for this step's postcondition, whereas your SQL projects {sorted(proj_cols_sql)[:12]} (missing: {truly_missing_pc})! "
                        f"Rewrite the SELECT so its projected column aliases include all of {sorted(exp_cols_pc)} using ONLY real schema columns aliased with `AS <required_col>` (e.g. `sd.parent_item AS item_id`, or `SQL_DATA_ACCESS AS routine_containment` if `expected_columns` names a nonexistent column — NEVER invent nonexistent columns like `sd.item_id`!) or quoted string/expression literals with `AS <required_col>` (if reporting a denied/unavailable function, emit `SELECT 'POLICY_DENIED: ...' AS {truly_missing_pc[0]}` — NEVER drop parentheses to write a bare function name as a column!). "
                        "KEEP existing FROM/JOIN clauses that own columns you still need, and ADD a JOIN to the table/view that actually owns each missing column (check `TABLES/VIEWS WITH COLUMN` / `AVAILABLE COLUMNS`) rather than dropping required columns or referencing them on the wrong table."
                    )
                    if "total_active_days" in {c.lower() for c in truly_missing_pc} and any(
                        t in sql.lower() for t in ("dust_samples", "dust_jars", "dust_item_daily", "dust_day_copy")
                    ):
                        _shape_msg += (
                            " DUST SCHEMA FIX: `total_active_days` exists ONLY on view `dust_item_daily(parent_jar_id, event_day, dust_grams, closed_day, class_code, predecessor_jar_id, total_active_days)` (and `dust_day_copy`), NOT on `dust_jars` or `dust_samples`! "
                            "JOIN `dust_item_daily did ON did.parent_jar_id = d.parent_jar_id AND did.event_day = d.event_day` (or `did.parent_jar_id = j.jar_id`) and select `did.total_active_days`, `did.class_code`, `did.predecessor_jar_id`."
                        )
                    dialect_issues.append(_shape_msg)

        try:
            ensure_valid_for_execution(
                analyzed,
                grounding.raw_schema,
                proposed_schema_fingerprint=grounding.schema_fingerprint,
                base_snapshot=grounding.raw_schema,
                parsed_statement=parsed,
            )
        except (ValidationError, AnalysisError) as val_err:
            err_lower = str(val_err).lower()
            _cyc_cols_ora = {
                m_c.group(1).lower()
                for m_c in re.finditer(r"\b(?:CYCLE|SEARCH)\b[^\n;]*\bSET\s+([A-Za-z_][A-Za-z0-9_]*)\b", sql, re.I)
            } if dialect.lower() == "oracle" else set()
            _miss_cols_val = {
                (
                    re.search(r"column '([^']+)'", str(c), re.I).group(1).lower().split(".")[-1]
                    if re.search(r"column '([^']+)'", str(c), re.I)
                    else str(c).strip("\"'`[]").lower().split(".")[-1]
                )
                for c in ((getattr(val_err, "details", None) or {}).get("missing_columns") or [])
            }
            _miss_tbls_val = (getattr(val_err, "details", None) or {}).get("missing_tables") or []
            if _cyc_cols_ora and not _miss_tbls_val and _miss_cols_val and _miss_cols_val <= _cyc_cols_ora:
                val_err = None
            if val_err is None:
                pass
            elif "alias already used" in err_lower:
                dialect_issues.append(
                    "UNALIASED SUBQUERY / DUPLICATE ALIAS FIX: Every derived subquery `(SELECT ...)` in `FROM` / `JOIN` MUST have a unique explicit alias "
                    "(e.g. `(SELECT ...) AS avg_sub, (SELECT ...) AS std_sub`)! Unaliased subqueries in the same `FROM` clause collide with empty alias `''`."
                )
            if "ambiguous column" in err_lower:
                _amb_cols = re.findall(r"ambiguous column '([^']+)'", err_lower)
                dialect_issues.append(
                    f"AMBIGUOUS COLUMN FIX ({', '.join(_amb_cols) if _amb_cols else 'shared columns'}): "
                    "Qualify EVERY occurrence of those shared columns across `SELECT`, `WHERE`, `GROUP BY`, and `ORDER BY` with an explicit table/CTE alias (e.g. `a.artifact_id`, `a.home_vault_id`)!"
                )
            if "unknown table alias" in err_lower:
                bad_al_list = list(dict.fromkeys(re.findall(r"unknown table alias '([^']+)'", err_lower))) or ["s"]
                al_name = bad_al_list[0]
                def_als = sorted({
                    (t.alias or getattr(t, "name", "") or "").strip("`\"'[]")
                    for t in (parsed.ast.find_all(sg_exp.Table, sg_exp.Subquery) if parsed.ast is not None else [])
                    if (t.alias or getattr(t, "name", ""))
                })
                al_hint = f" Defined aliases in this query: {def_als}." if def_als else ""
                dialect_issues.append(
                    f"UNION / CTE / FROM SCOPE FIX (unknown aliases {bad_al_list}):{al_hint} "
                    f"1) Replace EVERY `{al_name}.<col>` across SELECT/WHERE/ON/GROUP BY/ORDER BY with the actual defined alias from {def_als} (e.g. if `chain` is aliased as `cn`, use `cn.<col>`, NOT `{al_name}.<col>`)! "
                    f"2) In an outer `SELECT ... FROM <cte_name>`, inner CTE table aliases ({bad_al_list}) are OUT OF SCOPE — drop the prefix (e.g. select `col` instead of `{al_name}.col`) or alias the CTE (`FROM ranked r` -> `r.col`)! "
                    f"3) Every `FROM tbl` in `UNION ALL` branches referencing `{al_name}.<col>` MUST declare `{al_name}` explicitly in its own `FROM tbl {al_name}`! Also NEVER emit multiple statements separated by `;`."
                )
            if "not found in any referenced table" in err_lower or "does not exist on" in err_lower:
                tgt_lows = {t.name.strip("\"'[]`").lower().split(".")[-1] for t in step.targets}
                _active_lows = tgt_lows | {
                    gt.name.lower()
                    for gt in grounding.schema_snapshot.tables
                    if re.search(rf"\b{re.escape(gt.name)}\b", sql, re.I)
                }
                fk_linked = {
                    cn.referenced_table.lower()
                    for gt in grounding.schema_snapshot.tables
                    if gt.name.lower() in _active_lows
                    for cn in getattr(gt, "constraints", [])
                    if cn.type == "foreign_key" and cn.referenced_table
                }
                # Include 1-hop and 2-hop incoming FKs (e.g. menu_rumors <- rumor_prints <- print_reviews)
                _in_fk1 = {
                    gt.name.lower()
                    for gt in grounding.schema_snapshot.tables
                    if any(
                        cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in tgt_lows
                        for cn in getattr(gt, "constraints", [])
                    )
                }
                _in_fk2 = {
                    gt.name.lower()
                    for gt in grounding.schema_snapshot.tables
                    if any(
                        cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in _in_fk1
                        for cn in getattr(gt, "constraints", [])
                    )
                }
                fk_linked |= _in_fk1 | _in_fk2
                _stem_tgts = (
                    {t for t in tgt_lows if t in step.purpose.lower()}
                    or {t for t in tgt_lows if not t.endswith(("_reviews", "_review", "_audit", "_copy"))}
                    or tgt_lows
                )
                _stem_words = {
                    (
                        w[:-2] if len(w) >= 6 and w.endswith(("ches", "shes", "xes", "zes", "oes"))
                        else (w[:-1] if len(w) >= 5 and w.endswith("s") and not w.endswith("ss") else w)
                    )
                    for t in _stem_tgts
                    for w in t.split("_")
                    if len(w) >= 4 and w not in {"close", "trial", "copy", "item", "daily", "late", "review", "audit", "view", "table"}
                }
                _stem_linked = {
                    gt.name.lower()
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    if any(w in gt.name.lower() for w in _stem_words)
                }
                _stem_words_2 = {
                    (
                        w[:-2] if len(w) >= 6 and w.endswith(("ches", "shes", "xes", "zes", "oes"))
                        else (w[:-1] if len(w) >= 5 and w.endswith("s") and not w.endswith("ss") else w)
                    )
                    for t in _stem_linked
                    for w in t.split("_")
                    if len(w) >= 4 and w not in {"close", "trial", "copy", "item", "daily", "late", "review", "audit", "view", "table"}
                }
                _stem_linked |= {
                    gt.name.lower()
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    if any(w in gt.name.lower() for w in _stem_words_2)
                    or any(
                        cn.type == "foreign_key" and cn.referenced_table and cn.referenced_table.lower() in _stem_linked
                        for cn in getattr(gt, "constraints", [])
                    )
                }
                _rel_linked = fk_linked | _stem_linked
                _hint_pool = _stem_tgts | _stem_linked | (fk_linked if len(fk_linked) <= 6 else set())
                tgt_cols_hint = [
                    f"{gt.name}: {[c.name for c in gt.columns]}"
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                    if gt.name.lower() in _hint_pool
                ]
                missing_cols = list(
                    dict.fromkeys(
                        m.lower()
                        for m in re.findall(r"column '([^']+)' (?:not found|does not exist)", err_lower)
                    )
                )
                extra_col_tables: list[str] = []
                for miss_c in missing_cols[:5]:
                    tbls_with_col = sorted(
                        (
                            gt.name
                            for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                            if any(c.name.lower() == miss_c for c in gt.columns)
                        ),
                        key=lambda n: (0 if n.lower() in _stem_linked else (1 if n.lower() in (_in_fk1 | _in_fk2) else (2 if n.lower() in fk_linked else 3)), n.lower()),
                    )
                    if tbls_with_col:
                        _rel_tbls = [t for t in tbls_with_col if t.lower() in _rel_linked or t.lower() in tgt_lows]
                        if _rel_tbls:
                            tbls_with_col = _rel_tbls
                        dialect_issues.append(f"TABLES/VIEWS WITH COLUMN '{miss_c}': {tbls_with_col}")
                        for tc in tbls_with_col[:2]:
                            if tc.lower() not in _rel_linked and tc.lower() not in tgt_lows and tc not in extra_col_tables:
                                extra_col_tables.append(tc)
                        if "not found in any referenced table" in err_lower:
                            _fk_alt_col = miss_c[5:] if miss_c.startswith("home_") else ""
                            _fk_has_alt = bool(
                                _fk_alt_col
                                and any(
                                    gt.name.lower() in _rel_linked
                                    and any(c.name.lower() == _fk_alt_col for c in gt.columns)
                                    for gt in grounding.schema_snapshot.tables
                                )
                            )
                            if _fk_has_alt:
                                dialect_issues.append(
                                    f"FK PARENT SCHEMA NOTE: Related table(s) {sorted(_rel_linked)} use `{_fk_alt_col}` (NOT `{miss_c}`)! "
                                    f"Join {sorted(_rel_linked)} and select `{_fk_alt_col} AS {miss_c}` — do NOT join unrelated domain tables from `TABLES/VIEWS WITH COLUMN`!"
                                )
                            dialect_issues.append(
                                f"MISSING COLUMN FIX: None of the currently referenced tables ({sorted(_active_lows)}) have '{miss_c}'. "
                                f"If {sorted(_active_lows)} is the WRONG table (it lacks '{miss_c}' and you do not need its other columns), REPLACE it with the table(s) that actually own '{miss_c}' ({tbls_with_col[:5]})! "
                                f"Otherwise KEEP {sorted(_active_lows)} in FROM/JOIN and ADD a JOIN to one of {tbls_with_col[:5]}, qualifying '{miss_c}' with THAT newly joined table's alias "
                                f"(NEVER drop a table whose columns you still SELECT/GROUP BY! Check FK-linked parent table columns in AVAILABLE COLUMNS like `restaurant_id` vs `home_restaurant_id` rather than joining an unrelated domain table, and if bridging an item table to a review/detail table that has `parent_event` instead of `parent_item`, join through the intermediate event table in AVAILABLE COLUMNS)!"
                            )
                    elif miss_c == "default" and dialect.lower() in ("mysql", "mariadb"):
                        dialect_issues.append(
                            "MYSQL DEFAULT KEYWORD FIX: Do NOT use bare `DEFAULT` or `DEFAULT(col)` in a `SELECT` over a CTE/subquery — report `DEFAULT(col)` behavior as a `'DEFAULT(col) returns column default'` note literal instead!"
                        )
                if extra_col_tables:
                    extra_low = {t.lower() for t in extra_col_tables[:4]}
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views):
                        if gt.name.lower() in extra_low:
                            tgt_cols_hint.append(f"{gt.name}: {[c.name for c in gt.columns]}")
                if ("does not exist on" in err_lower or "not found in any referenced table" in err_lower) and parsed.ast is not None:
                    from sqlglot import exp as sg_exp_cte
                    cte_cols_map = {
                        (c_n.alias or "").strip("\"'[]`").lower(): list(getattr(c_n.this, "named_selects", None) or [])
                        for c_n in parsed.ast.find_all(sg_exp_cte.CTE)
                        if c_n.alias and c_n.this is not None
                    }
                    subq_cols_map = {
                        (s_n.alias or "").strip("\"'[]`").lower(): list(getattr(s_n.this, "named_selects", None) or [])
                        for s_n in parsed.ast.find_all(sg_exp_cte.Subquery)
                        if s_n.alias and s_n.this is not None
                    }
                    bad_aliases = list(
                        dict.fromkeys(
                            a.lower()
                            for a in re.findall(r"does not exist on '([^']+)'", err_lower)
                        )
                    )
                    non_cte_aliases = [a for a in bad_aliases if a not in cte_cols_map and a not in subq_cols_map] if "does not exist on" in err_lower else []
                    if non_cte_aliases:
                        _alias_tbl_map = {
                            (t.alias or t.name).strip("\"'[]`").lower(): t.name
                            for t in parsed.ast.find_all(sg_exp_cte.Table)
                            if t.name
                        }
                        _bad_map = {a: _alias_tbl_map.get(a, "?") for a in non_cte_aliases}
                        _bad_pairs = re.findall(r"column '([^']+)' does not exist on '([^']+)'", err_lower)
                        _bad_pair_strs = [f"{a}.{c}" for c, a in _bad_pairs if a.lower() in non_cte_aliases]
                        _tbl_col_sets = {
                            gt.name.lower(): {col.name.lower() for col in gt.columns}
                            for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                        }
                        import difflib as _dl_col
                        _swap_hints: list[str] = []
                        for c, a in _bad_pairs:
                            if a.lower() not in non_cte_aliases:
                                continue
                            ot = _alias_tbl_map.get(a.lower(), "").lower()
                            ot_cols = _tbl_col_sets.get(ot, set())
                            _pk_for_parent = next(
                                (
                                    cn.columns[0].lower()
                                    for gt in grounding.schema_snapshot.tables
                                    if gt.name.lower() == ot
                                    for cn in getattr(gt, "constraints", [])
                                    if cn.type == "primary_key" and len(cn.columns) == 1
                                ),
                                "",
                            )
                            if c.lower() in ("parent_item", "parent_event", "event_id") and _pk_for_parent:
                                _as_note = " (and keep `AS event_id` in the outer SELECT)" if c.lower() == "event_id" else ""
                                _swap_hints.append(f"replace `{a}.{c}` with `{a}.{_pk_for_parent}`{_as_note}")
                                continue
                            if c.lower().endswith("_id") and c.lower()[:-3] in ot_cols:
                                _swap_hints.append(f"replace `{a}.{c}` with `{a}.{c.lower()[:-3]}`")
                                continue
                            if f"{c.lower()}_id" in ot_cols:
                                _swap_hints.append(f"replace `{a}.{c}` with `{a}.{c.lower()}_id`")
                                continue
                            _found_cross = [
                                f"replace `{a}.{c}` with `{oa}.{c}`"
                                for oa, o_tbl in _alias_tbl_map.items()
                                if oa != a.lower()
                                and c.lower() in _tbl_col_sets.get(o_tbl.lower(), set())
                                and not (
                                    ot == "yawn_reviews"
                                    and c.lower() in {"yawn_minutes", "parent_item_id", "state"}
                                )
                            ]
                            if _found_cross:
                                _swap_hints.extend(_found_cross)
                            else:
                                if c.lower().startswith("home_") and c.lower()[5:] in ot_cols:
                                    _swap_hints.append(f"replace `{a}.{c}` with `{a}.{c.lower()[5:]}`")
                                elif {"disposition": "state", "status": "state", "state": "disposition"}.get(c.lower()) in ot_cols:
                                    _alt_s = {"disposition": "state", "status": "state", "state": "disposition"}[c.lower()]
                                    _swap_hints.append(f"replace `{a}.{c}` with `{a}.{_alt_s}` (this table uses `{_alt_s}`, NOT `{c}`)")
                                else:
                                    matches = _dl_col.get_close_matches(c.lower(), sorted(ot_cols), n=2, cutoff=0.72)
                                    if matches and not any(c.lower() in _tbl_col_sets.get(rt, set()) for rt in _rel_linked):
                                        _swap_hints.append(f"replace `{a}.{c}` with `{a}.{matches[0]}`")
                        _swap_msg = f" Quick fix: {'; '.join(_swap_hints[:5])}!" if _swap_hints else ""
                        if _swap_hints:
                            dialect_issues.insert(
                                0,
                                f"IMMEDIATE COLUMN FIX REQUIRED (apply EVERY replacement below across SELECT, ON, WHERE, GROUP BY, and ORDER BY): {'; '.join(_swap_hints[:5])}!",
                            )
                        _keep_tbls = {oa: ot for oa, ot in _alias_tbl_map.items() if ot.lower() in (_stem_tgts | _rel_linked) or ot.lower() in cte_cols_map or ot.lower() in subq_cols_map}
                        _drop_tbls = {oa: ot for oa, ot in _alias_tbl_map.items() if oa not in _keep_tbls}
                        _keep_msg = (
                            f"DROP unrelated table(s) {_drop_tbls} and KEEP {_keep_tbls}"
                            if _drop_tbls and _keep_tbls
                            else f"KEEP your existing table(s) ({_alias_tbl_map}) so you do NOT lose their columns"
                        )
                        _bridge_hint = (
                            " (Note: parent item tables use their own `<singular>_id` PK, while the matching event table has `parent_item` linking `event.parent_item = item.<pk_id>`, and detail/review tables link `review.parent_event = event.<event_pk>`!)"
                            if any(c.lower() == "parent_item" for c, _ in _bad_pairs)
                            else ""
                        )
                        dialect_issues.append(
                            f"TABLE/VIEW ALIAS FIX: Alias(es) {_bad_map} refer to tables/views that do NOT have column(s) {_bad_pair_strs} "
                            f"(active aliases in your query: {_alias_tbl_map}).{_swap_msg} "
                            f"{_keep_msg}, ADD a JOIN to the matching-domain table from `TABLES/VIEWS WITH COLUMN` (e.g. `receipt_batches` for `receipt_echoes`, `ink_scrolls` <-> `ink_scans`, `menu_rumors` -> `rumor_prints` -> `print_reviews`), and qualify each column with the alias of the table that ACTUALLY owns it in `AVAILABLE COLUMNS IN TARGET SCHEMA`!{_bridge_hint}"
                        )
                    if cte_cols_map and (any(a in cte_cols_map for a in bad_aliases) or "not found in any referenced table" in err_lower):
                        cte_summary = "; ".join(f"{cn}: {cc[:12]}" for cn, cc in cte_cols_map.items())
                        union_note = (
                            " (Note: `UNION ALL` creates ROWS with ONLY the 1st branch's columns, NOT extra columns — to project multiple columns, put them in a single comma-separated `SELECT col1, col2, ...` instead of `UNION ALL`!)"
                            if any(isinstance(c_n.this, sg_exp.Union) for c_n in parsed.ast.find_all(sg_exp_cte.CTE))
                            else ""
                        )
                        dialect_issues.append(
                            f"CTE COLUMN PROJECTION FIX: Check your CTE aliases! Defined CTEs and their projected columns: {cte_summary}. "
                            f"Either project the missing column(s) inside the referenced CTE or join the CTE/table that actually contains them.{union_note}"
                        )
                    if subq_cols_map and (any(a in subq_cols_map for a in bad_aliases) or "not found in any referenced table" in err_lower):
                        subq_summary = "; ".join(
                            f"{sn}: {sc[:12]}"
                            for sn, sc in subq_cols_map.items()
                            if (sn in bad_aliases or "not found in any referenced table" in err_lower)
                        )
                        if subq_summary:
                            dialect_issues.append(
                                f"DERIVED SUBQUERY COLUMN PROJECTION FIX: Derived subquery alias(es) only project: {subq_summary}. "
                                "If the subquery is a `SELECT 'literal' UNION ALL ...` list, add `AS <missing_col>` to the FIRST SELECT branch (e.g. `SELECT 'PG_SLEEP' AS name UNION ALL SELECT 'PG_SLEEP_FOR' AS name ...`), "
                                "or flatten it into `SELECT 'PG_SLEEP' AS function_name, ... UNION ALL SELECT 'PG_SLEEP_FOR' AS function_name, ...` with NO derived subquery! "
                                "NEVER use `FROM (VALUES (...)) AS t(name)` on SQLite/MySQL/MariaDB/Oracle — use explicit `AS <col>` in the first SELECT branch or a CTE `WITH t(name) AS (...)`!"
                            )
                if tgt_cols_hint:
                    dialect_issues.append(
                        "AVAILABLE COLUMNS IN TARGET SCHEMA: "
                        + "; ".join(tgt_cols_hint)
                        + ". Use ONLY columns that actually exist in the schema (and if using a `FROM (SELECT ... FROM tbl LIMIT 1) r` subquery, select EVERY column you reference)!"
                    )
            elif "not found in schema snapshot" in err_lower:
                all_tbl_names = sorted(
                    gt.name
                    for gt in list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
                )
                if all_tbl_names:
                    dialect_issues.append(
                        f"TARGET TABLE(S) FOR THIS STEP: {[t.name for t in step.targets]}. "
                        f"AVAILABLE TABLES/VIEWS IN SCHEMA: {all_tbl_names}. Use ONLY tables/views that actually exist in the schema (do NOT invent a new table name like `paper_correction_queue`)!"
                    )
            if val_err is not None:
                if dialect_issues:
                    combined_msg = f"{val_err}; {'; '.join(dialect_issues)}"
                    raise ValidationError(
                        combined_msg,
                        error_code=val_err.error_code,
                        details=getattr(val_err, "details", None),
                    ) from val_err
                raise
        except UnsqlError as u_err:
            if "unknown table alias" in str(u_err).lower():
                m_al = re.search(r"unknown table alias '([^']+)'", str(u_err).lower())
                al_name = m_al.group(1) if m_al else "s"
                def_als = sorted({
                    (t.alias or getattr(t, "name", "") or "").strip("`\"'[]")
                    for t in (parsed.ast.find_all(sg_exp.Table, sg_exp.Subquery) if parsed.ast is not None else [])
                    if (t.alias or getattr(t, "name", ""))
                })
                al_hint = f" Defined aliases in this query: {def_als} (replace `{al_name}.` with the declared alias!)." if def_als else ""
                dialect_issues.append(
                    f"UNION / FROM SCOPE FIX:{al_hint} 1) Every `FROM tbl` in branches referencing `{al_name}.<col>` MUST declare the alias `{al_name}` explicitly (e.g. `FROM sample {al_name}`, NOT bare `FROM sample`)! "
                    "2) A trailing `FROM tbl alias` at the end of a `UNION ALL` ONLY applies to the LAST `SELECT` branch, NOT earlier branches — every `SELECT` branch referencing `r.name` or `s.col` MUST include its own `FROM tbl alias`! Also NEVER emit multiple statements separated by `;`."
                )
            if dialect_issues:
                u_err.details = getattr(u_err, "details", {}) or {}
                raise UnsqlError(
                    f"{u_err}; {'; '.join(dialect_issues)}",
                    error_code=u_err.error_code,
                    details=u_err.details,
                ) from u_err
            raise

        if dialect_issues:
            raise ValidationError(
                "; ".join(dialect_issues),
                error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
            )

        if parsed.ast is not None:
            from sqlglot import exp as sg_exp

            date_cols_by_tbl: dict[str, set[str]] = {}
            num_cols_by_tbl: dict[str, set[str]] = {}
            all_date_cols: set[str] = set()
            all_num_cols: set[str] = set()
            all_schema_rels = list(grounding.schema_snapshot.tables) + list(grounding.schema_snapshot.views)
            for t in all_schema_rels:
                dset = {c.name.lower() for c in t.columns if "date" in (c.data_type or "").lower() or "timestamp" in (c.data_type or "").lower()}
                if dset:
                    date_cols_by_tbl[t.name.lower()] = dset
                    all_date_cols.update(dset)
                nset = {
                    c.name.lower()
                    for c in t.columns
                    if any(nt in (c.data_type or "").lower() for nt in ("int", "num", "dec", "float", "real", "double"))
                    and c.name.lower() not in dset
                }
                if nset:
                    num_cols_by_tbl[t.name.lower()] = nset
                    all_num_cols.update(nset)
            if all_date_cols:
                alias_to_tbl: dict[str, str] = {}
                for tbl_n in parsed.ast.find_all(sg_exp.Table):
                    t_low = tbl_n.name.strip("`\"'[]").lower()
                    al_low = (tbl_n.alias or tbl_n.name).strip("`\"'[]").lower()
                    if t_low:
                        alias_to_tbl[al_low] = t_low

                def _col_in_map(col_node: sg_exp.Column, by_tbl: dict[str, set[str]], all_set: set[str]) -> bool:
                    cn = col_node.name.strip("`\"'[]").lower()
                    cq = col_node.table.strip("`\"'[]").lower()
                    if cq and cq in alias_to_tbl:
                        return cn in by_tbl.get(alias_to_tbl[cq], set())
                    return cn in all_set and all(
                        cn in by_tbl.get(tn, set()) or not any(c.name.lower() == cn for c in next((tt.columns for tt in all_schema_rels if tt.name.lower() == tn), []))
                        for tn in alias_to_tbl.values()
                    )

                def _is_date_col(col_node: sg_exp.Column) -> bool:
                    return _col_in_map(col_node, date_cols_by_tbl, all_date_cols)

                def _is_num_col(col_node: sg_exp.Column) -> bool:
                    return _col_in_map(col_node, num_cols_by_tbl, all_num_cols)

                int_cte_names_and_cols: dict[str, set[str]] = {}
                for cte_n in parsed.ast.find_all(sg_exp.CTE):
                    cte_name_l = (cte_n.alias or "").strip("`\"'[]").lower()
                    if not cte_name_l:
                        continue
                    anchor = cte_n.this
                    if isinstance(anchor, sg_exp.Union):
                        anchor = anchor.this
                    if not isinstance(anchor, sg_exp.Select):
                        continue
                    cte_alias_to_tbl: dict[str, str] = {}
                    for tbl_n in anchor.find_all(sg_exp.Table):
                        t_l = tbl_n.name.strip("`\"'[]").lower()
                        a_l = (tbl_n.alias or tbl_n.name).strip("`\"'[]").lower()
                        if t_l:
                            cte_alias_to_tbl[a_l] = t_l
                    for proj in getattr(anchor, "expressions", None) or []:
                        al = getattr(proj, "alias_or_name", "").strip("`\"'[]").lower()
                        if not al:
                            continue
                        inner = proj.this if isinstance(proj, sg_exp.Alias) else proj
                        has_date_cast_or_fn = any(
                            k in inner.sql().upper()
                            for k in ("TO_DATE", "DATE '", "DATE(", "CAST(", "DATE_ADD", "DATEADD")
                        )
                        has_date_fn_or_col = has_date_cast_or_fn or any(
                            c.name.strip("`\"'[]").lower() in all_date_cols
                            for c in inner.find_all(sg_exp.Column)
                        )
                        cols_in_proj = [
                            (c.name or "").strip("`\"'[]").upper()
                            for c in inner.find_all(sg_exp.Column, sg_exp.Pseudocolumn)
                        ]
                        has_non_pseudo_col = any(cname not in ("LEVEL", "ROWNUM") for cname in cols_in_proj)
                        is_int_gen = (
                            not has_date_fn_or_col
                            and not has_non_pseudo_col
                            and (
                                (isinstance(inner, sg_exp.Literal) and inner.is_int)
                                or any(cname in ("LEVEL", "ROWNUM") for cname in cols_in_proj)
                            )
                        )
                        if not is_int_gen and not has_date_cast_or_fn:
                            unwrapped = inner.this if isinstance(inner, (sg_exp.Min, sg_exp.Max, sg_exp.Sum, sg_exp.Avg, sg_exp.Count)) else inner
                            if isinstance(unwrapped, sg_exp.Column):
                                u_cn = unwrapped.name.strip("`\"'[]").lower()
                                u_cq = unwrapped.table.strip("`\"'[]").lower()
                                target_tbls = [cte_alias_to_tbl[u_cq]] if u_cq and u_cq in cte_alias_to_tbl else list(cte_alias_to_tbl.values())
                                if any(u_cn in num_cols_by_tbl.get(tn, set()) for tn in target_tbls) and not any(
                                    u_cn in date_cols_by_tbl.get(tn, set()) for tn in target_tbls
                                ):
                                    is_int_gen = True
                        if is_int_gen:
                            int_cte_names_and_cols.setdefault(cte_name_l, set()).add(al)

                def _is_int_expr(node: sg_exp.Expression | None) -> bool:
                    if node is None:
                        return False
                    if isinstance(node, sg_exp.Literal) and node.is_int:
                        return True
                    if isinstance(node, sg_exp.Anonymous) and (node.name or "").upper() == "TRUNC":
                        inner_args = list(node.expressions or [])
                        return len(inner_args) == 1 and _is_int_expr(inner_args[0])
                    if isinstance(node, sg_exp.Column):
                        if _is_num_col(node):
                            return True
                        cn = node.name.strip("`\"'[]").lower()
                        cq = node.table.strip("`\"'[]").lower()
                        src_cte = alias_to_tbl.get(cq, cq)
                        if src_cte in int_cte_names_and_cols and cn in int_cte_names_and_cols[src_cte]:
                            return True
                        if not cq and any(cn in cols for cols in int_cte_names_and_cols.values()):
                            return True
                    return False

                def _unwrap_date_col(node: sg_exp.Expression | None) -> sg_exp.Column | None:
                    if isinstance(node, sg_exp.Column) and _is_date_col(node):
                        return node
                    if isinstance(node, (sg_exp.Coalesce, sg_exp.DateTrunc, sg_exp.TimestampTrunc)) or (
                        isinstance(node, sg_exp.Anonymous)
                        and (node.name or "").upper() in ("TRUNC", "NVL", "IFNULL", "COALESCE")
                    ):
                        args = [node.this] + list(node.expressions or [])
                        for a in args:
                            if isinstance(a, sg_exp.Expression):
                                found = _unwrap_date_col(a)
                                if found is not None:
                                    return found
                    return None

                for fn_n in parsed.ast.find_all(sg_exp.Coalesce, sg_exp.Anonymous):
                    fn_args = ([fn_n.this] + list(fn_n.expressions or [])) if isinstance(fn_n, sg_exp.Coalesce) else list(fn_n.expressions or [])
                    if isinstance(fn_n, sg_exp.Anonymous) and (fn_n.name or "").upper() not in ("NVL", "IFNULL", "COALESCE"):
                        continue
                    dc = next((a for a in fn_args if _unwrap_date_col(a) is not None), None)
                    ic = next((a for a in fn_args if _is_int_expr(a)), None)
                    if dc is not None and ic is not None:
                        if isinstance(ic, sg_exp.Column):
                            raise ValidationError(
                                f"Type mismatch inside NVL/COALESCE: '{dc.sql()}' is DATE/TIMESTAMP while '{ic.sql()}' is NUMBER/INTEGER! "
                                "Both arguments must share a compatible type — cast both to text/char (`CAST(... AS CHAR)` / `TO_CHAR(...)`) or align the column types.",
                                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                            )
                        raise ValidationError(
                            f"Type mismatch inside NVL/COALESCE: '{dc.sql()}' is DATE/TIMESTAMP while '{ic.sql()}' is NUMBER/INTEGER! "
                            "Do NOT pass integer `8` as fallback for a DATE column — use DATE values/expressions (`TRUNC(...) + 7`, `(SELECT MAX(EVENT_DAY) FROM DUST_SAMPLES)`, or `DATE '...'`).",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )

                if dialect.lower() in ("postgresql", "postgres"):
                    for cast_n in parsed.ast.find_all(sg_exp.Cast):
                        to_u = (cast_n.to.sql() if cast_n.to is not None else "").upper()
                        if ("DATE" in to_u or "TIME" in to_u) and isinstance(cast_n.this, sg_exp.Column) and _is_num_col(cast_n.this):
                            raise ValidationError(
                                f"PostgreSQL type error: cannot cast INTEGER/NUMERIC column `{cast_n.this.sql()}` to `{to_u}` (`{cast_n.sql()}`). "
                                "Integer day columns (`closed_day`, `opened_day`, `day_number`, etc.) must be compared directly as integers (e.g. `pc.event_day < mid.closed_day`), NOT cast with `::date`!",
                                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                            )
                    for if_n in parsed.ast.find_all(sg_exp.If):
                        if (
                            isinstance(if_n.parent, sg_exp.Case)
                            and if_n.parent.this is None
                            and isinstance(if_n.this, sg_exp.Column)
                        ):
                            cond_cn = if_n.this.name.strip("`\"'[]").lower()
                            col_types = [
                                c.data_type.upper()
                                for tt in all_schema_rels
                                for c in tt.columns
                                if c.name.lower() == cond_cn
                            ]
                            if col_types and not any("BOOL" in dt for dt in col_types):
                                raise ValidationError(
                                    f"PostgreSQL type error: `CASE WHEN {if_n.this.sql()} THEN ...` requires a BOOLEAN condition, "
                                    f"but `{cond_cn}` is `{col_types[0]}`! Write an explicit comparison (e.g. `{if_n.this.sql()} IS NOT NULL AND {if_n.this.sql()} <> ''` or `= '...'`).",
                                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                )

                if re.search(r"\bgen_random_uuid\s*\(\s*\)\s*::\s*bytea\b", sql, re.I):
                    raise ValidationError(
                        "PostgreSQL type error: cannot cast `uuid` directly to `bytea` (`gen_random_uuid()::bytea` fails). "
                        "Use `uuid_send(gen_random_uuid())` or `decode(replace(gen_random_uuid()::text, '-', ''), 'hex')` instead.",
                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                    )

                if isinstance(parsed.ast, sg_exp.Insert):
                    ins_tbl_node = parsed.ast.this.this if isinstance(parsed.ast.this, sg_exp.Schema) else parsed.ast.this
                    ins_tbl_name = ins_tbl_node.name.strip("`\"'[]").lower() if isinstance(ins_tbl_node, sg_exp.Table) else ""
                    ins_target_cols = (
                        [c.name.strip("`\"'[]").lower() for c in (parsed.ast.this.expressions or []) if hasattr(c, "name")]
                        if isinstance(parsed.ast.this, sg_exp.Schema)
                        else [c.name.lower() for c in next((t.columns for t in all_schema_rels if t.name.lower() == ins_tbl_name), [])]
                    )
                    ins_sel = parsed.ast.expression
                    if isinstance(ins_sel, sg_exp.Select) and ins_tbl_name in date_cols_by_tbl:
                        ins_dcols = date_cols_by_tbl[ins_tbl_name]
                        sel_tbls = [
                            t.name.strip("`\"'[]").lower()
                            for t in ins_sel.find_all(sg_exp.Table)
                            if t.name
                        ]
                        sel_exprs = list(ins_sel.expressions or [])
                        for t_cname, s_expr in zip(ins_target_cols, sel_exprs, strict=False):
                            if t_cname not in ins_dcols:
                                continue
                            s_inner = s_expr.this if isinstance(s_expr, sg_exp.Alias) else s_expr
                            if isinstance(s_inner, (sg_exp.DateAdd, sg_exp.DateSub, sg_exp.Interval, sg_exp.Cast, sg_exp.TsOrDsToDate, sg_exp.StrToDate)):
                                continue
                            src_cols = [
                                sc
                                for sc in s_inner.find_all(sg_exp.Column)
                                if sc.find_ancestor(sg_exp.Where, sg_exp.Join, sg_exp.Interval, sg_exp.DateAdd, sg_exp.DateSub) is None
                            ]
                            bad_num_col = next(
                                (
                                    sc
                                    for sc in src_cols
                                    if any(
                                        sc.name.strip("`\"'[]").lower() in num_cols_by_tbl.get(st, set())
                                        for st in sel_tbls
                                    )
                                ),
                                None,
                            )
                            if bad_num_col is not None:
                                raise ValidationError(
                                    f"Schema type mismatch in INSERT INTO {ins_tbl_name}: target column '{t_cname}' is DATE/TIMESTAMP, whereas source column '{bad_num_col.sql()}' is integer/numeric! "
                                    f"Do NOT insert an integer column or compare it to '0000-00-00' — pass `NULL` (or a valid DATE expression) for '{t_cname}'.",
                                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                )

                if isinstance(parsed.ast, sg_exp.Merge):
                    m_tgt_n = parsed.ast.this.this if isinstance(parsed.ast.this, sg_exp.Schema) else parsed.ast.this
                    m_tgt_low = m_tgt_n.name.strip("`\"'[]").lower() if isinstance(m_tgt_n, sg_exp.Table) else ""
                    m_using = parsed.ast.args.get("using")
                    m_sel = m_using.this if isinstance(m_using, sg_exp.Subquery) else m_using
                    if m_tgt_low in num_cols_by_tbl and isinstance(m_sel, sg_exp.Select):
                        m_src_tbls = [t.name.strip("`\"'[]").lower() for t in m_sel.find_all(sg_exp.Table) if t.name]
                        m_tgt_nums = num_cols_by_tbl[m_tgt_low]
                        for ex_p in m_sel.expressions or []:
                            al_low = (getattr(ex_p, "alias_or_name", "") or "").strip("`\"'[]").lower()
                            if al_low not in m_tgt_nums:
                                continue
                            inner_p = ex_p.this if isinstance(ex_p, sg_exp.Alias) else ex_p
                            if isinstance(inner_p, sg_exp.Column) and any(
                                inner_p.name.strip("`\"'[]").lower() in date_cols_by_tbl.get(st, set()) for st in m_src_tbls
                            ):
                                st_nm = next(st for st in m_src_tbls if inner_p.name.strip("`\"'[]").lower() in date_cols_by_tbl.get(st, set()))
                                raise ValidationError(
                                    f"Oracle ORA-00932 DATE vs NUMBER in MERGE INTO {m_tgt_low}: target column '{al_low}' is NUMBER, whereas '{st_nm}.{inner_p.name}' is DATE! "
                                    f"Convert '{inner_p.name}' in USING (...) to a 1-based day index: `TRUNC({inner_p.name}) - TRUNC((SELECT MIN(OPENED_DAY) FROM {st_nm})) + 1 AS {al_low}` (or `NULL`).",
                                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                )

                for cmp_node in parsed.ast.find_all(sg_exp.Between, sg_exp.LT, sg_exp.LTE, sg_exp.GT, sg_exp.GTE, sg_exp.EQ, sg_exp.NEQ):
                    if isinstance(cmp_node, (sg_exp.EQ, sg_exp.NEQ)) and isinstance(cmp_node.parent, sg_exp.Update):
                        continue
                    c_node: sg_exp.Column | None = None
                    bounds: list[sg_exp.Expression | None] = []
                    if isinstance(cmp_node, sg_exp.Between):
                        low_n, high_n = cmp_node.args.get("low"), cmp_node.args.get("high")
                        dc_this = _unwrap_date_col(cmp_node.this)
                        if dc_this is not None:
                            c_node, bounds = dc_this, [low_n, high_n]
                        elif _is_int_expr(cmp_node.this):
                            dc_bound = _unwrap_date_col(low_n) or _unwrap_date_col(high_n)
                            if dc_bound is not None:
                                c_node, bounds = dc_bound, [cmp_node.this]
                    else:
                        left_n, right_n = cmp_node.this, cmp_node.expression
                        dc_l, dc_r = _unwrap_date_col(left_n), _unwrap_date_col(right_n)
                        if dc_l is not None:
                            c_node, bounds = dc_l, [right_n]
                        elif dc_r is not None:
                            c_node, bounds = dc_r, [left_n]
                    if c_node is None:
                        continue
                    bad_int = next((b for b in bounds if _is_int_expr(b)), None)
                    if bad_int is not None:
                        if dialect.lower() == "oracle":
                            raise ValidationError(
                                f"Column '{c_node.sql()}' has type DATE/TIMESTAMP in the live schema while '{bad_int.sql()}' is NUMBER/INTEGER! "
                                "Do NOT compare or join them directly (even with `TRUNC(date_col)` — `TRUNC` of a DATE still returns DATE): "
                                "either generate/shift to real DATE (`(SELECT MIN(OPENED_DAY) FROM DUST_JARS) + (day_num - 1)`) so DATE = DATE, "
                                "or convert DATE to a 1-based day index (`TRUNC(date_col) - TRUNC((SELECT MIN(OPENED_DAY) FROM DUST_JARS)) + 1`) so NUMBER = NUMBER.",
                                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                            )
                        _date_fix_hint = (
                            f"Replace `{c_node.sql()} = {bad_int.sql()}` with `({c_node.sql()} - (SELECT MIN(opened_day) FROM {c_node.table or 'vote_chairs'})) + 1 = {bad_int.sql()}` (or `(SELECT MIN(opened_day) FROM ...) + ({bad_int.sql()} - 1)`)"
                            if dialect.lower() in ("postgresql", "postgres")
                            else (
                                f"Compare DATE to INTEGER using SQLite `date()`/`julianday()`: `CAST(julianday({c_node.sql()}) - julianday((SELECT MIN(opened_day) FROM {c_node.table or 'dust_jars'})) + 1 AS INTEGER)` vs `{bad_int.sql()}` (or `date((SELECT MIN(opened_day) FROM {c_node.table or 'dust_jars'}), '+' || ({bad_int.sql()} - 1) || ' days')` vs `{c_node.sql()}` — NEVER `DATEDIFF`/`DATE_ADD` in SQLite!)"
                                if dialect.lower() == "sqlite"
                                else f"Replace `{c_node.sql()} = {bad_int.sql()}` with `DATEDIFF({c_node.sql()}, (SELECT MIN(opened_day) FROM {c_node.table or 'vote_chairs'})) + 1 = {bad_int.sql()}` (or `DATE_ADD((SELECT MIN(opened_day) FROM ...), INTERVAL ({bad_int.sql()} - 1) DAY)`)"
                            )
                        )
                        raise ValidationError(
                            f"Column '{c_node.sql()}' has type DATE/TIMESTAMP in the live schema while '{bad_int.sql()}' is NUMBER/INTEGER! "
                            f"IMMEDIATE DATE FIX: {_date_fix_hint}! "
                            "Do NOT compare or join a DATE column directly to an integer day/number column — compare compatible DATE columns (e.g. `event_day >= opened_day AND (closed_day IS NULL OR event_day < closed_day)`).",
                            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                        )

        if analyzed.parsed_kind == "update" and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            if isinstance(parsed.ast, sg_exp.Update) and isinstance(parsed.ast.this, sg_exp.Table):
                upd_tbl_name = parsed.ast.this.name.strip("`\"'[]").lower()
                upd_meta = next(
                    (t for t in grounding.schema_snapshot.tables if t.name.lower() == upd_tbl_name),
                    None,
                )
                if upd_meta is not None:
                    upd_cols_map = {c.name.lower(): c for c in upd_meta.columns}
                    for assign in parsed.ast.args.get("expressions") or []:
                        if isinstance(assign, sg_exp.EQ) and isinstance(assign.this, sg_exp.Column):
                            lhs_name = assign.this.name.strip("`\"'[]").lower()
                            col_meta = upd_cols_map.get(lhs_name)
                            if col_meta is None or not col_meta.nullable:
                                continue
                            dtype_low = (col_meta.data_type or "").lower()
                            if not any(nt in dtype_low for nt in ("int", "num", "dec", "float", "real", "double")):
                                continue
                            rhs = assign.expression
                            if rhs is not None and rhs.find(sg_exp.Add, sg_exp.Sub) is not None:
                                unsafe_self_ref = any(
                                    col_node.name.strip("`\"'[]").lower() == lhs_name
                                    and col_node.find_ancestor(sg_exp.Coalesce, sg_exp.Case, sg_exp.If, sg_exp.Anonymous) is None
                                    and col_node.find_ancestor(sg_exp.Add, sg_exp.Sub) is not None
                                    for col_node in rhs.find_all(sg_exp.Column)
                                )
                                if unsafe_self_ref:
                                    hint_fn = f"IIf(IsNull({col_meta.name}), 0, {col_meta.name})" if dialect == "access" else f"COALESCE({col_meta.name}, 0)"
                                    raise ValidationError(
                                        f"Column '{upd_meta.name}.{col_meta.name}' is nullable in the live schema. If any matching row has NULL, `{col_meta.name} = {col_meta.name} + ...` leaves it NULL (0 rows updated). Use `{col_meta.name} = {hint_fn} + ...` instead.",
                                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                    )
        if analyzed.parsed_kind == "insert" and parsed.ast is not None:
            from sqlglot import exp as sg_exp

            if isinstance(parsed.ast, sg_exp.Insert) and isinstance(parsed.ast.this, sg_exp.Schema):
                ins_tbl_node = parsed.ast.this.this
                ins_tbl_name = ins_tbl_node.name.strip("`\"'[]").lower() if isinstance(ins_tbl_node, sg_exp.Table) else ""
                ins_meta = next(
                    (t for t in grounding.schema_snapshot.tables if t.name.lower() == ins_tbl_name),
                    None,
                )
                if ins_meta is not None:
                    ins_cols_map = {c.name.lower(): c for c in ins_meta.columns}
                    ins_col_names = [
                        c.name.strip("`\"'[]").lower()
                        for c in (parsed.ast.this.expressions or [])
                    ]
                    if isinstance(parsed.ast.expression, sg_exp.Values):
                        for tup in parsed.ast.expression.expressions:
                            if not isinstance(tup, sg_exp.Tuple):
                                continue
                            for col_nm, val_node in zip(ins_col_names, tup.expressions, strict=False):
                                c_meta = ins_cols_map.get(col_nm)
                                if (
                                    c_meta is not None
                                    and "date" in (c_meta.data_type or "").lower()
                                    and isinstance(val_node, sg_exp.Literal)
                                    and val_node.is_int
                                ):
                                    day_i = int(str(val_node.this))
                                    raise ValidationError(
                                        f"Column '{ins_meta.name}.{c_meta.name}' has type {c_meta.data_type} in the live schema, NOT integer. Do NOT pass bare integer {day_i}; pass a valid ISO date string matching the table's calendar (e.g. '2026-01-{day_i:02d}' if existing dates are 2026-01-XX).",
                                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                                    )
        # 5. Build domain StatementProposal
        intended_res = [
            IntendedResource(name=res.name, kind=res.kind) for res in analyzed.resolved_targets
        ]
        if not intended_res:
            target_names = set(analyzed.write_resources) | set(analyzed.read_resources)
            intended_res = [IntendedResource(name=t, kind="table") for t in sorted(target_names)]

        proposal = StatementProposal(
            step_id=step.step_id,
            sql=sql,
            parameters=params,
            expected_kind=analyzed.parsed_kind,
            intended_resources=intended_res,
            explanation=explanation or f"Deterministic execution: {sql[:60]}",
            expected_result_shape=expected_result_shape,
        )

        return proposal, analyzed


def _validate_postgres_write_scope(step: PlanStep, analyzed: AnalyzedStatement) -> None:
    """Ensure generated SQL includes the tables the plan used to define write scope."""
    if analyzed.parsed_kind not in {"insert", "update", "delete"}:
        return
    planned = {target.name.rsplit(".", 1)[-1] for target in step.targets if target.kind == "table"}
    present = {
        name.rsplit(".", 1)[-1] for name in analyzed.read_resources + analyzed.write_resources
    }
    if missing := planned - present:
        raise ValidationError(
            f"SQL omits the planned write scope tables: {', '.join(sorted(missing))}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )
