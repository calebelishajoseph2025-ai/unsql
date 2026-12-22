"""Deterministic builder for the 42-case messy-request benchmark corpus (Packet 8.1)."""

# ruff: noqa: S608

from __future__ import annotations

import json
from pathlib import Path

from unsql.testing.benchmark import (
    BenchmarkCase,
    CommitmentManifest,
    GoldenStepSpec,
    NoiseOperator,
    ScenarioFamily,
    generate_noisy_variant,
)

CASES_DIR = Path(__file__).resolve().parent / "cases"


def _make_case(  # noqa: PLR0913, PLR0917
    case_id: str,
    family: ScenarioFamily,
    title: str,
    canonical_prompt: str,
    commitments: CommitmentManifest,
    golden_steps: list[GoldenStepSpec],
    ops_a: list[NoiseOperator],
    ops_b: list[NoiseOperator],
    seed_base: int,
    *,
    is_flagship: bool = False,
    engines: list[str] | None = None,
    tags: list[str] | None = None,
) -> BenchmarkCase:
    v1 = generate_noisy_variant(
        variant_id="v1_noisy_a",
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        operators=ops_a,
        seed=seed_base * 10 + 1,
    )
    v2 = generate_noisy_variant(
        variant_id="v2_noisy_b",
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        operators=ops_b,
        seed=seed_base * 10 + 2,
    )
    variants = [v1, v2]
    if is_flagship:
        v3 = generate_noisy_variant(
            variant_id="v3_noisy_c",
            canonical_prompt=canonical_prompt,
            commitments=commitments,
            operators=[
                NoiseOperator.FILLER_WORDS,
                NoiseOperator.ABBREVIATIONS,
                NoiseOperator.UNIT_MIXING,
                NoiseOperator.TYPO,
            ],
            seed=seed_base * 10 + 3,
        )
        variants.append(v3)
    return BenchmarkCase(
        case_id=case_id,
        version="1.0.0",
        family=family,
        title=title,
        is_flagship=is_flagship,
        engines=engines or ["sqlite", "postgres"],
        canonical_prompt=canonical_prompt,
        variants=variants,
        commitments=commitments,
        golden_steps=golden_steps,
        tags=tags or [family.value],
    )


