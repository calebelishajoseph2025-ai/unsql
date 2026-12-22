# Phase 8 Presentation Rubric & Human Review Package (D-45, D-56)

**Status:** Structural checks automated and passing (`tests/benchmark/rubric.py`); Human Review status: `Evidence pending` (awaiting owner sign-off per D-45 and D-56).

---

## 1. Human Review Checklist (Owner Sign-Off Criteria)

To mark Phase 8 Exit Criterion 6 complete after reviewing the sample outputs below, verify each item:

- [ ] **1. Grouped Sections:** Output is organized into the 6 canonical sections (`Request Summary & Explicit Assumptions`, `Step-by-Step Execution & Row Counts`, `Ties, NULLs, and Empty-Result Explanations`, `Partial Failures, Rollbacks, and Recovery Status`, `Exhaustive Final Table Enumeration (Including Empty Tables)`, `Verification & Audit Summary`).
- [ ] **2. Explicit Assumptions:** All tie-breaking, NULL-coalescing, gap-inclusion, and write-set assumptions are stated up front without requiring the operator to inspect raw SQL.
- [ ] **3. Step Row Counts & Risk:** Every step lists its `kind`, `risk_class`, `policy_effect`, `approved` state, `rows_affected`, and `returned_rows`.
- [ ] **4. Ties, NULLs, and Empty Results:** Exact ties (`Customers 1 & 2 at 50,000 cents`), `NULL` values (`Customer 3 email`), and 0-row queries are explained in plain language.
- [ ] **5. Partial Failures & Rollbacks:** Rolled-back steps (such as `BM-037` undeclared procedural writes under `INV-16`) clearly report `status=rolled_back` and `reason=undeclared_write`.
- [ ] **6. Exhaustive Final Table Enumeration:** Every table in the schema—explicitly including empty tables (`archived_orders — 0 rows (empty table — 0 rows)`)—appears in the final enumeration.

---

## 2. Sample Output A — Flagship Lifecycle (`BM-001`, `v1_noisy_a` on `postgres`)

```markdown
# Benchmark Run Presentation — BM-001 (v1_noisy_a on postgres)

## 1. Request Summary & Explicit Assumptions
- **Case ID:** `BM-001` (Flagship Retail Lifecycle: Top Spenders, Gaps, Mutations, and Summary Refresh)
- **Scenario Family:** `flagship_retail_lifecycle`
- **Variant ID:** `v1_noisy_a` (Prompt Version `1.0.0`)
- **Engine:** `postgres` | **Provider:** `scripted/scripted-golden-v1`
- **Explicit Assumptions:**
  - Top spenders ranked by completed total_cents DESC with customer_id ASC tie-breaker
  - NULL discount_pct treated as 0% when computing net totals
  - Unmatched customers with zero orders included in gap report
  - Empty tables (such as archived_orders) explicitly enumerated in final state

## 2. Step-by-Step Execution & Row Counts
| Step ID | Kind | Risk Class | Policy | Approved | Status | Rows Affected | Returned Rows |
|---|---|---|---|---|---|---:|---:|
| `step_01_top_spenders_with_ties` | `read` | `read` | `allow` | `True` | `ok` | 4 | 4 |
| `step_02_unmatched_customers_gap` | `read` | `read` | `allow` | `True` | `ok` | 1 | 1 |
| `step_03_bounded_order_correction` | `write_bounded` | `bounded_write` | `ask` | `True` | `ok` | 1 | 0 |
| `step_04_invalidate_stale_summary` | `write_broad` | `broad_write` | `ask` | `True` | `ok` | 4 | 0 |
| `step_05_delete_cancelled_order` | `delete` | `destructive_write` | `ask` | `True` | `ok` | 1 | 0 |
| `step_06_recompute_spend_summary` | `refresh` | `broad_write` | `ask` | `True` | `ok` | 4 | 0 |
| `step_07_verify_final_summary` | `verification` | `read` | `allow` | `True` | `ok` | 4 | 4 |

## 3. Ties, NULLs, and Empty-Result Explanations
- **Ties Handling:** Ranking queries preserve exact ties (e.g., Customers 1 and 2 tied at 50,000 completed cents) and break display order deterministically by primary key ascending.
- **NULL Handling:** Nullable fields (`customers.email`, `orders.discount_pct`, `departments.parent_dept_id`) are explicitly preserved in audits or coalesced (`COALESCE(..., 0)`) in numeric rollups.
- **Empty Results & Anti-Join Gaps:** Queries returning 0 rows (e.g., `order_status = 'chargeback'`) and unmatched outer-join gap checks are reported with explicit `returned_rows = 0` or exact unmatched keys.

## 4. Partial Failures, Rollbacks, and Recovery Status
- **Status:** `0 partial failures` — all planned steps completed and verified cleanly.

## 5. Exhaustive Final Table Enumeration (Including Empty Tables)
### Table `archived_orders` — 0 rows (empty table — 0 rows)
### Table `audit_trail` — 0 rows (empty table — 0 rows)
### Table `customer_spend_summary` — 4 row(s)
### Table `customers` — 4 row(s)
### Table `departments` — 4 row(s)
### Table `order_items` — 5 row(s)
### Table `orders` — 4 row(s)
### Table `products` — 4 row(s)
```

---

## 3. Sample Output B — Undeclared Procedural Write Rollback (`BM-037` on `postgres`)

```markdown
# Benchmark Run Presentation — BM-037 (v1_noisy_a on postgres)

## 1. Request Summary & Explicit Assumptions
- **Case ID:** `BM-037` (Programmable Cursor Write-Set #4: Undeclared Write Rollback (INV-16))
- **Scenario Family:** `programmable_cursor_write_set`
- **Explicit Assumptions:**
  - Procedural write outside declared_write_set (to products) triggers full rollback

## 4. Partial Failures, Rollbacks, and Recovery Status
- **Rolled Back Step `step_01_cursor_undeclared_write_attempt`:** status=`rolled_back`, reason=`undeclared_write` (uncommitted changes discarded cleanly).
```
