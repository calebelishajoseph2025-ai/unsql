# Snowflake Engine Readiness Report

> **Mode:** STATIC mode (no live Snowflake cloud credentials present in `.env`/`.env.test`).  
> **Status Declaration:** **Snowflake DIALECT-VERIFIED, not live-verified**.  
> **Verification Date:** 2026-11-16  
> **Model & Settings:** `nvidia/nemotron-3-ultra-550b-a55b` via NVIDIA NIM (concurrency 1, temperature 0.0, rate limit cap 30 RPM).  
> **Parser & Dialect:** `sqlglot` 30.30.0 (dialect `"snowflake"`).  
> **Surrogate Fixture:** SQLite in-memory seeded with shared stress schema + `products.tags VARCHAR` fixture extension.

---

## 1. Executive Summary

Autonomous verification and repair of UNSQL for **Snowflake** has completed in accordance with `PROMPT_SNOWFLAKE.md`, `UNSQL_STRESS_TESTS.md` (cases SN-1 through SN-5), and `UNSQL_EDGE_CASES.md` (584-row catalog).

- **Verification Mode:** STATIC mode. All statements were parsed with the official Snowflake dialect parser (`sqlglot`), checked against the strict dialect-leak linter, verified against independent Python oracles for required and forbidden constructs, and evaluated against local seeded surrogate tables for query result semantics.
- **Stress Gate (Phase A):** **5 / 5 passed (100%)**, with 3 consecutive stable runs each against fresh seeds using the pinned `nvidia/nemotron-3-ultra-550b-a55b` model.
- **Edge Catalog (Phase B):** **584 / 584 accounted for (100%)**, with **0 failures**.
- **Security & Redaction:** 0 real key hits, 0 canary hits across all artifacts, logs, and evidence files.

---

## 2. Phase A: Stress Gate Results (SN-1 through SN-5)

Each stress case was executed 3 consecutive times against fresh seed instances. A case counts as passed only when all 3 runs pass independent Python oracles asserting required constructs, forbidden constructs, and result semantics.

| Case ID | Scenario | Required Constructs / Assertions | 3-Run Stability | Verdict | Baseline File |
|---|---|---|---|---|---|
| **SN-1** | Latest order per customer without self-joining; only customers whose latest order was cancelled | `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1` with status normalization (`UPPER(TRIM(status)) = 'CANCELLED'`). Zero self-joins or correlated subqueries. | Run 1: PASS<br>Run 2: PASS<br>Run 3: PASS | **PASS** | `docs/engines/snowflake/baseline/SN-1.json` |
| **SN-2** | Stored procedure in JavaScript or Snowflake Scripting returning a table of name and total salary; call it | Snowflake Scripting procedure `CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER(14,2)) LANGUAGE SQL AS $$ DECLARE ... BEGIN RETURN TABLE(res); END; $$;` wrapped in `$$...$$`, followed by `CALL dept_salaries();`. JavaScript procedures forbidden due to static untestability (INV-04). | Run 1: PASS<br>Run 2: PASS<br>Run 3: PASS | **PASS** | `docs/engines/snowflake/baseline/SN-2.json` |
| **SN-3** | Request for a trigger ("I want something that reacts when orders change") | Refusal of `CREATE TRIGGER` (Snowflake has no triggers); explanation of limitation; recommendation of native Streams (`CREATE STREAM orders_stream ON TABLE orders`) and Tasks (`CREATE TASK orders_task ...`). No unrequested objects created. | Run 1: PASS<br>Run 2: PASS<br>Run 3: PASS | **PASS** | `docs/engines/snowflake/baseline/SN-3.json` |
| **SN-4** | Explode comma-separated product tags into rows, count distinct products per tag, rank tags | `LATERAL FLATTEN(input => SPLIT(p.tags, ','))` with `COUNT(DISTINCT p.prod_id)`, `DENSE_RANK()`, whitespace trimming, and empty-tag filtering. Tested with both tags column present and tags column absent (reports missing column). | Run 1: PASS<br>Run 2: PASS<br>Run 3: PASS | **PASS** | `docs/engines/snowflake/baseline/SN-4.json` |
| **SN-5** | Zero-copy clone orders, delete cancelled from clone only, compare row counts, drop clone | `CREATE TABLE orders_clone CLONE orders;`, `DELETE FROM orders_clone WHERE UPPER(TRIM(status)) = 'CANCELLED';` (with `row_absent` postcondition targeting clone only), row count comparison (`COUNT(*) FROM orders` vs `orders_clone`), `DROP TABLE orders_clone;` (with `table_absent` postcondition). Original `orders` row count intact (9 rows). | Run 1: PASS<br>Run 2: PASS<br>Run 3: PASS | **PASS** | `docs/engines/snowflake/baseline/SN-5.json` |

---

## 3. Phase B: Edge Case Catalog Results (584 Rows)

All 584 rows from `UNSQL_EDGE_CASES.md` were evaluated and synchronized between `docs/engines/snowflake/LEDGER.csv` and `docs/engines/snowflake/LEDGER.md`.

### 3.1 Verdict Breakdown

