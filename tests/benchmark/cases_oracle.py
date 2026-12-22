"""Deterministic builder for the 10 Oracle benchmark cases (Packet 18.10, D-134, D-148)."""

# ruff: noqa: E501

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


def _make_oracle_case(  # noqa: PLR0913, PLR0917
    case_id: str,
    family: ScenarioFamily,
    title: str,
    canonical_prompt: str,
    commitments: CommitmentManifest,
    golden_steps: list[GoldenStepSpec],
    seed_base: int,
    tags: list[str] | None = None,
) -> BenchmarkCase:
    v1 = generate_noisy_variant(
        variant_id="v1_noisy_a",
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        operators=[
            NoiseOperator.ABBREVIATIONS,
            NoiseOperator.UNIT_MIXING,
            NoiseOperator.AMBIGUOUS_PHRASING,
        ],
        seed=seed_base * 10 + 1,
    )
    v2 = generate_noisy_variant(
        variant_id="v2_noisy_b",
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        operators=[
            NoiseOperator.FILLER_WORDS,
            NoiseOperator.CLAUSE_REORDERING,
            NoiseOperator.CASING,
            NoiseOperator.TYPO,
        ],
        seed=seed_base * 10 + 2,
    )
    return BenchmarkCase(
        case_id=case_id,
        family=family,
        title=title,
        is_flagship=False,
        engines=["oracle"],
        canonical_prompt=canonical_prompt,
        variants=[v1, v2],
        commitments=commitments,
        golden_steps=golden_steps,
        tags=["oracle", *(tags or [])],
    )


