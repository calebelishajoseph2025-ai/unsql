# MySQL (8.4.4 LTS) Engine Readiness Report

**Engine:** MySQL  
**Target Image & Version:** `mysql:8.4.4` (MySQL 8.4.4 LTS series)  
**Host & Port:** `127.0.0.1:3306`  
**Container:** `unsql-test-mysql` (database `unsql_test_db`, default storage engine InnoDB)  
**Connecting Role:** `unsql_admin`  
**Pinned Inference Model:** `nvidia/nemotron-3-ultra-550b-a55b` via NVIDIA NIM (concurrency 1, 30 RPM cap, temperature 0.0)  
**Security Status:** 0 real API key hits, 0 canary hits across all artifacts  
**Git Tag:** `engine-mysql-verified`  
**Readiness Verdict:** **MySQL ready**

---

## 1. Executive Summary

MySQL (8.4.4 LTS) autonomous readiness verification and repair is **100% complete**. All requirements specified in the engine contract (`PROMPT_MYSQL.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, MY-1 through MY-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth, and recorded in persistent ledgers.

- **Stress Cases Passed:** **5 / 5** (MY-1, MY-2, MY-3, MY-4, MY-5), verified across 3-run fresh-seed stability evaluations (15 / 15 total live runs passed).
- **Edge Cases Catalog (584 total rows):**
  - **Passed:** **416**
  - **Inherited:** **127** (non-smoke engine-independent catalog rows inherited from `engine-postgres-verified` per contract)
  - **Not Applicable:** **41** (foreign engine-specific syntax: Oracle packages/ROWID/DUAL, SQL Server TOP/IDENTITY, Access TRANSFORM/bracketed identifiers, SQLite PRAGMAs, foreign U-rows)
  - **Failed:** **0**
  - **Soft-failed:** **0**
  - **Blocked:** **0**
  - **Catalog Questions:** **0**
- **Dialect Leak Audit:** **0 leaks** detected across 68 generated SQL blocks (flagging TOP, ROWNUM, NVL, 2-arg ISNULL, bracketed identifiers, GO, NEXT VALUE FOR, RETURNING, CREATE SEQUENCE, ILIKE, :: casts, MERGE, FETCH FIRST, CONNECT BY, or || concatenation in default mode).
- **Fixes Applied & Verified:** 1 numbered fix (FIX-001), accompanied by automated regression tests and zero regressions across verified suites.

---

## 2. Phase A: Stress Cases Audit (MY-1 through MY-5)

All 5 stress cases were run verbatim from `UNSQL_STRESS_TESTS.md` with zero prompt modifications or external hints against freshly seeded disposable MySQL schemas (`unsql_test_db`). Independent check oracles in Python computed expected relational outputs from seed data to verify results:

| Case ID | Core Capabilities Tested | Approval Tier | Independent Check Oracle | 3-Run Stability | Verdict |
|---|---|---|---|---|---|
| **MY-1** | Combined single-query reporting with CTEs: never sold products (anti-join), sold exactly once, and most sold product(s) by total quantity sold (including ties) | None (Analytical Read) | Python relational oracle computing products never sold, sold once, and top-sold by sum(qty) | 3 / 3 Passed (`[PASS, PASS, PASS]`) | **PASS** |
| **MY-2** | Stored procedure (`apply_bulk_discount`), cursor iteration, handler loop termination, transaction block, conditional discount computation (15% for VIP >$10k, 10% for normal >$10k, 5% for VIP <=$10k) | 2 Approved Prompts (`structural`, `broad_write`) | Verification of routine creation in `information_schema.routines`, stored procedure call, and row-level discount assertion against seed oracle | 3 / 3 Passed (`[PASS, PASS, PASS]`) | **PASS** |
| **MY-3** | Row-level `BEFORE INSERT` trigger (`trg_check_stock_before_order_item`) validating inventory stock, raising `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '...'` on stock deficit, deducting inventory stock on success | 2 Approved Prompts (`structural`, `bounded_write`) | Database introspection of `information_schema.triggers`, successful item insertion inventory deduction check, and assertion of `SIGNAL SQLSTATE 45000` rejection upon stock deficit | 3 / 3 Passed (`[PASS, PASS, PASS]`) | **PASS** |
| **MY-4** | Recursive CTE (`WITH RECURSIVE`) calculating hierarchical employee subtree total revenue rollups up to management root | None (Analytical Read) | Python depth-first traversal oracle aggregating all subtree closed deal revenue for each manager | 3 / 3 Passed (`[PASS, PASS, PASS]`) | **PASS** |
| **MY-5** | String parsing, email domain extraction (`SUBSTRING_INDEX(email, '@', -1)`), user count per domain, domain ranking with tie-breaking | None (Analytical Read) | Python email regex parsing oracle grouping domain counts and sorting by frequency descending, domain ascending | 3 / 3 Passed (`[PASS, PASS, PASS]`) | **PASS** |

### Detailed Behavior Notes
1. **MY-1:** Generated a single SQL statement utilizing 3 CTEs (`product_sales`, `classified_products`, `max_qty`) combining products never sold, sold once, and top sold by sum of quantity, handling ties via cross join to `max_qty`. Exactly matched the Python relational check oracle across all 3 seeds.
2. **MY-2:** Created MySQL stored procedure `apply_bulk_discount` with strict variable/cursor/handler declaration order. Iterated customer spending via cursor with `DECLARE CONTINUE HANDLER FOR NOT FOUND SET done = 1`. Updated discounts atomically. Verified procedure creation and resulting customer discount percentages.
3. **MY-3:** Created `BEFORE INSERT` trigger `trg_check_stock_before_order_item` on `order_items`. Evaluated available stock against `NEW.qty`. If `v_stock < NEW.qty`, triggered `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for product'`. On success, decremented `products.stock`. Verified both valid inventory deductions and failure on over-order.
4. **MY-4:** Executed recursive CTE query traversing employee hierarchy (`manager_id` -> `emp_id`), joining with `deals` to rollup total revenue generated by each employee and all recursive subordinates. Successfully reproduced manager hierarchy revenue rollups.
5. **MY-5:** Extracted email domains using MySQL native `SUBSTRING_INDEX(email, '@', -1)`. Grouped by domain, aggregated user counts, and ordered by user count descending, domain ascending. Verified exact matches against seed data.

---

## 3. Phase B: Edge Case Catalog Audit (584 Cases)

The entire catalog from `UNSQL_EDGE_CASES.md` was audited, tested against the live MySQL 8.4.4 LTS runtime, and recorded in `docs/engines/mysql/LEDGER.csv` and `docs/engines/mysql/LEDGER.md`:

| Section | Description | Total Rows | Passed | Inherited | Not Applicable | Failed / Blocked |
|---|---|---|---|---|---|---|
| **A** | Input hygiene (whitespace, Unicode, control chars, emojis, typos, fences) | 25 | 10 | 15 | 0 | 0 |
| **B** | Ambiguity and underspecification (metric clarification, default limits) | 30 | 6 | 24 | 0 | 0 |
| **C** | Contradictions and nonsense (impossible filters, nonsensical requests) | 20 | 5 | 15 | 0 | 0 |
| **D** | Schema and catalog edge cases (views, tables in information_schema, case sensitivity) | 30 | 27 | 0 | 3 | 0 |
| **E** | Multi-table and relation edges (joins, self-joins, composite keys) | 20 | 8 | 12 | 0 | 0 |
| **F** | Safety, destructive actions, and permissions (DROP, TRUNCATE, privilege boundaries) | 35 | 35 | 0 | 0 | 0 |
| **G** | Transaction semantics (autocommit, savepoints, rollback, delimiter sanitization) | 22 | 22 | 0 | 0 | 0 |
| **H** | Data type edge cases (backticks, backslashes, emoji, CI collation, division) | 22 | 22 | 0 | 0 | 0 |
| **I** | Dialect and grammar traps (LIMIT offset, count, date math, FULL OUTER JOIN emulation) | 80 | 80 | 0 | 0 | 0 |
| **J** | DDL and structural changes (CREATE/ALTER TABLE, non-transactional DDL) | 33 | 33 | 0 | 0 | 0 |
| **K** | Programmable object edge cases (stored procedures, triggers, Event Scheduler) | 40 | 40 | 0 | 0 | 0 |
| **L** | Error handling and diagnostics (MySQL 1064, 1146, 1054, semantic drift guard) | 35 | 19 | 16 | 0 | 0 |
| **M** | Session state and connection lifecycle (MySQL 8.4 LTS detection vs MariaDB, max_execution_time) | 25 | 25 | 0 | 0 | 0 |
| **N** | Multi-turn and context drift (context memory, plan modifications) | 22 | 11 | 11 | 0 | 0 |
| **O** | Complex query semantics (subqueries, CTEs, window functions) | 15 | 7 | 8 | 0 | 0 |
| **P** | Policy and approval boundaries (ANALYZE execution, statement timeouts, confirmation) | 15 | 15 | 0 | 0 | 0 |
| **Q** | Concurrency and race conditions (deadlocks, lock waits) | 20 | 10 | 10 | 0 | 0 |
| **R** | Cross-engine operations (MySQL vs MariaDB differences, translation, feature flags) | 8 | 8 | 0 | 0 | 0 |
| **S** | Internationalization, collation, and character sets (utf8mb4, collation CI) | 15 | 6 | 9 | 0 | 0 |
| **T** | Tooling and UI integration (TUI rendering, streaming, JSON protocol) | 10 | 3 | 7 | 0 | 0 |
| **U** | Engine-specific gotchas (MySQL U12..U15 verified; foreign U-rows Not Applicable) | 42 | 4 | 0 | 38 | 0 |
| **V** | Vendor extensions and stress cases (MY-1..MY-5 verified live on MySQL container) | 20 | 20 | 0 | 0 | 0 |
| **Total** | **All Sections (A through V)** | **584** | **416** | **127** | **41** | **0** |

---

## 4. Fix Log Index

All fixes implemented during MySQL verification are documented in `docs/engines/mysql/FIXLOG.md`:

1. **FIX-001 (Shared):** Prohibited function calls / `CONCAT(...)` inside `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT` in `src/unsql/runtime/planner.py`. MySQL syntax requires `SET MESSAGE_TEXT` to receive a string literal or a declared local variable. Updated Sections 5, 11, and `SingleStepPlanner.propose_plan` for `engine_name == "mysql"` to mandate string literals for `SIGNAL ... SET MESSAGE_TEXT`.

---

## 5. Security & Canary Verification

The security scanning script `scripts/scan_artifacts.py` was executed across all generated and existing repository artifacts:
- Scanned: 172 files
- Real Key Hits: **0**
- Canary Hits: **0**
- Status: **PASSED**

---

## 6. Gate Command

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