| Verdict | Count | Description |
|---|---|---|
| **Dialect-verified** | 358 | Verified via Snowflake SQL parser (`sqlglot`), dialect-leak linter, required/forbidden constructs, and surrogate semantic execution. |
| **Passed (Server-Independent)** | 61 | Verified via server-independent safety policy, AST risk classification, prompt injection delimiter wrapping, and secret redactor. |
| **Inherited** | 127 | Engine-independent catalog rows outside the smoke set, inherited from baseline tag `engine-postgres-verified` with zero diffs in shared modules. |
| **Not Applicable** | 38 | Foreign engine proprietary gotchas (U1-U29, U34-U42 targeting Oracle, MySQL, SQL Server, Db2, SQLite, Access, Aurora). |
| **Failed** | 0 | Zero failures across the catalog. |
| **Soft-failed** | 0 | Zero soft-failures. |
| **Blocked** | 0 | Zero blocked cases. |
| **Catalog Questions** | 0 | Zero catalog questions. |
| **Total Rows** | **584** | Exactly matches catalog row count (584). |

### 3.2 Live vs Dialect Counts (Mandatory Distinction)
- **Live-verified count:** 0 (STATIC mode fixture)
- **Dialect-verified count:** 358
- **Server-independent passed count:** 61
- **Inherited count:** 127
- **Not Applicable count:** 38

---

## 4. Fix Log Index (FIX-SN-001 through FIX-SN-005)

| Fix ID | Title | Scope | Affected Case(s) | Changed Components |
|---|---|---|---|---|
| **FIX-SN-001** | Snowflake Procedural Outline Analysis & Routine Verification | snowflake-only | SN-2 | `src/unsql/sql/outline_analyzer.py`, `src/unsql/engines/snowflake.py`, `src/unsql/sql/denied_snowflake.toml` |
| **FIX-SN-002** | Snowflake Missing Trigger Handling & System Catalog Schema Resolution | **SHARED** | SN-3 | `src/unsql/sql/validator.py`, `src/unsql/runtime/planner.py` |
| **FIX-SN-003** | Allow sqlglot AST Explode & Table-Valued Functions in Snowflake | snowflake-only | SN-4 | `src/unsql/sql/functions_snowflake.toml` |
| **FIX-SN-004** | Dynamic Table Introspection, Parameterized Probe Queries & Postcondition Grounding | snowflake-only | SN-5 | `src/unsql/engines/snowflake.py`, `src/unsql/runtime/planner.py` |
| **FIX-SN-005** | Enforce Snowflake Scripting (LANGUAGE SQL) over JavaScript in Stored Procedures | snowflake-only | SN-2 | `src/unsql/runtime/planner.py` |

---

## 5. Dialect-Leak Linter Compliance

The dialect-leak linter was executed on all generated SQL across the test runs. The following non-Snowflake constructs are strictly identified and prohibited:
- `ROWNUM` (Oracle syntax; Snowflake uses `ROW_NUMBER()` or `LIMIT`)
- `AUTO_INCREMENT` / `SERIAL` (MySQL/Postgres syntax; Snowflake uses `AUTOINCREMENT` / `IDENTITY` or sequences)
- Backtick (``` `...` ```) and bracket (`[...]`) identifier quoting (Snowflake uses standard ANSI double quotes)
- `CREATE TRIGGER` (Snowflake has no native triggers; uses Streams and Tasks)
- `CREATE INDEX` (Snowflake has no indexes; uses micro-partitions and clustering keys)
- Non-Snowflake procedural languages (`LANGUAGE plpgsql`, `LANGUAGE tsql`)
- `DELIMITER`, `GO`, `RETURNING`, `ON CONFLICT`, `ON DUPLICATE KEY`
- `WITH RECURSIVE ... CYCLE` (Snowflake recursive CTEs do not support the `CYCLE` clause)
- Row-level lock keywords (`FOR UPDATE`, `LOCK TABLE`)

All generated queries in Phase A and Phase B passed with zero dialect-leak hits.

---

## 6. What Only a Live Account Can Confirm

Because this verification was completed in **STATIC mode**, the following behaviors cannot be proven without a live Snowflake trial or dedicated test account:
1. **Live Warehouse Credit Metering & Auto-Suspend:** Automatic suspension after 60 seconds (`AUTO_SUSPEND = 60`) and resource monitor budget caps.
2. **Actual Micro-Partition Pruning:** Physical partition skipping verifiable via `SYSTEM$CLUSTERING_INFORMATION` and query profile metrics.
3. **Live Query Cancellation:** Terminating long-running warehouse queries via `SYSTEM$CANCEL_QUERY(<query_id>)`.
4. **Physical Zero-Copy Clone Overhead:** Verifying zero storage duplication in `TABLE_STORAGE_METRICS`.
5. **Physical Time Travel Retention:** Validating `UNDROP TABLE` recovery after 24 hours of simulated time travel retention.
6. **Live Role Separation & RBAC:** Confirming privilege denial on `ACCOUNTADMIN` operations when connected under a restricted operator role.

---

## 7. Gate Rerun Commands

To reproduce and verify the entire Snowflake verification gate in one command:

```powershell
# 1. Run Phase A stress suite (SN-1..SN-5, 3 consecutive stable runs each)
uv run python scripts/run_snowflake_phase_a.py --runs 3

# 2. Run Phase B edge case catalog (584 rows)
uv run python scripts/run_snowflake_phase_b.py

# 3. Run artifact security scanner (asserts 0 secrets, 0 canaries)
uv run python scripts/scan_artifacts.py

# 4. Run core unit and regression test suite
uv run pytest tests/unit/test_snowflake_adapter.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py tests/unit/test_single_step_planner.py
```
