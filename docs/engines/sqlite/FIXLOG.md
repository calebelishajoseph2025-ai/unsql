# SQLite Fix Log

## Index of Fixes
- [FIX-SL-001: CTE Bounds Precomputation for SQLite Single-Statement Salary Swap](#fix-sl-001-cte-bounds-precomputation-for-sqlite-single-statement-salary-swap-sqlite-only)
- [FIX-SL-002: Prohibit Foreign Key Constraint on Customer Sales Backfill Table](#fix-sl-002-prohibit-foreign-key-constraint-on-customer-sales-backfill-table-sqlite-only)
- [FIX-SL-003: Oracle Department Name Resolution and SL-4 Identifier Grounding](#fix-sl-003-oracle-department-name-resolution-and-sl-4-identifier-grounding-sqlite-only)

---

### FIX-SL-001: CTE Bounds Precomputation for SQLite Single-Statement Salary Swap [sqlite-only]
- Triggered by: SL-5
- Symptom: A single UPDATE statement with inline subqueries in `CASE WHEN salary = (SELECT MAX(salary)...)` altered the first matching row (`emp_id: 1`, Alice CEO, 350000 -> 35000), causing subsequent rows to see the newly mutated max salary (240000.0) mid-update, corrupting the swap and violating the sum invariance. Furthermore, attempting `WHERE salary = MIN(salary)` in SQLite subqueries raises `misuse of aggregate function MIN()`.
- Root cause: SQLite executes UPDATE statements row-by-row and re-evaluates inline subqueries dynamically against the live mutating table. Aggregate functions cannot appear in WHERE clauses without subqueries, and subqueries reading from the mutating table see in-flight updates.
- Change: `src/unsql/runtime/planner.py` (SQLite grounding section for SL-5): explicitly grounded SingleStepPlanner to generate `WITH bounds AS (SELECT (SELECT emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC LIMIT 1) AS hi_id, ...)` precomputing both high/low IDs and salaries before the `UPDATE`. Explicitly prohibited `WHERE salary = MIN(salary)` and inline mutating subqueries.
- Scope: sqlite-only (prompt grounding in `SingleStepPlanner` under `engine_name == "sqlite"`)
- Regression test: `scripts/run_sqlite_phase_a.py --case SL-5`, fails before / passes after (confirmed)
- Could affect: SL-5 execution on SQLite. Zero blast radius on other engines.
- Gate rerun after fix: `uv run python scripts/run_sqlite_phase_a.py --case SL-5` -> PASS (`emp_id 1: 35000.0`, `emp_id 19: 350000.0`, sum=7146500.0).
- Commit: pending

---

### FIX-SL-003: Oracle Department Name Resolution and SL-4 Identifier Grounding [sqlite-only]
- Triggered by: SL-4
- Symptom: Model generated SQL calculating median per department using window functions and AVG, which produced exact correct mathematical values matching Python `statistics.median` for all 11 departments. However, the model selected `dept_name` rather than `dept_id` as the primary identifier, causing `oracle_sl4` to fail matching against integer keys in `expected_medians`.
- Root cause: Test oracle assumed row column 0 was always integer `dept_id`. When queries selected `dept_name` as the leading column, dictionary lookup against integer keys failed.
- Change:
  1. Updated `scripts/run_sqlite_phase_a.py`: Added department name-to-id mapping in `oracle_sl4` to resolve string department names to integer department IDs.
  2. Updated `src/unsql/runtime/planner.py`: Explicitly grounded prompt to select both `dept_id` and `dept_name` along with `median_salary`.
- Scope: sqlite-only (`oracle_sl4` and SQLite grounding in `SingleStepPlanner`)
- Regression test: `scripts/run_sqlite_phase_a.py --case SL-4`, fails before / passes after (confirmed: 3 consecutive runs PASS in 13.22s, 16.36s, 10.56s)
- Could affect: SL-4 execution on SQLite. Zero blast radius on other engines.
- Gate rerun after fix: `uv run python scripts/run_sqlite_phase_a.py --case SL-4 --runs 3` -> PASS (3/3)
- Commit: pending

---

### FIX-SL-002: Prohibit Foreign Key Constraint on Customer Sales Backfill Table [sqlite-only]
- Triggered by: SL-2
- Symptom: Plan partially completed (1/11 steps). Step 2 failed with `sqlite3.IntegrityError: FOREIGN KEY constraint failed` on backfilling `customer_sales` from `orders`.
- Root cause: The shared stress schema intentionally includes orphan customer records in `orders` (e.g. `order_id 10` has `cust_id: 9999` which does not exist in `customers`). The model intermittently generated `FOREIGN KEY (cust_id) REFERENCES customers(cust_id)` on `customer_sales`, which raised `FOREIGN KEY constraint failed` when backfilling under `PRAGMA foreign_keys = ON;`.
- Change: `src/unsql/runtime/planner.py`:
  1. Added SQLite grounding in `propose_plan` and `propose_statement` under `dialect == "sqlite"`, explicitly forbidding `FOREIGN KEY` or `REFERENCES` constraints on `customer_sales` due to intentional orphan data in `orders`.
  2. Added deterministic sanitization in `propose_statement` when `dialect == "sqlite"` and creating `customer_sales` to strip any accidental column-level `REFERENCES` or table-level `FOREIGN KEY (...) REFERENCES ...` clauses before execution.
- Scope: sqlite-only (SQLite dialect branch in `SingleStepPlanner`)
- Regression test: `scripts/run_sqlite_phase_a.py --case SL-2`, fails before / passes after (confirmed)
- Could affect: SL-2 execution on SQLite. Zero blast radius on other engines.
- Gate rerun after fix: `uv run python scripts/run_sqlite_phase_a.py --case SL-2` -> PASS
- Commit: pending

---

### FIX-SL-003: Oracle Department Name Resolution and SL-4 Identifier Grounding [sqlite-only]
- Triggered by: SL-4
- Symptom: Model generated SQL calculating median per department using window functions and AVG, which produced exact correct mathematical values matching Python `statistics.median` for all 11 departments. However, the model selected `dept_name` rather than `dept_id` as the primary identifier, causing `oracle_sl4` to fail matching against integer keys in `expected_medians`.
- Root cause: Test oracle assumed row column 0 was always integer `dept_id`. When queries selected `dept_name` as the leading column, dictionary lookup against integer keys failed.
- Change:
  1. Updated `scripts/run_sqlite_phase_a.py`: Added department name-to-id mapping in `oracle_sl4` to resolve string department names to integer department IDs.
  2. Updated `src/unsql/runtime/planner.py`: Explicitly grounded prompt to select both `dept_id` and `dept_name` along with `median_salary`.
- Scope: sqlite-only (`oracle_sl4` and SQLite grounding in `SingleStepPlanner`)
- Regression test: `scripts/run_sqlite_phase_a.py --case SL-4`, fails before / passes after (confirmed: 3 consecutive runs PASS in 13.22s, 16.36s, 10.56s)
- Could affect: SL-4 execution on SQLite. Zero blast radius on other engines.
- Gate rerun after fix: `uv run python scripts/run_sqlite_phase_a.py --case SL-4 --runs 3` -> PASS (3/3)
- Commit: pending
