# IBM Db2 (SQL PL) Fix Log

## Index of Fixes
1. [FIX-001: Model Reasoning Token Budget Exhaustion in Planner [shared]](#fix-001-model-reasoning-token-budget-exhaustion-in-planner-shared)
2. [FIX-002: Security Attribute Suppression for Db2 Procedures [db2-only]](#fix-002-security-attribute-suppression-for-db2-procedures-db2-only)
3. [FIX-003: Db2 Stored Procedure Aggregate Query Grouping and Decimal Scale Overflow [db2-only]](#fix-003-db2-stored-procedure-aggregate-query-grouping-and-decimal-scale-overflow-db2-only)
4. [FIX-004: Db2 Anonymous Compound SQL Statement Classification [db2-only]](#fix-004-db2-anonymous-compound-sql-statement-classification-db2-only)
5. [FIX-005: Db2 Final Table Reference Restrictions on MERGE Statements [db2-only]](#fix-005-db2-final-table-reference-restrictions-on-merge-statements-db2-only)

6. [FIX-006: MERGE Statement Target Column Resolution in Schema Validator [shared]](#fix-006-merge-statement-target-column-resolution-in-schema-validator-shared)

---

### FIX-006: MERGE Statement Target Column Resolution in Schema Validator [shared]
- **Triggered by:** DB-4 (MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON ... WHEN NOT MATCHED THEN INSERT (cust_id, name, ...))
- **Symptom:** `Schema validation failed: Ambiguous column 'cust_id' matches multiple tables: ['c', 's']`.
- **Root cause:** `_scoped_column_checks` in `src/unsql/sql/validator.py` treated unqualified column names in `INSERT (col, ...)` and `UPDATE SET col = ...` clauses of MERGE statements as ambiguous when column names matched both target and source tables, even though in SQL grammar these clauses strictly reference the MERGE target relation.
- **Change:** `src/unsql/sql/validator.py` (explicitly resolved unqualified target columns in `INSERT` and `UPDATE` clauses of `MERGE` statements against the target table relation).
- **Scope:** shared (schema validator)
- **Regression test:** `pytest tests/unit/test_sql_validator.py`
- **Could affect:** MERGE statement validation across all supported engines.
- **Gate rerun after fix:** Passed (20 passed in 2.32s)
- **Commit:** working tree

### FIX-001: Model Reasoning Token Budget Exhaustion in Planner [shared]
- **Triggered by:** DB-1, DB-2, DB-3 with `nvidia/nemotron-3-ultra-550b-a55b`
- **Symptom:** `ProviderFormatError: Model response did not complete normally (length)` when the frontier reasoning model generated >4096 tokens (internal reasoning CoT + structured output payload).
- **Root cause:** `max_tokens` was hardcoded to 4096 in `propose_plan` and `propose_statement`.
- **Change:** `src/unsql/runtime/planner.py` (raised `max_tokens` to 8192 across proposal methods).
- **Scope:** shared (planner token budget)
- **Regression test:** `tests/unit/test_postgres_adapter.py`
- **Could affect:** API cost and latency for non-streaming calls; within limits for NVIDIA NIM free tier.
- **Gate rerun after fix:** Passed
- **Commit:** working tree

### FIX-002: Security Attribute Suppression for Db2 Procedures [db2-only]
- **Triggered by:** DB-1 (CREATE OR REPLACE PROCEDURE ... SECURITY INVOKER)
- **Symptom:** `SQL0104N An unexpected token "INVOKER" was found following "ANGUAGE SQL SECURITY"`.
- **Root cause:** Db2 SQL PL procedures do not support `SECURITY INVOKER` or `SECURITY DEFINER` clauses in routine definitions. Db2 determines routine privileges through static/dynamic bind options and schema authorization.
- **Change:** `src/unsql/runtime/planner.py` (suppressed security attribute injection in `SingleStepPlanner` for `dialect == "db2"`; added Section 9 prompt grounding forbidding `SECURITY INVOKER/DEFINER`).
- **Scope:** db2-only
- **Regression test:** Live DB-1 execution against IBM Db2 container.
- **Could affect:** Procedure generation for Db2 dialect.
- **Gate rerun after fix:** Passed (DB-1 3/3 stable passes)
- **Commit:** working tree

### FIX-003: Db2 Stored Procedure Aggregate Query Grouping and Decimal Scale Overflow [db2-only]
- **Triggered by:** DB-1 (CALL give_department_raise)
- **Symptom:** `SQL0119N An expression starting with "BUDGET" ... is not specified in the GROUP BY clause` and `SQL0802N Arithmetic overflow` during salary percentage calculation.
- **Root cause:** Model combined scalar department budget and `COUNT(*)` in a single `SELECT INTO` without `GROUP BY`, and multiplied `DECIMAL(10,2)` by `DECIMAL(5,2) / 100` exceeding Db2's 31-digit decimal precision limit.
- **Change:** `src/unsql/runtime/planner.py` (added explicit instructions in Section 9 to use separate scalar and aggregate queries, and cast percentage arithmetic to `DOUBLE`).
- **Scope:** db2-only (prompt grounding)
- **Regression test:** Live DB-1 execution against IBM Db2 container.
- **Could affect:** Stored procedure SQL PL code generation.
- **Gate rerun after fix:** Passed (DB-1 3/3 stable passes)
- **Commit:** working tree

### FIX-004: Db2 Anonymous Compound SQL Statement Classification and Resource Validation [db2-only]
- **Triggered by:** DB-4 (anonymous `BEGIN ATOMIC ... END` compound SQL block)
- **Symptom:** `IBM Db2 unrecognized statement form is denied fail-closed: 'BEGIN ATOMIC ...'` and subsequent schema validation failure `Unknown table or view 'compound_statement' not found in schema snapshot`.
- **Root cause:** `classify_db2_ast` in `src/unsql/sql/db2_analyzer.py` only checked `CALL\b` for `programmable_execution` and rejected anonymous compound statements; when admitted, it assigned a placeholder routine target `"compound_statement"` which failed strict schema snapshot reference checks.
- **Change:** `src/unsql/sql/db2_analyzer.py` (updated classifier regex to `^\s*(?:CALL|BEGIN\b)`, removed `"compound_statement"` procedure target for anonymous blocks, added target table and read/write resource extraction from `FROM|INTO|UPDATE|JOIN|TABLE|USING` clauses, and checked for prohibited `ADMIN_CMD`).
- **Scope:** db2-only
- **Regression test:** Live DB-4 execution against IBM Db2 container.
- **Could affect:** Db2 SQL PL compound statement parsing, resource extraction, and execution.
- **Gate rerun after fix:** Passed
- **Commit:** working tree

### FIX-005: Db2 Final Table Reference Restrictions on MERGE Statements [db2-only]
- **Triggered by:** DB-4 (attempting `SELECT ... FROM FINAL TABLE (MERGE ...)`)
- **Symptom:** SQL syntax error and AST parser failure. In IBM Db2, data-change table references (`FINAL TABLE`) are valid only for `INSERT`, `UPDATE`, or `DELETE`, and cannot wrap `MERGE`.
- **Root cause:** Planner attempted to wrap `MERGE` inside `FINAL TABLE` to capture row count.
- **Change:** `src/unsql/runtime/planner.py` (added Section 9 prompt grounding forbidding wrapping `MERGE` inside `FINAL TABLE`).
- **Scope:** db2-only
- **Regression test:** Live DB-4 execution against IBM Db2 container.
- **Could affect:** DML proposal for merge operations.
- **Gate rerun after fix:** Passed
- **Commit:** working tree
