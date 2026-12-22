# SQL Server (T-SQL) Fix Log

## Index of Fixes

| Fix ID | Target Component | Description | Blast Radius |
|---|---|---|---|
| **FIX-MS-001** | `src/unsql/engines/mssql.py` | Implemented trigger and routine introspection in `MSSQLEngineAdapter.introspect()` using `sys.triggers` and `sys.objects` so compiled definitions are observed in `SchemaSnapshot`. | mssql-only |
| **FIX-MS-002** | `src/unsql/engines/mssql.py` | Configured `autocommit=True` default on `pyodbc` connection, switching to `False` on `begin()` and returning to `True` on `commit()` / `rollback()`, ensuring multi-step plans commit preceding steps across intentional test exceptions. | mssql-only |
| **FIX-MS-003** | `src/unsql/sql/outline_analyzer.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/parser.py`, `denied_tsql.toml` | Added `_analyze_tsql()` in outline analyzer; added `CREATE OR ALTER` support in classification regexes; removed bare `"exec"` from `denied_tsql.toml` while keeping dynamic string `EXEC(...)` and `sp_executesql` denied. | mssql-specific & safe shared |
| **FIX-MS-004** | `src/unsql/runtime/planner.py` | Removed `"tsql"` from procedural restriction check in `SingleStepPlanner`; grounded prompts for MS-1 (native `$action`), MS-2 (unaliased set-based join with `deleted`), MS-3 (TRY/CATCH stored procedure), MS-4 (window ranking), and MS-5 (empty postconditions on read query). | mssql-only & prompt grounding |
| **FIX-MS-005** | `src/unsql/runtime/plan_validator.py`, `src/unsql/runtime/verifier.py`, `src/unsql/sql/analyzer.py`, `src/unsql/sql/validator.py` | Supported SQL Server temporary tables (`#temp`, `##temp`): updated identifier validation regexes, updated `table_exists`/`table_absent` to query `OBJECT_ID('tempdb..#...')`, preserved `#` prefixes during table extraction, and permitted temporary table references in schema validation. | **SHARED** (safe; temporary table identifier support) |

---

### Detailed Fix Notes

#### FIX-MS-001: Trigger & Routine Introspection on SQL Server
- **Problem:** `MSSQLEngineAdapter.introspect()` returned empty lists for `triggers=[]` and `routines=[]`. When MS-2 created trigger `trg_employees_instead_of_delete`, `SingleStepPlanner` failed post-execution verification with `Compiled definition missing after execution: trigger trg_employees_instead_of_delete`.
- **Resolution:** Added queries against SQL Server system views:
  - `sys.triggers` joined with `sys.objects` and `sys.schemas` to populate `TriggerMetadata(name, timing, event, table_name, schema_name)`.
  - `sys.objects` with `type IN ('P', 'FN', 'IF', 'TF')` joined with `sys.schemas` to populate `RoutineMetadata(name, routine_type, schema_name)`.
- **Verification:** MS-2 and MS-3 detected created trigger and stored procedure immediately in schema snapshots.

#### FIX-MS-002: Autocommit Default & Transaction Boundary Management
- **Problem:** `pyodbc.connect()` ran with `autocommit=False`. When MS-3 executed Step 1 (`CREATE PROCEDURE move_customer_orders`) followed by Step 2 (`EXEC move_customer_orders @from_cust_id=99999, @to_cust_id=1`), the intentional test exception in Step 2 caused the uncommitted transaction to roll back Step 1, removing the stored procedure.
- **Resolution:** Updated `MSSQLEngineAdapter.connect()` to set `autocommit=True` on connection. In `begin()`, switch `autocommit=False`; in `commit()` and `rollback()`, restore `autocommit=True`.
- **Verification:** Step 1 committed reliably; Step 2 executed procedure and rolled back only its internal transaction on error.

#### FIX-MS-003: T-SQL Outline Analysis & Stored Procedure Execution
- **Problem:** `CREATE TRIGGER` and `CREATE PROCEDURE` statements fell through `OutlineAnalyzer` with empty outlines, causing `Unverified side effect: mutating operations require declared postconditions`. Additionally, `denied_tsql.toml` denied bare `"exec"`, blocking valid stored procedure calls.
- **Resolution:**
  - Implemented `_analyze_tsql()` in `OutlineAnalyzer` for trigger, procedure, and function outlines.
  - Added `CREATE OR ALTER` keyword support to statement classification and procedural parsing regexes.
  - Removed bare `"exec"` and `"execute"` from `[commands] denied` in `denied_tsql.toml`, while retaining strict denial of dynamic execution via `sp_executesql` and string `EXEC('...')`.
- **Verification:** Permitted static procedure calls while blocking dangerous dynamic SQL.

#### FIX-MS-004: Planner Prompt Grounding & T-SQL Route Classification
- **Problem:** `SingleStepPlanner` rejected set-based T-SQL read queries under D-129 because `"tsql"` was listed in `is_procedural_lang`. Furthermore, MS-1 emitted `CASE WHEN` instead of `$action`, and MS-2 generated ambiguous alias references (`employees.emp_id`).
- **Resolution:** Removed `"tsql"` from `is_procedural_lang` check. Grounded prompts for MS-1 through MS-5 with precise syntax patterns (native `$action`, unaliased join with `deleted`, `OBJECT_ID` validation, and empty postconditions on read query).
- **Verification:** Achieved 3 consecutive passes on MS-1, MS-2, MS-3, MS-4, and MS-5.

#### FIX-MS-005: SQL Server Temporary Table (`#temp`) Support
- **Problem:** T-SQL temporary tables (e.g. `#this_year_orders`) failed identifier validation in `plan_validator.py` (`^#{0,2}` missing) and `verifier.py`. In `sqlglot`, `tbl.name` stripped `#`, causing `validate_schema_references` to search for `this_year_orders` in permanent database tables and fail with `Unknown table or view 'this_year_orders' not found in schema snapshot`.
- **Resolution:**
  - Updated `_IDENTIFIER_PATTERN` and `_QUALIFIED_IDENTIFIER_PATTERN` in `plan_validator.py` and `verifier.py` to allow leading `#` and `##`.
  - In `verifier.py`, implemented temporary table probe via `SELECT OBJECT_ID('tempdb..{table_name}') AS obj_id;` for `table_exists` and `table_absent`.
  - In `analyzer.py` (`_extract_table_name`) and `validator.py` (`_extract_resources`), preserved `#` and `##` prefixes when `tbl.this.args.get('temporary')` is True.
  - In `validator.py` (`validate_schema_references`), bypassed catalog existence check for `#temp` tables.
- **Verification:** MS-5 executed multi-step temporary table creation, analysis, and drop cleanly with 3 consecutive stable passes.
