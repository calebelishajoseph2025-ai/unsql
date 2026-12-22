# Microsoft Access (ACE/Jet SQL) Fix Log

## Index of Fixes
1. [FIX-AC-001: SELECT INTO Target Classification in AST Analysis](#fix-ac-001-select-into-target-classification-in-ast-analysis--access-only)
2. [FIX-AC-002: Plan Step Target Visibility for Sequential Steps](#fix-ac-002-plan-step-target-visibility-for-sequential-steps--shared)
3. [FIX-AC-003: Access Function Allow-List Additions](#fix-ac-003-access-function-allow-list-additions--access-only)
4. [FIX-AC-004: Stripping Duplicate Alias on Access TRANSFORM Expression](#fix-ac-004-stripping-duplicate-alias-on-access-transform-expression--access-only)
5. [FIX-AC-005: Access Date Literal `#...#` Parsing in SQL Parser](#fix-ac-005-access-date-literal--parsing-in-sql-parser--access-only)
6. [FIX-AC-006: SingleStepPlanner Hallucinated Target Validation](#fix-ac-006-singlestepplanner-hallucinated-target-validation--shared)

---

### FIX-AC-001: SELECT INTO Target Classification in AST Analysis  [access-only]
- Triggered by: AC-5 (Copy orders into new table `orders_2024`)
- Symptom: `AnalysisError: Schema validation failed: Unknown table or view 'orders_2024' not found in schema snapshot`. Target table of `SELECT ... INTO` was treated as a read resource instead of a created table.
- Root Cause: In `src/unsql/sql/analyzer.py` line 289, `if isinstance(ast, exp.Select) and dialect in {"postgres", "tsql"}:` did not include `"access"`. As a result, the target table was classified as a read dependency instead of a write resource.
- Change: Added `"access"` to `dialect in {"postgres", "tsql", "access"}` in `src/unsql/sql/analyzer.py`.
- Scope: access-only (dialect check extension).
- Regression test: `tests/unit/test_access_adapter.py::test_access_adapter_execute_query`, AC-5 execution.
- Could affect: Target table resolution for Access `SELECT ... INTO` statements.
- Gate rerun after fix: AC-5 passed 3/3; all unit tests pass.

---

### FIX-AC-002: Plan Step Target Visibility for Sequential Steps  [SHARED]
- Triggered by: AC-5 multi-step plan validation
- Symptom: Dependent steps in a multi-step sequential plan failed validation because they could not see the new table created by the immediately prior step.
- Root Cause: In `src/unsql/runtime/planner.py` (line 486) and `plan_validator.py` (line 80), new table visibility only checked `category in {"structural", "programmable_definition"}` without checking purpose keywords. When step category was `bounded_write` or purpose had `"copy "` / `"into "`, the target was not added to `known_objects`.
- Change: Added `or any(kw in s.purpose.lower() for kw in ("create ", "copy ", "into "))` to `planner.py` and `plan_validator.py`.
- Scope: SHARED (ensures sequential steps across all engines recognize created tables).
- Regression test: `tests/unit/test_plan_validator.py`, AC-5 execution.
- Could affect: Multi-step plans creating tables.
- Gate rerun after fix: 160 PostgreSQL gate tests pass, AC-5 passed 3/3.

---

### FIX-AC-003: Access Function Allow-List Additions  [access-only]
- Triggered by: AC-2 (`InStr`), AC-4 (`Avg`), AC-5 (`Year`)
- Symptom: `SQL for a read step must be read-only. Analysis classified it as unknown: Function not in allow-list: str_position`.
- Root Cause: sqlglot parses Access `InStr` as `str_position`, `IsNull` as `coalesce`, `Year` as `ts_or_ds_to_date`. These AST node names were absent from `src/unsql/sql/functions_access.toml`.
- Change: Added `str_position`, `substring`, `length`, `upper`, `lower`, `date_diff`, `date_add`, `concat`, `current_date`, `current_timestamp` to `src/unsql/sql/functions_access.toml`.
- Scope: access-only (`functions_access.toml`).
- Regression test: `tests/unit/test_sql_analyzer.py`, AC-2, AC-4, AC-5.
- Could affect: Access read query validation.
- Gate rerun after fix: AC-2, AC-4, AC-5 passed 3/3.

---

### FIX-AC-004: Stripping Duplicate Alias on Access TRANSFORM Expression  [access-only]
- Triggered by: AC-1 (Crosstab queries)
- Symptom: `Duplicate output alias 'Total'. (-3013)` when model produced `TRANSFORM Sum(...) AS [Total] SELECT ... AS [Total]`.
- Root Cause: Access SQL forbids aliases on TRANSFORM expressions; only the SELECT clause takes aliases.
- Change: Added regex normalization in `src/unsql/engines/access.py` (`execute_unit`): `clean_sql = re.sub(r"^(TRANSFORM\s+.*?)\s+AS\s+\[?[a-zA-Z0-9_]+\]?\s+(SELECT\b)", r"\1 \2", clean_sql, flags=re.I|re.S)`.
- Scope: access-only (engine driver execution wrapper).
- Regression test: `tests/unit/test_access_adapter.py::test_access_adapter_crosstab`, AC-1 3/3 pass.
- Could affect: Access crosstab queries.
- Gate rerun after fix: AC-1 passed 3/3.

---

### FIX-AC-005: Access Date Literal `#...#` Parsing in SQL Parser  [access-only]
- Triggered by: Edge cases H6, H7, U38 (`#YYYY-MM-DD#` date literals)
- Symptom: `AnalysisError: SQL parse error: Required keyword: 'expression' missing for <class 'sqlglot.expressions.core.GTE'>` on `#2026-01-01#`.
- Root Cause: sqlglot doesn't parse `#` date literals natively in standard dialects.
- Change: In `src/unsql/sql/parser.py`, if `norm_dialect == "access"`, normalize `#([^#]+)#` to `'\\1'` before passing to sqlglot parser.
- Scope: access-only in `src/unsql/sql/parser.py`.
- Regression test: `tests/unit/test_access_adapter.py`, `scripts/run_access_phase_b.py`.
- Could affect: Access date literal queries.
- Gate rerun after fix: H6, H7, U38 all pass.

---

### FIX-AC-006: SingleStepPlanner Hallucinated Target Validation  [SHARED]
- Triggered by: `tests/unit/test_single_step_planner.py::test_plan_proposal_rejects_hallucinated_target`
- Symptom: Did not raise `ValidationError` when a read step specified a hallucinated target table.
- Root Cause: An erroneous `if step_prop.category == "read": continue` in target loop swallowed hallucinated targets in read steps.
- Change: Removed `if step_prop.category == "read": continue` from `src/unsql/runtime/planner.py`, enforcing Exit Criterion 4 across all steps.
- Scope: SHARED.
- Regression test: `tests/unit/test_single_step_planner.py::test_plan_proposal_rejects_hallucinated_target`.
- Could affect: Target validation across all engines.
- Gate rerun after fix: All 160 PostgreSQL gate tests pass.
