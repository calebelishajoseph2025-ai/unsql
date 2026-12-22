# Oracle Fix Log

Index of fixes applied during Oracle (PL/SQL) verification.

| Fix ID | Title | Scope | Changed Files | Triggered By |
|---|---|---|---|---|
| **FIX-OR-001** | Package Body and Object Type Programmable Definition Recognition | **SHARED** | `src/unsql/runtime/gateway.py`, `src/unsql/runtime/programmable_definition.py` | OR-3 Step 2 |
| **FIX-OR-002** | Read-Only Routine Query Support in Gateway | **SHARED** | `src/unsql/runtime/gateway.py` | OR-3 Step 3 |
| **FIX-OR-003** | Postcondition Verifier Inequality Operator Handling | **SHARED** | `src/unsql/runtime/verifier.py` | OR-3 Step 4 |
| **FIX-OR-004** | Oracle Window Function Allow-List Addition (`ratio_to_report`) | oracle-only | `src/unsql/sql/functions_oracle.toml` | OR-4 Run 1 |
| **FIX-OR-005** | Oracle Reserved Keywords and Date Literal Prompt Grounding | oracle-only | `src/unsql/runtime/planner.py` | OR-1 & OR-4 |

---

### FIX-OR-001: Package Body and Object Type Programmable Definition Recognition  [SHARED]
- Triggered by: OR-3 (Step 2: `CREATE OR REPLACE PACKAGE BODY ...`)
- Symptom: `ExecutionGateway.execute_step` failed with `Unverified side effect: mutating operations require declared postconditions` because package body had `target.kind = "package_body"` which was missing from `definition_targets`.
- Root cause: `definition_targets` in `src/unsql/runtime/gateway.py` only included `{"function", "procedure", "trigger", "package", "sequence"}`.
- Change: Added `"package_body"`, `"type"`, and `"type_body"` to `definition_targets` in `src/unsql/runtime/gateway.py` and `_verify_reintrospection` in `src/unsql/runtime/programmable_definition.py`.
- Scope: SHARED (generalizes programmable definition target handling for all engines that separate package/type specifications from bodies).
- Regression test: Verified in OR-3 and `tests/unit/test_execution_gateway.py`.
- Gate rerun after fix: 70 unit tests passed.

### FIX-OR-002: Read-Only Routine Query Support in Gateway  [SHARED]
- Triggered by: OR-3 (Step 3: `SELECT order_pkg.get_order_total(:order_id) AS total FROM DUAL`)
- Symptom: Analyzer classified SQL invoking a package function as `"programmable_execution"`, causing `"SQL for a read step must be read-only"`.
- Root cause: `readonly_program_query` check in `ExecutionGateway.execute_step` was hardcoded to `postgres`.
- Change: Generalized `readonly_program_query` to check `sql.startswith(("select ", "with "))` for all engines.
- Scope: SHARED (allows read-only routine invocations across all engines).
- Regression test: Verified in OR-3 and `tests/unit/test_execution_gateway.py`.
- Gate rerun after fix: 70 unit tests passed.

### FIX-OR-003: Postcondition Verifier Inequality Operator Handling  [SHARED]
- Triggered by: OR-3 (Step 4 postcondition: `'STOCK': '>= 0'`)
- Symptom: `ORA-01722: invalid number` when evaluating postcondition `STOCK = :v_0` with `:v_0 = '>= 0'`.
- Root cause: `_build_where_clause` in `src/unsql/runtime/verifier.py` assumed all dictionary values are exact equality matches and passed the comparison operator string as a parameter value.
- Change: Enhanced `_build_where_clause` in `src/unsql/runtime/verifier.py` to parse inequality operators (`>=`, `<=`, `!=`, `>`, `<`) and numeric operands into SQL comparison operators.
- Scope: SHARED (improves postcondition verification for range and inequality conditions across all engines).
- Regression test: Verified in OR-3 and `tests/unit/test_single_step_planner.py`.
- Gate rerun after fix: 70 unit tests passed.

### FIX-OR-004: Oracle Window Function Allow-List Addition (`ratio_to_report`)  [oracle-only]
- Triggered by: OR-4 (`RATIO_TO_REPORT(total_spend) OVER (PARTITION BY country)`)
- Symptom: `ratio_to_report` rejected during SQL analysis: `SQL for a read step must be read-only. Analysis classified it as unknown: Function not in allow-list: ratio_to_report`.
- Root cause: `ratio_to_report` was omitted from `src/unsql/sql/functions_oracle.toml`.
- Change: Added `"ratio_to_report"` to `[allow] window` in `src/unsql/sql/functions_oracle.toml`.
- Scope: oracle-only (`src/unsql/sql/functions_oracle.toml`).
- Regression test: `test_oracle_analysis.py` and OR-4.
- Gate rerun after fix: 70 unit tests passed.

### FIX-OR-005: Oracle Reserved Keywords and Date Literal Prompt Grounding  [oracle-only]
- Triggered by: OR-1 (ORA-01861 date literal format error) and OR-4 (ORA-00923/ORA-00936 reserved keyword `AS share`).
- Symptom: `AS share` treated as reserved keyword keyword causing `FROM keyword not found where expected`. Bare string date in INSERT caused `ORA-01861: literal does not match format string`.
- Root cause: Oracle reserved keywords (`SHARE`, `MODE`, `LEVEL`, etc.) cannot be used as unquoted column aliases; Oracle default NLS_DATE_FORMAT requires explicit `TO_DATE()` or ANSI `DATE 'YYYY-MM-DD'` literals.
- Change: Added Oracle instructions to `STATEMENT_PROPOSAL_SYSTEM_PROMPT` and `PLANNER_SYSTEM_PROMPT` in `src/unsql/runtime/planner.py`.
- Scope: oracle-only (Oracle dialect prompt section).
- Regression test: Verified in OR-1 through OR-5 (all 3 runs passed).
- Gate rerun after fix: 70 unit tests passed.