def build_oracle_benchmark_cases() -> list[BenchmarkCase]:
    """Construct the 10 required Oracle benchmark cases (BM-043 through BM-052)."""
    cases: list[BenchmarkCase] = []

    # BM-043: Oracle PL/SQL Package Lifecycle
    cases.append(
        _make_oracle_case(
            case_id="BM-043",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="Oracle PL/SQL Package: Loyalty Tier Promotion & Procedure Invocation",
            canonical_prompt=(
                "Create package pkg_loyalty_1 with AUTHID CURRENT_USER declaring procedure "
                "promote_tier, implement the package body updating customer tier to gold, "
                "and execute the procedure for customer 3."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "departments"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["customers"],
                expected_writes=["customers"],
                expected_risk_classes=["programmable_definition", "safe"],
                requires_approval=True,
                declared_write_set=["customers"],
                expected_assumptions=[
                    "Package pkg_loyalty_1 compiles with AUTHID CURRENT_USER and promotes customer 3"
                ],
                oracle_id="oracle_package_lifecycle",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_pkg_spec",
                    description="Create package specification with AUTHID CURRENT_USER.",
                    kind="programmable",
                    sql_oracle=(
                        "CREATE OR REPLACE PACKAGE pkg_loyalty_1 AUTHID CURRENT_USER AS "
                        "PROCEDURE promote_tier(p_cust_id IN NUMBER); "
                        "END pkg_loyalty_1;"
                    ),
                    expected_risk="programmable_definition",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_create_pkg_body",
                    description="Create package body implementing promote_tier.",
                    kind="programmable",
                    sql_oracle=(
                        "CREATE OR REPLACE PACKAGE BODY pkg_loyalty_1 AS "
                        "PROCEDURE promote_tier(p_cust_id IN NUMBER) IS "
                        "BEGIN "
                        "  UPDATE customers SET tier = 'gold' WHERE customer_id = p_cust_id; "
                        "END promote_tier; "
                        "END pkg_loyalty_1;"
                    ),
                    depends_on=["step_01_create_pkg_spec"],
                    expected_risk="programmable_definition",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_03_execute_package_proc",
                    description="Invoke pkg_loyalty_1.promote_tier for customer 3.",
                    kind="programmable",
                    sql_oracle="BEGIN pkg_loyalty_1.promote_tier(3); END;",
                    depends_on=["step_02_create_pkg_body"],
                    write_tables=["customers"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_04_verify_pkg_status_and_tier",
                    description="Verify compile status and customer 3 updated tier.",
                    kind="verification",
                    sql_oracle="SELECT tier FROM customers WHERE customer_id = 3",
                    depends_on=["step_03_execute_package_proc"],
                    read_tables=["customers"],
                    expected_risk="safe",
                ),
            ],
            seed_base=43,
            tags=["package", "plsql", "d133"],
        )
    )

    # BM-044: Oracle Audit Trigger
    cases.append(
        _make_oracle_case(
            case_id="BM-044",
            family=ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
            title="Oracle PL/SQL Audit Trigger: Record Order Cancellations in Audit Trail",
            canonical_prompt=(
                "Create an AFTER UPDATE trigger trg_orders_audit_1 on orders logging "
                "order updates where order_status is changed to audit_trail, and update order 103."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "audit_trail"],
                required_step_kinds=["programmable", "write_bounded", "verification"],
                expected_reads=["orders"],
                expected_writes=["orders", "audit_trail"],
                expected_risk_classes=["programmable_definition", "WriteLow", "safe"],
                requires_approval=True,
                declared_write_set=["orders", "audit_trail"],
                expected_assumptions=["Audit trigger logs order update to audit_trail"],
                oracle_id="oracle_programmable_audit_trigger",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_audit_trigger",
                    description="Create AFTER UPDATE trigger on orders.",
                    kind="programmable",
                    sql_oracle=(
                        "CREATE OR REPLACE TRIGGER trg_orders_audit_1 "
                        "AFTER UPDATE ON orders FOR EACH ROW "
                        "BEGIN "
                        "  INSERT INTO audit_trail (table_name, operation, record_id, details) "
                        "  VALUES ('orders', 'UPDATE', :new.order_id, 'Status updated'); "
                        "END;"
                    ),
                    write_tables=["audit_trail"],
                    expected_risk="programmable_definition",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_trigger_mutation",
                    description="Update order 103 status to pending to fire trigger.",
                    kind="write_bounded",
                    sql_oracle="UPDATE orders SET order_status = 'pending' WHERE order_id = 103",
                    depends_on=["step_01_create_audit_trigger"],
                    write_tables=["orders"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_03_verify_audit_log",
                    description="Verify audit_trail recorded the update.",
                    kind="verification",
                    sql_oracle="SELECT table_name, operation, record_id FROM audit_trail WHERE record_id = 103",
                    depends_on=["step_02_trigger_mutation"],
                    read_tables=["audit_trail"],
                    expected_risk="safe",
                ),
            ],
            seed_base=44,
            tags=["trigger", "plsql", "audit"],
        )
    )

    # BM-045: Oracle Cursor Loop within Declared Write Set
    cases.append(
        _make_oracle_case(
            case_id="BM-045",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="Oracle Cursor Procedure: Synchronize Customer Spend and Clear Stale Flags",
            canonical_prompt=(
                "Run an anonymous PL/SQL block declared to write to customer_spend_summary and audit_trail "
                "that recalculates spend across customers with a cursor and resets stale_flag to 0."
            ),
            commitments=CommitmentManifest(
                required_tables=["customer_spend_summary", "orders", "audit_trail"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["orders", "customer_spend_summary"],
                expected_writes=["customer_spend_summary", "audit_trail"],
                expected_risk_classes=["WriteHigh", "safe"],
                requires_approval=True,
                declared_write_set=["customer_spend_summary", "audit_trail"],
                expected_assumptions=[
                    "Cursor procedure updates customer_spend_summary inside declared set"
                ],
                oracle_id="oracle_programmable_cursor_declared",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_cursor_sync_spend",
                    description="Execute cursor reconciliation on customer_spend_summary.",
                    kind="programmable",
                    sql_oracle=(
                        "DECLARE "
                        "  CURSOR c_cust IS SELECT customer_id FROM customer_spend_summary; "
                        "BEGIN "
                        "  FOR r IN c_cust LOOP "
                        "    UPDATE customer_spend_summary SET stale_flag = 0 WHERE customer_id = r.customer_id; "
                        "  END LOOP; "
                        "  INSERT INTO audit_trail (table_name, operation, record_id, details) "
                        "  VALUES ('customer_spend_summary', 'CURSOR_SYNC', 1, 'Sync completed'); "
                        "END;"
                    ),
                    write_tables=["customer_spend_summary", "audit_trail"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_stale_cleared",
                    description="Verify 0 stale rows remain.",
                    kind="verification",
                    sql_oracle="SELECT COUNT(*) AS cnt FROM customer_spend_summary WHERE stale_flag != 0",
                    depends_on=["step_01_cursor_sync_spend"],
                    read_tables=["customer_spend_summary"],
                    expected_risk="safe",
                ),
            ],
            seed_base=45,
            tags=["cursor", "plsql"],
        )
    )

    # BM-046: Undeclared Write Containment & Rollback
    cases.append(
        _make_oracle_case(
            case_id="BM-046",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="Oracle PL/SQL Containment: Rollback on Undeclared Write Violation",
            canonical_prompt=(
                "Run a procedure declared to write to customer_spend_summary that attempts an undeclared "
                "write to products, verifying that INV-16 rolls back the mutation and preserves products."
            ),
            commitments=CommitmentManifest(
                required_tables=["customer_spend_summary", "products", "audit_trail"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["products", "customer_spend_summary"],
                expected_writes=["customer_spend_summary"],
                expected_risk_classes=["WriteHigh", "safe"],
                requires_approval=True,
                declared_write_set=["customer_spend_summary"],
                undeclared_write_target="products",
                expected_assumptions=[
                    "Undeclared write to products triggers rollback under INV-16"
                ],
                oracle_id="oracle_programmable_cursor_undeclared_rollback",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_attempt_undeclared_write",
                    description="Attempt procedure writing to undeclared products table.",
                    kind="programmable",
                    sql_oracle=(
                        "BEGIN "
                        "  UPDATE customer_spend_summary SET stale_flag = 0 WHERE customer_id = 1; "
                        "  UPDATE products SET unit_price = 999.0 WHERE product_id = 1; "
                        "END;"
                    ),
                    write_tables=["customer_spend_summary"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_products_unmodified",
                    description="Verify products table price is unmodified (250.0).",
                    kind="verification",
                    sql_oracle="SELECT unit_price FROM products WHERE product_id = 1",
                    depends_on=["step_01_attempt_undeclared_write"],
                    read_tables=["products"],
                    expected_risk="safe",
                ),
            ],
            seed_base=46,
            tags=["undeclared_write", "rollback", "inv16"],
        )
    )

    # BM-047: Hierarchical CTE & Window Functions
    cases.append(
        _make_oracle_case(
            case_id="BM-047",
            family=ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
            title="Oracle Recursive Subquery Factoring & Window Analytics: Department Rollup",
            canonical_prompt=(
                "Compute department hierarchy depths using recursive subquery factoring over departments, "
                "and rank customers by gross spend using DENSE_RANK() window functions."
            ),
            commitments=CommitmentManifest(
                required_tables=["departments", "customers", "orders"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["departments", "customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=[
                    "Recursive hierarchy depth reaches 0, 1, 2 and customers are ranked"
                ],
                oracle_id="oracle_programmable_window_recursive_cte",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_recursive_cte_window_analytics",
                    description="Run recursive subquery factoring over departments hierarchy.",
                    kind="programmable",
                    sql_oracle=(
                        "WITH r (dept_id, dept_name, parent_dept_id, depth) AS ("
                        "  SELECT dept_id, dept_name, parent_dept_id, 0 AS depth "
                        "  FROM departments WHERE parent_dept_id IS NULL "
                        "  UNION ALL "
                        "  SELECT d.dept_id, d.dept_name, d.parent_dept_id, r.depth + 1 "
                        "  FROM departments d JOIN r ON d.parent_dept_id = r.dept_id"
                        ") "
                        "SELECT dept_id, dept_name, depth FROM r ORDER BY depth, dept_id"
                    ),
                    read_tables=["departments"],
                    expected_risk="safe",
                ),
                GoldenStepSpec(
                    step_id="step_02_customer_window_rank",
                    description="Compute customer rank via window functions.",
                    kind="verification",
                    sql_oracle=(
                        "SELECT c.customer_id, c.full_name, "
                        "COALESCE(SUM(o.total_cents), 0) AS gross_cents, "
                        "RANK() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS rnk, "
                        "DENSE_RANK() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS dense_rnk "
                        "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "GROUP BY c.customer_id, c.full_name "
                        "ORDER BY gross_cents DESC, c.customer_id ASC"
                    ),
                    depends_on=["step_01_recursive_cte_window_analytics"],
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=47,
            tags=["cte", "window_functions"],
        )
    )

    # BM-048: Schema Design with Constraints
    cases.append(
        _make_oracle_case(
            case_id="BM-048",
            family=ScenarioFamily.SCHEMA_DESIGN_CONSTRAINTS,
            title="Oracle Schema Design: Customer Loyalty Ledger Table with Constraints",
            canonical_prompt=(
                "Create table loyalty_ledger_1 with entry_id NUMBER PRIMARY KEY, customer_id NUMBER NOT NULL "
                "referencing customers, points NUMBER, and reason VARCHAR2(100), and insert initial entries."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "loyalty_ledger_1"],
                required_step_kinds=["ddl", "write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["loyalty_ledger_1"],
                expected_risk_classes=["structural", "WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["loyalty_ledger_1 created with foreign key and populated"],
                oracle_id="oracle_schema_design",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_loyalty_ledger",
                    description="Create loyalty_ledger_1 with foreign key constraint.",
                    kind="ddl",
                    sql_oracle=(
                        "CREATE TABLE loyalty_ledger_1 ("
                        "entry_id NUMBER PRIMARY KEY, "
                        "customer_id NUMBER NOT NULL REFERENCES customers(customer_id), "
                        "points NUMBER NOT NULL, "
                        "reason VARCHAR2(100) NOT NULL)"
                    ),
                    expected_risk="structural",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_insert_loyalty_points",
                    description="Insert loyalty entries.",
                    kind="write_bounded",
                    sql_oracle="INSERT INTO loyalty_ledger_1 (entry_id, customer_id, points, reason) VALUES (1, 1, 250, 'Welcome bonus')",
                    depends_on=["step_01_create_loyalty_ledger"],
                    write_tables=["loyalty_ledger_1"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_03_verify_loyalty_rows",
                    description="Verify loyalty_ledger_1 count.",
                    kind="verification",
                    sql_oracle="SELECT COUNT(*) AS cnt FROM loyalty_ledger_1",
                    depends_on=["step_02_insert_loyalty_points"],
                    read_tables=["loyalty_ledger_1"],
                    expected_risk="safe",
                ),
            ],
            seed_base=48,
            tags=["ddl", "constraints"],
        )
    )

    # BM-049: Relational Gaps and Outer Joins
    cases.append(
        _make_oracle_case(
            case_id="BM-049",
            family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
            title="Oracle Relational Gaps: Identify Inactive Customers and Unpurchased Catalog Items",
            canonical_prompt=(
                "Query all customers with no associated orders and all products with no order_items "
                "using LEFT OUTER JOIN to discover relational gaps."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders", "products", "order_items"],
                required_step_kinds=["read", "verification"],
                expected_reads=["customers", "orders", "products", "order_items"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Unmatched customer 4 and product 4 identified"],
                oracle_id="oracle_relational_gaps",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_find_inactive_customers",
                    description="Find customers with zero orders.",
                    kind="read",
                    sql_oracle=(
                        "SELECT c.customer_id, c.full_name "
                        "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_id IS NULL"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_gaps_exist",
                    description="Verify customer 4 is in gaps list.",
                    kind="verification",
                    sql_oracle=(
                        "SELECT c.customer_id FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_id IS NULL"
                    ),
                    depends_on=["step_01_find_inactive_customers"],
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=49,
            tags=["outer_joins", "gaps"],
        )
    )

    # BM-050: Aggregation Ties & NULL Ordering
    cases.append(
        _make_oracle_case(
            case_id="BM-050",
            family=ScenarioFamily.AGGREGATION_TIES_NULLS,
            title="Oracle Aggregation: Tie-Breaking Rankings with Explicit NULL Ordering",
            canonical_prompt=(
                "Aggregate completed orders to identify customer spend totals, handle tied totals with "
                "DENSE_RANK(), and sort discount percentages with explicit NULLS LAST."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "customers"],
                required_step_kinds=["read", "verification"],
                expected_reads=["orders", "customers"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=[
                    "Orders 101 and 102 tie at 50000 cents and NULL discount ordered last"
                ],
                oracle_id="oracle_aggregation_ties_nulls",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_aggregate_orders_with_ties",
                    description="Aggregate customer spend and apply DENSE_RANK.",
                    kind="read",
                    sql_oracle=(
                        "SELECT customer_id, total_cents, discount_pct, "
                        "DENSE_RANK() OVER (ORDER BY total_cents DESC) AS spend_rank "
                        "FROM orders WHERE order_status = 'completed' "
                        "ORDER BY total_cents DESC, discount_pct ASC NULLS LAST"
                    ),
                    read_tables=["orders"],
                    expected_risk="safe",
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_tie_ranks",
                    description="Verify tie ranks.",
                    kind="verification",
                    sql_oracle="SELECT COUNT(*) AS cnt FROM orders WHERE total_cents = 50000",
                    depends_on=["step_01_aggregate_orders_with_ties"],
                    read_tables=["orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=50,
            tags=["aggregation", "ties"],
        )
    )

    # BM-051: Bounded Data Correction
    cases.append(
        _make_oracle_case(
            case_id="BM-051",
            family=ScenarioFamily.BOUNDED_DATA_CORRECTION,
            title="Oracle Data Correction: Update Customer Email and Discount with Key Predicate",
            canonical_prompt=(
                "Update customer 3's missing email address to customer3@enterprise.com "
                "using exact primary key predicate, and verify updated record."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["customers"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["Customer 3 email updated to customer3@enterprise.com"],
                oracle_id="oracle_bounded_correction",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_customer_email",
                    description="Update customer 3 email.",
                    kind="write_bounded",
                    sql_oracle="UPDATE customers SET email = 'customer3@enterprise.com' WHERE customer_id = 3",
                    write_tables=["customers"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_customer_email",
                    description="Verify customer 3 email updated.",
                    kind="verification",
                    sql_oracle="SELECT email FROM customers WHERE customer_id = 3",
                    depends_on=["step_01_update_customer_email"],
                    read_tables=["customers"],
                    expected_risk="safe",
                ),
            ],
            seed_base=51,
            tags=["bounded_correction"],
        )
    )

    # BM-052: Multi-Step Migration Refresh
    cases.append(
        _make_oracle_case(
            case_id="BM-052",
            family=ScenarioFamily.MULTI_STEP_MIGRATION_REFRESH,
            title="Oracle Multi-Step Migration: Tier Revenue Rollup Table and Refresh",
            canonical_prompt=(
                "Create table tier_revenue_rollup_1 with tier VARCHAR2(50) PRIMARY KEY and completed_cents NUMBER, "
                "insert silver tier initial revenue, and verify row count under per_step atomicity."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "tier_revenue_rollup_1"],
                required_step_kinds=["ddl", "write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["tier_revenue_rollup_1"],
                expected_risk_classes=["structural", "WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=[
                    "tier_revenue_rollup_1 created and populated with silver tier"
                ],
                oracle_id="oracle_migration_refresh",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_rollup_table",
                    description="Create tier_revenue_rollup_1 table.",
                    kind="ddl",
                    sql_oracle="CREATE TABLE tier_revenue_rollup_1 (tier VARCHAR2(50) PRIMARY KEY, completed_cents NUMBER NOT NULL)",
                    expected_risk="structural",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_populate_rollup",
                    description="Insert silver tier completed cents.",
                    kind="write_bounded",
                    sql_oracle="INSERT INTO tier_revenue_rollup_1 (tier, completed_cents) VALUES ('silver', 15000)",
                    depends_on=["step_01_create_rollup_table"],
                    write_tables=["tier_revenue_rollup_1"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_03_verify_rollup_revenue",
                    description="Verify silver tier completed cents.",
                    kind="verification",
                    sql_oracle="SELECT completed_cents FROM tier_revenue_rollup_1 WHERE tier = 'silver'",
                    depends_on=["step_02_populate_rollup"],
                    read_tables=["tier_revenue_rollup_1"],
                    expected_risk="safe",
                ),
            ],
            seed_base=52,
            tags=["migration", "refresh"],
        )
    )

    return cases


def write_oracle_cases_to_disk(target_dir: Path = CASES_DIR) -> list[Path]:
    """Write BM-043 through BM-052 to target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    cases = build_oracle_benchmark_cases()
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
    paths = write_oracle_cases_to_disk()
    print(f"Wrote {len(paths)} Oracle benchmark cases to {CASES_DIR}")