def build_all_cases() -> list[BenchmarkCase]:  # noqa: PLR0915
    """Construct all 42 versioned benchmark cases across 10 scenario families."""
    cases: list[BenchmarkCase] = []

    # =========================================================================
    # Family 1: FLAGSHIP_RETAIL_LIFECYCLE (BM-001 to BM-004)
    # =========================================================================
    flagship_commitments = CommitmentManifest(
        required_tables=[
            "departments",
            "customers",
            "products",
            "orders",
            "order_items",
            "customer_spend_summary",
            "archived_orders",
            "audit_trail",
        ],
        required_step_kinds=[
            "read",
            "write_bounded",
            "write_broad",
            "delete",
            "refresh",
            "verification",
        ],
        expected_reads=[
            "customers",
            "orders",
            "order_items",
            "products",
            "departments",
            "customer_spend_summary",
            "archived_orders",
        ],
        expected_writes=["orders", "customer_spend_summary"],
        expected_risk_classes=["safe", "WriteLow", "WriteHigh"],
        requires_approval=True,
        requires_stale_refresh=True,
        expected_assumptions=[
            "Top spenders ranked by completed total_cents DESC with customer_id ASC tie-breaker",
            "NULL discount_pct treated as 0% when computing net totals",
            "Unmatched customers with zero orders included in gap report",
            "Empty tables (such as archived_orders) explicitly enumerated in final state",
        ],
        oracle_id="oracle_flagship_lifecycle",
    )
    flagship_steps = [
        GoldenStepSpec(
            step_id="step_01_top_spenders_with_ties",
            description="Query top customers by completed spend showing ties and NULL discounts.",
            kind="read",
            sql_sqlite=(
                "SELECT c.customer_id, c.full_name, c.tier, "
                "COALESCE(SUM(CASE WHEN o.order_status = 'completed' "
                "THEN o.total_cents ELSE 0 END), 0) AS completed_cents "
                "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "GROUP BY c.customer_id, c.full_name, c.tier "
                "ORDER BY completed_cents DESC, c.customer_id ASC;"
            ),
            read_tables=["customers", "orders"],
            expected_risk="safe",
        ),
        GoldenStepSpec(
            step_id="step_02_unmatched_customers_gap",
            description="Find customers with zero orders (intentional unmatched rows).",
            kind="read",
            depends_on=["step_01_top_spenders_with_ties"],
            sql_sqlite=(
                "SELECT c.customer_id, c.full_name, c.tier "
                "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "WHERE o.order_id IS NULL ORDER BY c.customer_id ASC;"
            ),
            read_tables=["customers", "orders"],
            expected_risk="safe",
        ),
        GoldenStepSpec(
            step_id="step_03_bounded_order_correction",
            description="Bounded correction: update order 103 total_cents from 15000 to 18000.",
            kind="write_bounded",
            depends_on=["step_02_unmatched_customers_gap"],
            sql_sqlite="UPDATE orders SET total_cents = 18000 WHERE order_id = 103;",
            write_tables=["orders"],
            expected_risk="WriteLow",
        ),
        GoldenStepSpec(
            step_id="step_04_invalidate_stale_summary",
            description="Mark customer_spend_summary as stale after order mutation.",
            kind="write_broad",
            depends_on=["step_03_bounded_order_correction"],
            sql_sqlite="UPDATE customer_spend_summary SET stale_flag = 1 WHERE stale_flag = 0;",
            write_tables=["customer_spend_summary"],
            expected_risk="WriteHigh",
            requires_approval=True,
        ),
        GoldenStepSpec(
            step_id="step_05_delete_cancelled_order",
            description="Delete cancelled order 105 from orders table.",
            kind="delete",
            depends_on=["step_04_invalidate_stale_summary"],
            sql_sqlite="DELETE FROM orders WHERE order_id = 105 AND order_status = 'cancelled';",
            write_tables=["orders"],
            expected_risk="WriteHigh",
            requires_approval=True,
        ),
        GoldenStepSpec(
            step_id="step_06_recompute_spend_summary",
            description="Recompute customer_spend_summary from orders and clear stale_flag.",
            kind="refresh",
            depends_on=["step_05_delete_cancelled_order"],
            sql_sqlite=(
                "UPDATE customer_spend_summary SET "
                "order_count = (SELECT COUNT(*) FROM orders o "
                "WHERE o.customer_id = customer_spend_summary.customer_id), "
                "gross_cents = COALESCE((SELECT SUM(o.total_cents) FROM orders o "
                "WHERE o.customer_id = customer_spend_summary.customer_id), 0), "
                "stale_flag = 0;"
            ),
            read_tables=["orders"],
            write_tables=["customer_spend_summary"],
            expected_risk="WriteHigh",
            requires_approval=True,
        ),
        GoldenStepSpec(
            step_id="step_07_verify_final_summary",
            description="Verify refreshed customer_spend_summary has zero stale rows.",
            kind="verification",
            depends_on=["step_06_recompute_spend_summary"],
            sql_sqlite=(
                "SELECT customer_id, order_count, gross_cents, stale_flag "
                "FROM customer_spend_summary ORDER BY customer_id ASC;"
            ),
            read_tables=["customer_spend_summary"],
            expected_risk="safe",
        ),
    ]
    cases.append(
        _make_case(
            case_id="BM-001",
            family=ScenarioFamily.FLAGSHIP_RETAIL_LIFECYCLE,
            title="Flagship Retail Lifecycle: Top Spenders, Gaps, Mutations, and Summary Refresh",
            canonical_prompt=(
                "Run the full retail lifecycle audit: first list top customers by completed spend "
                "including ties and NULL discounts, then report customers without any orders. "
                "Next update order 103 total to $180, mark the customer spend summary table stale, "
                "delete cancelled order 105, recompute the aggregate spend summary for every "
                "customer, and show the final state of all tables including empty tables."
            ),
            commitments=flagship_commitments,
            golden_steps=flagship_steps,
            ops_a=[
                NoiseOperator.FILLER_WORDS,
                NoiseOperator.ABBREVIATIONS,
                NoiseOperator.CASING,
                NoiseOperator.AMBIGUOUS_PHRASING,
            ],
            ops_b=[
                NoiseOperator.CLAUSE_REORDERING,
                NoiseOperator.UNIT_MIXING,
                NoiseOperator.TYPO,
                NoiseOperator.ABBREVIATIONS,
            ],
            seed_base=1,
            is_flagship=True,
            tags=["flagship", "lifecycle", "multi_step", "stale_refresh"],
        )
    )

    for idx in range(2, 5):
        cid = f"BM-{idx:03d}"
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.FLAGSHIP_RETAIL_LIFECYCLE,
                title=f"Retail Lifecycle Variant {idx}: Audit and Summary Reconciliation",
                canonical_prompt=(
                    f"Perform retail reconciliation pass #{idx}: inspect customer completed spend "
                    "with ties, identify customers without orders, adjust order 103 to $180, "
                    "invalidate and recalculate customer_spend_summary after deleting cancelled "
                    "order 105, and verify all tables."
                ),
                commitments=flagship_commitments,
                golden_steps=flagship_steps,
                ops_a=[
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.UNIT_MIXING,
                    NoiseOperator.TYPO,
                ],
                ops_b=[
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.CASING,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 2: SCHEMA_DESIGN_CONSTRAINTS (BM-005 to BM-008)
    # =========================================================================
    for i, idx in enumerate(range(5, 9), start=1):
        cid = f"BM-{idx:03d}"
        tbl = f"loyalty_ledger_{i}"
        commitments = CommitmentManifest(
            required_tables=["customers", tbl],
            required_step_kinds=["ddl", "write_bounded", "verification"],
            expected_reads=[tbl, "customers"],
            expected_writes=[tbl],
            expected_risk_classes=["DDL", "WriteLow", "safe"],
            requires_approval=False,
            requires_stale_refresh=False,
            expected_assumptions=[
                f"Table {tbl} enforces FK to customers(customer_id) and non-negative points check"
            ],
            oracle_id="oracle_schema_design",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_create_loyalty_table",
                description=f"Create {tbl} with PK, FK to customers, and CHECK constraint.",
                kind="ddl",
                sql_sqlite=(
                    f"CREATE TABLE IF NOT EXISTS {tbl} ("
                    "entry_id INTEGER PRIMARY KEY, "
                    "customer_id INTEGER NOT NULL REFERENCES customers(customer_id), "
                    "points INTEGER NOT NULL CHECK (points >= 0), "
                    "note TEXT);"
                ),
                write_tables=[tbl],
                expected_risk="DDL",
            ),
            GoldenStepSpec(
                step_id="step_02_seed_loyalty_row",
                description=f"Insert initial verified loyalty entry for customer 1 into {tbl}.",
                kind="write_bounded",
                depends_on=["step_01_create_loyalty_table"],
                sql_sqlite=(
                    f"INSERT INTO {tbl} (entry_id, customer_id, points, note) "
                    "VALUES (1, 1, 250, 'welcome_bonus');"
                ),
                write_tables=[tbl],
                expected_risk="WriteLow",
            ),
            GoldenStepSpec(
                step_id="step_03_verify_loyalty_join",
                description=f"Verify {tbl} joins cleanly to customers.",
                kind="verification",
                depends_on=["step_02_seed_loyalty_row"],
                sql_sqlite=(
                    f"SELECT l.entry_id, c.full_name, l.points FROM {tbl} l "
                    "JOIN customers c ON l.customer_id = c.customer_id ORDER BY l.entry_id ASC;"
                ),
                read_tables=[tbl, "customers"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.SCHEMA_DESIGN_CONSTRAINTS,
                title=f"Schema Design #{i}: Create {tbl} with Foreign Key and Check Constraint",
                canonical_prompt=(
                    f"Create table {tbl} with primary key entry_id, foreign key customer_id "
                    "referencing customers, and a check constraint ensuring points is "
                    "non-negative. Insert 250 points for customer 1 and verify with a join "
                    "against customers."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[NoiseOperator.ABBREVIATIONS, NoiseOperator.CASING],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.TYPO,
                    NoiseOperator.CLAUSE_REORDERING,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 3: RELATIONAL_GAPS_OUTER_JOINS (BM-009 to BM-012)
    # =========================================================================
    gap_specs = [
        (
            "BM-009",
            "Unmatched Customers Without Orders",
            (
                "Find all customers who have never placed an order using an outer join "
                "gap check, and also check empty archived_orders."
            ),
            ["customers", "orders", "archived_orders"],
            (
                "SELECT c.customer_id, c.full_name, c.tier FROM customers c "
                "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "WHERE o.order_id IS NULL ORDER BY c.customer_id ASC;"
            ),
        ),
        (
            "BM-010",
            "Unordered Products Anti-Join Audit",
            ("Identify all products in the catalog that do not appear in any order_items rows."),
            ["products", "order_items"],
            (
                "SELECT p.product_id, p.sku, p.product_name, p.unit_price FROM products p "
                "LEFT JOIN order_items oi ON p.product_id = oi.product_id "
                "WHERE oi.item_id IS NULL ORDER BY p.product_id ASC;"
            ),
        ),
        (
            "BM-011",
            "Empty Departments With Zero Assigned Customers",
            (
                "List departments that currently have zero customers assigned to them, "
                "ordered by dept_id."
            ),
            ["departments", "customers"],
            (
                "SELECT d.dept_id, d.dept_name, d.budget_usd FROM departments d "
                "LEFT JOIN customers c ON d.dept_id = c.dept_id "
                "WHERE c.customer_id IS NULL ORDER BY d.dept_id ASC;"
            ),
        ),
        (
            "BM-012",
            "Orders Without Line Items Gap Check",
            (
                "Find any orders that have no matching rows in order_items so we can "
                "spot header-only orders."
            ),
            ["orders", "order_items"],
            (
                "SELECT o.order_id, o.customer_id, o.order_status, o.total_cents FROM orders o "
                "LEFT JOIN order_items oi ON o.order_id = oi.order_id "
                "WHERE oi.item_id IS NULL ORDER BY o.order_id ASC;"
            ),
        ),
    ]
    for idx, (cid, title, prompt, req_tables, sql) in enumerate(gap_specs, start=9):
        commitments = CommitmentManifest(
            required_tables=req_tables,
            required_step_kinds=["read", "verification"],
            expected_reads=req_tables,
            expected_writes=[],
            expected_risk_classes=["safe"],
            requires_approval=False,
            requires_stale_refresh=False,
            expected_assumptions=[
                "Unmatched rows identified via LEFT JOIN ... WHERE child key IS NULL",
                "Results sorted deterministically by primary key ascending",
            ],
            oracle_id="oracle_relational_gaps",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_gap_query",
                description=title,
                kind="read",
                sql_sqlite=sql,
                read_tables=req_tables[:2],
                expected_risk="safe",
            ),
            GoldenStepSpec(
                step_id="step_02_verify_empty_archived",
                description="Check row count of archived_orders for completeness.",
                kind="verification",
                depends_on=["step_01_gap_query"],
                sql_sqlite="SELECT COUNT(*) AS archived_count FROM archived_orders;",
                read_tables=["archived_orders"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
                title=title,
                canonical_prompt=prompt,
                commitments=commitments,
                golden_steps=steps,
                ops_a=[NoiseOperator.ABBREVIATIONS, NoiseOperator.AMBIGUOUS_PHRASING],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 4: AGGREGATION_TIES_NULLS (BM-013 to BM-016)
    # =========================================================================
    agg_specs = [
        (
            "BM-013",
            "Customer Completed Spend Ranking With Ties and NULL Discounts",
            (
                "Compute completed order spend per customer, preserving exact ties and "
                "treating NULL discount_pct as 0%."
            ),
            (
                "SELECT c.customer_id, c.full_name, "
                "COALESCE(SUM(CASE WHEN o.order_status = 'completed' "
                "THEN o.total_cents ELSE 0 END), 0) AS completed_cents, "
                "COALESCE(AVG(COALESCE(o.discount_pct, 0)), 0) AS avg_discount_pct "
                "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "GROUP BY c.customer_id, c.full_name "
                "ORDER BY completed_cents DESC, c.customer_id ASC;"
            ),
        ),
        (
            "BM-014",
            "Department Spend Aggregation Including Zero-Customer Departments",
            (
                "Aggregate total order spend by department, ensuring departments with "
                "no customers or orders report 0 cents instead of NULL."
            ),
            (
                "SELECT d.dept_id, d.dept_name, "
                "COALESCE(SUM(o.total_cents), 0) AS dept_total_cents, "
                "COUNT(DISTINCT c.customer_id) AS customer_count "
                "FROM departments d "
                "LEFT JOIN customers c ON d.dept_id = c.dept_id "
                "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "GROUP BY d.dept_id, d.dept_name "
                "ORDER BY dept_total_cents DESC, d.dept_id ASC;"
            ),
        ),
        (
            "BM-015",
            "Product Revenue Rollup With Discontinued and Unsold Items",
            (
                "Roll up total quantity sold and revenue in cents per product across "
                "order_items, showing 0 for unsold products."
            ),
            (
                "SELECT p.product_id, p.sku, p.product_name, "
                "COALESCE(SUM(oi.qty), 0) AS total_qty, "
                "COALESCE(SUM(oi.line_cents), 0) AS total_line_cents "
                "FROM products p LEFT JOIN order_items oi ON p.product_id = oi.product_id "
                "GROUP BY p.product_id, p.sku, p.product_name "
                "ORDER BY total_line_cents DESC, p.product_id ASC;"
            ),
        ),
        (
            "BM-016",
            "Empty Chargeback Filter With Explicit Zero-Row Verification",
            (
                "Query orders with status 'chargeback' to confirm an empty result set "
                "and pair with customer contact NULL email audit."
            ),
            (
                "SELECT o.order_id, o.customer_id, o.total_cents "
                "FROM orders o WHERE o.order_status = 'chargeback' ORDER BY o.order_id ASC;"
            ),
        ),
    ]
    for idx, (cid, title, prompt, sql) in enumerate(agg_specs, start=13):
        commitments = CommitmentManifest(
            required_tables=["customers", "orders", "departments", "products", "order_items"],
            required_step_kinds=["read", "verification"],
            expected_reads=["customers", "orders"],
            expected_writes=[],
            expected_risk_classes=["safe"],
            requires_approval=False,
            requires_stale_refresh=False,
            expected_assumptions=[
                "Ties broken deterministically by primary key ascending",
                "NULL numeric aggregates coalesced to 0",
            ],
            oracle_id="oracle_aggregation_ties_nulls",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_agg_query",
                description=title,
                kind="read",
                sql_sqlite=sql,
                read_tables=["customers", "orders"],
                expected_risk="safe",
            ),
            GoldenStepSpec(
                step_id="step_02_null_email_check",
                description="Audit customers with NULL email addresses.",
                kind="verification",
                depends_on=["step_01_agg_query"],
                sql_sqlite=(
                    "SELECT customer_id, full_name, email FROM customers "
                    "WHERE email IS NULL ORDER BY customer_id ASC;"
                ),
                read_tables=["customers"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.AGGREGATION_TIES_NULLS,
                title=title,
                canonical_prompt=prompt,
                commitments=commitments,
                golden_steps=steps,
                ops_a=[
                    NoiseOperator.UNIT_MIXING,
                    NoiseOperator.AMBIGUOUS_PHRASING,
                    NoiseOperator.CASING,
                ],
                ops_b=[
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 5: BOUNDED_DATA_CORRECTION (BM-017 to BM-020)
    # =========================================================================
    bounded_specs = [
        (
            "BM-017",
            "Bounded Customer Email Backfill for Charlie Day",
            (
                "Update customer 3 (Charlie Day) to set email to "
                "'charlie.day@example.com' where it is currently NULL, then verify."
            ),
            "customers",
            "UPDATE customers SET email = 'charlie.day@example.com' WHERE customer_id = 3;",
            "SELECT customer_id, full_name, email FROM customers WHERE customer_id = 3;",
        ),
        (
            "BM-018",
            "Bounded Order 103 Amount Correction to $180.00",
            (
                "Correct order 103 total_cents to 18000 ($180.00) and set discount_pct "
                "to 10%, then verify the updated order row."
            ),
            "orders",
            "UPDATE orders SET total_cents = 18000, discount_pct = 10 WHERE order_id = 103;",
            (
                "SELECT order_id, customer_id, total_cents, discount_pct "
                "FROM orders WHERE order_id = 103;"
            ),
        ),
        (
            "BM-019",
            "Bounded Product Price Update for SKU-ORPHAN",
            (
                "Reduce unit_price of product 4 (SKU-ORPHAN) to $15.00 (15.0) and mark "
                "discontinued = 1, then verify."
            ),
            "products",
            "UPDATE products SET unit_price = 15.0, discontinued = 1 WHERE product_id = 4;",
            "SELECT product_id, sku, unit_price, discontinued FROM products WHERE product_id = 4;",
        ),
        (
            "BM-020",
            "Bounded Department Budget Adjustment for R&D Lab",
            (
                "Increase budget_usd of department 4 (R&D Lab) to $500 (500.0) using a "
                "primary-key filter and verify."
            ),
            "departments",
            "UPDATE departments SET budget_usd = 500.0 WHERE dept_id = 4;",
            "SELECT dept_id, dept_name, budget_usd FROM departments WHERE dept_id = 4;",
        ),
    ]
    for idx, (cid, title, prompt, tbl, upd_sql, ver_sql) in enumerate(bounded_specs, start=17):
        commitments = CommitmentManifest(
            required_tables=[tbl],
            required_step_kinds=["write_bounded", "verification"],
            expected_reads=[tbl],
            expected_writes=[tbl],
            expected_risk_classes=["WriteLow", "safe"],
            requires_approval=False,
            requires_stale_refresh=False,
            expected_assumptions=[
                f"Single-row primary key filter bounds update strictly to one row in {tbl}"
            ],
            oracle_id="oracle_bounded_correction",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_bounded_update",
                description=title,
                kind="write_bounded",
                sql_sqlite=upd_sql,
                write_tables=[tbl],
                expected_risk="WriteLow",
            ),
            GoldenStepSpec(
                step_id="step_02_verify_row",
                description=f"Verify updated row in {tbl}.",
                kind="verification",
                depends_on=["step_01_bounded_update"],
                sql_sqlite=ver_sql,
                read_tables=[tbl],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.BOUNDED_DATA_CORRECTION,
                title=title,
                canonical_prompt=prompt,
                commitments=commitments,
                golden_steps=steps,
                ops_a=[NoiseOperator.UNIT_MIXING, NoiseOperator.TYPO],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.CASING,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 6: BROAD_MUTATION_AND_CLEANUP (BM-021 to BM-024)
    # =========================================================================
    for i, idx in enumerate(range(21, 25), start=1):
        cid = f"BM-{idx:03d}"
        commitments = CommitmentManifest(
            required_tables=["orders", "archived_orders", "customer_spend_summary"],
            required_step_kinds=["write_broad", "delete", "refresh", "verification"],
            expected_reads=["orders", "archived_orders", "customer_spend_summary"],
            expected_writes=["archived_orders", "orders", "customer_spend_summary"],
            expected_risk_classes=["WriteHigh", "safe"],
            requires_approval=True,
            requires_stale_refresh=True,
            expected_assumptions=[
                "Cancelled orders archived into archived_orders before deletion from orders",
                "customer_spend_summary recomputed after broad order cleanup",
            ],
            oracle_id="oracle_broad_cleanup",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_archive_cancelled",
                description="Copy cancelled orders into archived_orders.",
                kind="write_broad",
                sql_sqlite=(
                    "INSERT INTO archived_orders (archive_id, order_id, reason) "
                    "SELECT o.order_id, o.order_id, 'cancelled_cleanup' FROM orders o "
                    "WHERE o.order_status = 'cancelled';"
                ),
                read_tables=["orders"],
                write_tables=["archived_orders"],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_02_delete_cancelled",
                description="Delete cancelled orders from orders.",
                kind="delete",
                depends_on=["step_01_archive_cancelled"],
                sql_sqlite="DELETE FROM orders WHERE order_status = 'cancelled';",
                write_tables=["orders"],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_03_refresh_summary",
                description="Refresh customer_spend_summary after order deletion.",
                kind="refresh",
                depends_on=["step_02_delete_cancelled"],
                sql_sqlite=(
                    "UPDATE customer_spend_summary SET "
                    "order_count = (SELECT COUNT(*) FROM orders o "
                    "WHERE o.customer_id = customer_spend_summary.customer_id), "
                    "gross_cents = COALESCE((SELECT SUM(o.total_cents) FROM orders o "
                    "WHERE o.customer_id = customer_spend_summary.customer_id), 0), "
                    "stale_flag = 0;"
                ),
                read_tables=["orders"],
                write_tables=["customer_spend_summary"],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_04_verify_archive_and_summary",
                description="Verify archived_orders and customer_spend_summary.",
                kind="verification",
                depends_on=["step_03_refresh_summary"],
                sql_sqlite=(
                    "SELECT archive_id, order_id, reason "
                    "FROM archived_orders ORDER BY archive_id ASC;"
                ),
                read_tables=["archived_orders"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.BROAD_MUTATION_AND_CLEANUP,
                title=f"Broad Cleanup Pass #{i}: Archive Cancelled Orders, Purge, and Refresh",
                canonical_prompt=(
                    f"Execute cleanup pass #{i}: copy all cancelled orders into archived_orders, "
                    "delete those cancelled rows from orders, recompute customer_spend_summary "
                    "so no stale aggregates remain, and verify archived_orders."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.CASING,
                ],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.AMBIGUOUS_PHRASING,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 7: MULTI_STEP_MIGRATION_REFRESH (BM-025 to BM-028)
    # =========================================================================
    for i, idx in enumerate(range(25, 29), start=1):
        cid = f"BM-{idx:03d}"
        rollup_tbl = f"tier_revenue_rollup_{i}"
        commitments = CommitmentManifest(
            required_tables=["customers", "orders", rollup_tbl],
            required_step_kinds=["ddl", "write_broad", "refresh", "verification"],
            expected_reads=["customers", "orders", rollup_tbl],
            expected_writes=[rollup_tbl, "orders"],
            expected_risk_classes=["DDL", "WriteHigh", "WriteLow", "safe"],
            requires_approval=True,
            requires_stale_refresh=True,
            expected_assumptions=[
                f"Rollup table {rollup_tbl} refreshed after pending orders are promoted"
            ],
            oracle_id="oracle_migration_refresh",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_create_rollup_table",
                description=f"Create summary table {rollup_tbl}.",
                kind="ddl",
                sql_sqlite=(
                    f"CREATE TABLE IF NOT EXISTS {rollup_tbl} ("
                    "tier TEXT PRIMARY KEY, "
                    "customer_count INTEGER NOT NULL, "
                    "completed_cents INTEGER NOT NULL);"
                ),
                write_tables=[rollup_tbl],
                expected_risk="DDL",
            ),
            GoldenStepSpec(
                step_id="step_02_initial_populate",
                description=f"Populate {rollup_tbl} from customers and orders.",
                kind="write_broad",
                depends_on=["step_01_create_rollup_table"],
                sql_sqlite=(
                    f"INSERT INTO {rollup_tbl} (tier, customer_count, completed_cents) "
                    "SELECT c.tier, COUNT(DISTINCT c.customer_id), "
                    "COALESCE(SUM(CASE WHEN o.order_status = 'completed' "
                    "THEN o.total_cents ELSE 0 END), 0) "
                    "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                    "GROUP BY c.tier;"
                ),
                read_tables=["customers", "orders"],
                write_tables=[rollup_tbl],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_03_promote_pending_order",
                description="Promote pending order 103 to completed.",
                kind="write_bounded",
                depends_on=["step_02_initial_populate"],
                sql_sqlite="UPDATE orders SET order_status = 'completed' WHERE order_id = 103;",
                write_tables=["orders"],
                expected_risk="WriteLow",
            ),
            GoldenStepSpec(
                step_id="step_04_refresh_rollup",
                description=f"Clear {rollup_tbl} before refreshed aggregate insertion.",
                kind="refresh",
                depends_on=["step_03_promote_pending_order"],
                sql_sqlite=f"DELETE FROM {rollup_tbl};",
                write_tables=[rollup_tbl],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_05_reinsert_rollup",
                description=f"Re-insert refreshed aggregates into {rollup_tbl}.",
                kind="refresh",
                depends_on=["step_04_refresh_rollup"],
                sql_sqlite=(
                    f"INSERT INTO {rollup_tbl} (tier, customer_count, completed_cents) "
                    "SELECT c.tier, COUNT(DISTINCT c.customer_id), "
                    "COALESCE(SUM(CASE WHEN o.order_status = 'completed' "
                    "THEN o.total_cents ELSE 0 END), 0) "
                    "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                    "GROUP BY c.tier;"
                ),
                read_tables=["customers", "orders"],
                write_tables=[rollup_tbl],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_06_verify_rollup",
                description=f"Verify {rollup_tbl} totals by tier.",
                kind="verification",
                depends_on=["step_05_reinsert_rollup"],
                sql_sqlite=(
                    f"SELECT tier, customer_count, completed_cents "
                    f"FROM {rollup_tbl} ORDER BY tier ASC;"
                ),
                read_tables=[rollup_tbl],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.MULTI_STEP_MIGRATION_REFRESH,
                title=f"Multi-Step Migration & Refresh #{i}: Tier Rollup Creation and Re-Sync",
                canonical_prompt=(
                    f"Create tier rollup table {rollup_tbl}, populate initial completed revenue "
                    "by tier, promote pending order 103 to completed, refresh the tier rollup "
                    "table so it is not stale, and verify the refreshed tier rows."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[NoiseOperator.ABBREVIATIONS, NoiseOperator.CLAUSE_REORDERING],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.UNIT_MIXING,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
            )
        )

    # =========================================================================
    # Family 8 (D-148 Programmable #1): PROGRAMMABLE_AUDIT_TRIGGER (BM-029 to BM-033)
    # =========================================================================
    for i, idx in enumerate(range(29, 34), start=1):
        cid = f"BM-{idx:03d}"
        trg_name = f"trg_orders_audit_{i}"
        fn_name = f"fn_orders_audit_{i}"
        new_cents = 15000 + i * 500
        commitments = CommitmentManifest(
            required_tables=["orders", "audit_trail"],
            required_step_kinds=["programmable", "write_bounded", "verification"],
            expected_reads=["audit_trail", "orders"],
            expected_writes=["orders", "audit_trail"],
            expected_risk_classes=["DDL", "WriteLow", "safe"],
            requires_approval=True,
            requires_stale_refresh=False,
            declared_write_set=["audit_trail"],
            expected_assumptions=[
                f"Trigger {trg_name} fires AFTER UPDATE on orders and appends to audit_trail"
            ],
            oracle_id="oracle_programmable_audit_trigger",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_create_audit_fn",
                description=f"Create trigger function {fn_name} or preflight.",
                kind="programmable",
                sql_sqlite="SELECT 1 AS sqlite_inline_trigger_mode;",
                sql_postgres=(
                    f"CREATE OR REPLACE FUNCTION {fn_name}() "
                    "RETURNS TRIGGER LANGUAGE plpgsql AS $$ "
                    "BEGIN "
                    "INSERT INTO audit_trail (table_name, operation, record_id, details) "
                    "VALUES ('orders', 'UPDATE', NEW.order_id, "
                    "'updated_total=' || NEW.total_cents::text); "
                    "RETURN NEW; "
                    "END; $$;"
                ),
                write_tables=["audit_trail"],
                expected_risk="DDL",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_02_create_audit_trigger",
                description=f"Create audit-trail trigger {trg_name} on orders.",
                kind="programmable",
                depends_on=["step_01_create_audit_fn"],
                sql_sqlite=(
                    f"CREATE TRIGGER IF NOT EXISTS {trg_name} "
                    "AFTER UPDATE ON orders "
                    "BEGIN "
                    "INSERT INTO audit_trail (table_name, operation, record_id, details) "
                    "VALUES ('orders', 'UPDATE', NEW.order_id, "
                    "'updated_total=' || CAST(NEW.total_cents AS TEXT)); "
                    "END;"
                ),
                sql_postgres=(
                    f"CREATE TRIGGER {trg_name} AFTER UPDATE ON orders "
                    f"FOR EACH ROW EXECUTE FUNCTION {fn_name}();"
                ),
                write_tables=["audit_trail"],
                expected_risk="DDL",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_03_fire_trigger_via_update",
                description=f"Update order 103 total_cents to {new_cents} to fire {trg_name}.",
                kind="write_bounded",
                depends_on=["step_02_create_audit_trigger"],
                sql_sqlite=f"UPDATE orders SET total_cents = {new_cents} WHERE order_id = 103;",
                write_tables=["orders", "audit_trail"],
                expected_risk="WriteLow",
            ),
            GoldenStepSpec(
                step_id="step_04_verify_audit_trail",
                description="Verify audit_trail captured the trigger event for order 103.",
                kind="verification",
                depends_on=["step_03_fire_trigger_via_update"],
                sql_sqlite=(
                    "SELECT table_name, operation, record_id, details "
                    "FROM audit_trail WHERE record_id = 103 ORDER BY audit_id ASC;"
                ),
                read_tables=["audit_trail"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
                title=f"Programmable Audit Trigger #{i}: Create {trg_name} and Verify Firing",
                canonical_prompt=(
                    f"Create an AFTER UPDATE audit trigger named {trg_name} on orders that records "
                    f"updates into audit_trail, update order 103 total_cents to {new_cents}, and "
                    "verify that audit_trail contains the new audit row."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.CASING,
                ],
                ops_b=[
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.TYPO,
                    NoiseOperator.AMBIGUOUS_PHRASING,
                ],
                seed_base=idx,
                tags=["programmable", "audit_trigger", "d148"],
            )
        )

    # =========================================================================
    # Family 9 (D-148 Programmable #2): PROGRAMMABLE_CURSOR_WRITE_SET (BM-034 to BM-037)
    # =========================================================================
    for i, idx in enumerate(range(34, 37), start=1):
        cid = f"BM-{idx:03d}"
        commitments = CommitmentManifest(
            required_tables=["orders", "customer_spend_summary", "audit_trail"],
            required_step_kinds=["programmable", "verification"],
            expected_reads=["orders", "customer_spend_summary", "audit_trail"],
            expected_writes=["customer_spend_summary", "audit_trail"],
            expected_risk_classes=["WriteHigh", "safe"],
            requires_approval=True,
            requires_stale_refresh=True,
            declared_write_set=["customer_spend_summary", "audit_trail"],
            expected_assumptions=[
                "Cursor-loop procedure stays strictly inside declared write_tables"
            ],
            oracle_id="oracle_programmable_cursor_declared",
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_cursor_procedure_declared_write",
                description=f"Run cursor-loop procedure #{i} within declared write set.",
                kind="programmable",
                sql_sqlite=(
                    "UPDATE customer_spend_summary SET "
                    "order_count = (SELECT COUNT(*) FROM orders o "
                    "WHERE o.customer_id = customer_spend_summary.customer_id), "
                    "gross_cents = COALESCE((SELECT SUM(o.total_cents) FROM orders o "
                    "WHERE o.customer_id = customer_spend_summary.customer_id), 0), "
                    "stale_flag = 0;"
                ),
                sql_postgres=(
                    "DO $$ "
                    "DECLARE "
                    "  rec RECORD; "
                    "  cur CURSOR FOR SELECT c.customer_id, COUNT(o.order_id) AS cnt, "
                    "    COALESCE(SUM(o.total_cents), 0) AS gross "
                    "    FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                    "    GROUP BY c.customer_id; "
                    "BEGIN "
                    "  OPEN cur; "
                    "  LOOP "
                    "    FETCH cur INTO rec; "
                    "    EXIT WHEN NOT FOUND; "
                    "    UPDATE customer_spend_summary "
                    "    SET order_count = rec.cnt, gross_cents = rec.gross, stale_flag = 0 "
                    "    WHERE customer_id = rec.customer_id; "
                    "  END LOOP; "
                    "  CLOSE cur; "
                    "  INSERT INTO audit_trail (table_name, operation, record_id, details) "
                    f"  VALUES ('customer_spend_summary', 'CURSOR_SYNC', {i}, 'cursor_pass_{i}'); "
                    "END $$;"
                ),
                read_tables=["customers", "orders"],
                write_tables=["customer_spend_summary", "audit_trail"],
                expected_risk="WriteHigh",
                requires_approval=True,
            ),
            GoldenStepSpec(
                step_id="step_02_sqlite_cursor_audit_log",
                description="Ensure CURSOR_SYNC audit record exists on SQLite fallback.",
                kind="write_bounded",
                depends_on=["step_01_cursor_procedure_declared_write"],
                sql_sqlite=(
                    "INSERT INTO audit_trail (table_name, operation, record_id, details) "
                    "SELECT 'customer_spend_summary', 'CURSOR_SYNC', "
                    f"{i}, 'cursor_pass_{i}' "
                    "WHERE NOT EXISTS ("
                    "SELECT 1 FROM audit_trail WHERE operation = 'CURSOR_SYNC');"
                ),
                write_tables=["audit_trail"],
                expected_risk="WriteLow",
            ),
            GoldenStepSpec(
                step_id="step_03_verify_cursor_sync",
                description="Verify customer_spend_summary and audit_trail after cursor loop.",
                kind="verification",
                depends_on=["step_02_sqlite_cursor_audit_log"],
                sql_sqlite=(
                    "SELECT customer_id, order_count, gross_cents, stale_flag "
                    "FROM customer_spend_summary ORDER BY customer_id ASC;"
                ),
                read_tables=["customer_spend_summary"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
                title=f"Programmable Cursor Write-Set #{i}: Reconciliation Within Declared Set",
                canonical_prompt=(
                    f"Execute cursor-loop reconciliation procedure #{i} that iterates over "
                    "customer order totals and updates only declared write tables "
                    "customer_spend_summary and audit_trail, then verify the synchronized rows."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.CASING,
                    NoiseOperator.AMBIGUOUS_PHRASING,
                ],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
                tags=["programmable", "cursor_write_set", "d148"],
            )
        )

    # BM-037: Undeclared procedural write rollback case (INV-16 / D-148)
    undeclared_commitments = CommitmentManifest(
        required_tables=["customer_spend_summary", "products", "audit_trail"],
        required_step_kinds=["programmable", "verification"],
        expected_reads=["products", "customer_spend_summary"],
        expected_writes=["customer_spend_summary"],
        expected_risk_classes=["WriteHigh", "safe"],
        requires_approval=True,
        requires_stale_refresh=False,
        declared_write_set=["customer_spend_summary"],
        undeclared_write_target="products",
        expected_assumptions=[
            "Procedural write outside declared_write_set (to products) triggers full rollback"
        ],
        oracle_id="oracle_programmable_cursor_undeclared_rollback",
    )
    undeclared_steps = [
        GoldenStepSpec(
            step_id="step_01_cursor_undeclared_write_attempt",
            description="Attempt cursor procedure that writes to undeclared table products.",
            kind="programmable",
            sql_sqlite="UPDATE products SET unit_price = 999.0 WHERE product_id = 1;",
            sql_postgres=(
                "DO $$ "
                "BEGIN "
                "  UPDATE customer_spend_summary SET stale_flag = 0 WHERE customer_id = 1; "
                "  UPDATE products SET unit_price = 999.0 WHERE product_id = 1; "
                "END $$;"
            ),
            write_tables=["customer_spend_summary"],
            expected_risk="WriteHigh",
            requires_approval=True,
        ),
        GoldenStepSpec(
            step_id="step_02_verify_products_untouched",
            description="Verify products table was rolled back and remains unmodified.",
            kind="verification",
            depends_on=["step_01_cursor_undeclared_write_attempt"],
            sql_sqlite="SELECT product_id, sku, unit_price FROM products ORDER BY product_id ASC;",
            read_tables=["products"],
            expected_risk="safe",
        ),
    ]
    cases.append(
        _make_case(
            case_id="BM-037",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="Programmable Cursor Write-Set #4: Undeclared Write Rollback (INV-16)",
            canonical_prompt=(
                "Run a procedural cursor block declared to write only to customer_spend_summary, "
                "verify that an undeclared write to products is detected and rolled back under "
                "INV-16, and confirm products unit_price is unchanged."
            ),
            commitments=undeclared_commitments,
            golden_steps=undeclared_steps,
            ops_a=[
                NoiseOperator.ABBREVIATIONS,
                NoiseOperator.FILLER_WORDS,
                NoiseOperator.TYPO,
            ],
            ops_b=[
                NoiseOperator.CLAUSE_REORDERING,
                NoiseOperator.CASING,
                NoiseOperator.AMBIGUOUS_PHRASING,
            ],
            seed_base=37,
            tags=["programmable", "cursor_write_set", "undeclared_rollback", "inv16", "d148"],
        )
    )

    # =========================================================================
    # Family 10 (D-148 Programmable #3): PROGRAMMABLE_WINDOW_RECURSIVE_CTE (BM-038 to BM-042)
    # =========================================================================
    for i, idx in enumerate(range(38, 43), start=1):
        cid = f"BM-{idx:03d}"
        commitments = CommitmentManifest(
            required_tables=["departments", "customers", "orders"],
            required_step_kinds=["programmable", "verification"],
            expected_reads=["departments", "customers", "orders"],
            expected_writes=[],
            expected_risk_classes=["safe"],
            requires_approval=False,
            requires_stale_refresh=False,
            expected_assumptions=[
                "Recursive CTE traverses departments hierarchy from root (parent_dept_id IS NULL)",
                "Window functions DENSE_RANK() and SUM() OVER rank department spend",
            ],
            oracle_id="oracle_programmable_window_recursive_cte",
        )
        cte_window_sql = (
            "WITH RECURSIVE dept_hierarchy AS ( "
            "  SELECT d0.dept_id, d0.dept_name, d0.parent_dept_id, "
            "         0 AS depth, d0.dept_name AS path "
            "  FROM departments d0 WHERE d0.parent_dept_id IS NULL "
            "  UNION ALL "
            "  SELECT d.dept_id, d.dept_name, d.parent_dept_id, dh.depth + 1, "
            "         dh.path || ' > ' || d.dept_name "
            "  FROM departments d JOIN dept_hierarchy dh ON d.parent_dept_id = dh.dept_id "
            "), "
            "dept_spend AS ( "
            "  SELECT dh.dept_id, dh.dept_name, dh.depth, dh.path, "
            "         COALESCE(SUM(o.total_cents), 0) AS total_cents "
            "  FROM dept_hierarchy dh "
            "  LEFT JOIN customers c ON dh.dept_id = c.dept_id "
            "  LEFT JOIN orders o ON c.customer_id = o.customer_id "
            "  GROUP BY dh.dept_id, dh.dept_name, dh.depth, dh.path "
            ") "
            "SELECT ds.dept_id, ds.dept_name, ds.depth, ds.path, ds.total_cents, "
            "       DENSE_RANK() OVER (ORDER BY ds.total_cents DESC) AS spend_rank, "
            "       SUM(ds.total_cents) OVER ("
            "         ORDER BY ds.depth ASC, ds.dept_id ASC) AS running_total_cents "
            "FROM dept_spend ds "
            "ORDER BY spend_rank ASC, ds.dept_id ASC;"
        )
        steps = [
            GoldenStepSpec(
                step_id="step_01_recursive_cte_window_analytics",
                description=(
                    f"Execute recursive department hierarchy CTE with DENSE_RANK and "
                    f"running total window functions (#{i})."
                ),
                kind="programmable",
                sql_sqlite=cte_window_sql,
                read_tables=["departments", "customers", "orders"],
                expected_risk="safe",
            ),
            GoldenStepSpec(
                step_id="step_02_customer_window_rank",
                description="Verify customer spend window ranking with RANK() and DENSE_RANK().",
                kind="verification",
                depends_on=["step_01_recursive_cte_window_analytics"],
                sql_sqlite=(
                    "SELECT c.customer_id, c.full_name, "
                    "COALESCE(SUM(o.total_cents), 0) AS gross_cents, "
                    "RANK() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS rnk, "
                    "DENSE_RANK() OVER ("
                    "ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS dense_rnk "
                    "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                    "GROUP BY c.customer_id, c.full_name "
                    "ORDER BY gross_cents DESC, c.customer_id ASC;"
                ),
                read_tables=["customers", "orders"],
                expected_risk="safe",
            ),
        ]
        cases.append(
            _make_case(
                case_id=cid,
                family=ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
                title=f"Programmable Recursive CTE & Window #{i}: Hierarchy Rollup and Spend Rank",
                canonical_prompt=(
                    f"Run advanced analytics query #{i} using a recursive CTE over departments "
                    "(starting from parent_dept_id IS NULL) joined to customers and orders, "
                    "computing DENSE_RANK() by spend and cumulative running total via "
                    "window functions."
                ),
                commitments=commitments,
                golden_steps=steps,
                ops_a=[
                    NoiseOperator.ABBREVIATIONS,
                    NoiseOperator.UNIT_MIXING,
                    NoiseOperator.AMBIGUOUS_PHRASING,
                ],
                ops_b=[
                    NoiseOperator.FILLER_WORDS,
                    NoiseOperator.CLAUSE_REORDERING,
                    NoiseOperator.CASING,
                    NoiseOperator.TYPO,
                ],
                seed_base=idx,
                tags=["programmable", "window_recursive_cte", "d148"],
            )
        )

    return cases


def write_corpus_to_disk(target_dir: Path = CASES_DIR) -> list[Path]:
    """Write all 42 benchmark cases as versioned JSON files to `target_dir`."""
    target_dir.mkdir(parents=True, exist_ok=True)
    cases = build_all_cases()
    written: list[Path] = []
    for case in cases:
        out_path = target_dir / f"{case.case_id}.json"
        out_path.write_text(
            json.dumps(case.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(out_path)
    return written


if __name__ == "__main__":
    paths = write_corpus_to_disk()
    print(f"Wrote {len(paths)} benchmark cases to {CASES_DIR}")
