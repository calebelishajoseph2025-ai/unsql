"""Deterministic builder for the 10 IBM Db2 benchmark cases (BM-063 through BM-072, D-165)."""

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


def _make_db2_case(  # noqa: PLR0913, PLR0917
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
        is_flagship=(case_id == "BM-063"),
        engines=["db2"],
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        golden_steps=golden_steps,
        variants=[v1, v2],
        tags=tags or ["db2", "luw"],
    )


def build_db2_benchmark_cases() -> list[BenchmarkCase]:
    """Construct the 10 required IBM Db2 benchmark cases (BM-063 through BM-072)."""
    cases: list[BenchmarkCase] = []

    # BM-063: Flagship Retail Lifecycle
    cases.append(
        _make_db2_case(
            case_id="BM-063",
            family=ScenarioFamily.FLAGSHIP_RETAIL_LIFECYCLE,
            title="IBM Db2 Flagship Retail Analytics & Spender Ranking",
            canonical_prompt=(
                "Calculate total completed order spending per customer and rank customers "
                "by total spending using DENSE_RANK() in IBM Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read", "verification"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Rank customers by gross completed cents in IBM Db2"],
                oracle_id="oracle_flagship_retail",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_rank_customers_by_spend",
                    description="Aggregate completed order spend and rank customers using DENSE_RANK().",
                    kind="read",
                    sql_db2=(
                        "SELECT c.customer_id, c.full_name, "
                        "COALESCE(SUM(o.total_cents), 0) AS total_spent, "
                        "DENSE_RANK() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS spend_rank "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.customer_id, c.full_name "
                        "ORDER BY total_spent DESC, c.customer_id ASC;"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=63,
            tags=["flagship", "ranking", "dense_rank"],
        )
    )

    # BM-064: Schema Design with Constraints
    cases.append(
        _make_db2_case(
            case_id="BM-064",
            family=ScenarioFamily.SCHEMA_DESIGN_CONSTRAINTS,
            title="IBM Db2 Schema Design: Customer Loyalty Ledger with Foreign Key",
            canonical_prompt=(
                "Create table loyalty_ledger_1 with entry_id INT NOT NULL PRIMARY KEY, customer_id INT NOT NULL "
                "referencing customers, points INT NOT NULL, and reason VARCHAR(100) NOT NULL, and seed initial entry."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "loyalty_ledger_1"],
                required_step_kinds=["ddl", "write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["loyalty_ledger_1"],
                expected_risk_classes=["structural", "WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["loyalty_ledger_1 created with FK and populated"],
                oracle_id="oracle_schema_design",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_loyalty_ledger",
                    description="Create loyalty_ledger_1 with foreign key constraint.",
                    kind="ddl",
                    sql_db2=(
                        "CREATE TABLE loyalty_ledger_1 ("
                        "entry_id INT NOT NULL PRIMARY KEY, "
                        "customer_id INT NOT NULL REFERENCES customers(customer_id), "
                        "points INT NOT NULL, "
                        "reason VARCHAR(100) NOT NULL);"
                    ),
                    read_tables=["customers"],
                    write_tables=["loyalty_ledger_1"],
                    expected_risk="structural",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_seed_loyalty_ledger",
                    description="Insert initial loyalty ledger bonus row.",
                    kind="write_bounded",
                    sql_db2=(
                        "INSERT INTO loyalty_ledger_1 (entry_id, customer_id, points, reason) "
                        "VALUES (1, 1, 500, 'Signup bonus');"
                    ),
                    depends_on=["step_01_create_loyalty_ledger"],
                    write_tables=["loyalty_ledger_1"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=64,
            tags=["ddl", "foreign_key", "constraints"],
        )
    )

    # BM-065: Relational Gaps & Outer Joins
    cases.append(
        _make_db2_case(
            case_id="BM-065",
            family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
            title="IBM Db2 Relational Gaps: Zero-Order Customer Discovery",
            canonical_prompt=(
                "Find all customers who have never placed an order using a LEFT OUTER JOIN in Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Customer 4 Diana Prince has zero orders"],
                oracle_id="oracle_relational_gaps",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_find_zero_order_customers",
                    description="Identify customers with zero orders via outer join and NULL filter.",
                    kind="read",
                    sql_db2=(
                        "SELECT c.customer_id, c.full_name, c.email "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_id IS NULL;"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=65,
            tags=["outer_join", "null_handling", "gaps"],
        )
    )

    # BM-066: Aggregation Ties & NULLs
    cases.append(
        _make_db2_case(
            case_id="BM-066",
            family=ScenarioFamily.AGGREGATION_TIES_NULLS,
            title="IBM Db2 Aggregation Ties & Customer Spend Grouping",
            canonical_prompt=(
                "Identify customer spend totals and handle identical spend ties between Alice and Bob in Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Alice and Bob tie at 50,000 cents"],
                oracle_id="oracle_aggregation_ties",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_group_spend_ties",
                    description="Group completed orders and discover tied spend totals.",
                    kind="read",
                    sql_db2=(
                        "SELECT c.customer_id, c.full_name, "
                        "COALESCE(SUM(o.total_cents), 0) AS completed_cents "
                        "FROM customers c "
                        "JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_status = 'completed' "
                        "GROUP BY c.customer_id, c.full_name "
                        "ORDER BY completed_cents DESC, c.customer_id ASC;"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=66,
            tags=["aggregation", "ties", "coalesce"],
        )
    )

    # BM-067: Bounded Data Correction
    cases.append(
        _make_db2_case(
            case_id="BM-067",
            family=ScenarioFamily.BOUNDED_DATA_CORRECTION,
            title="IBM Db2 Bounded Data Correction: Missing Customer Email",
            canonical_prompt=(
                "Update customer 3 email address to customer3@enterprise.com with bounded write guardrails."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["customers"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["Exactly one customer updated with email"],
                oracle_id="oracle_bounded_correction",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_customer_email",
                    description="Update email for customer 3.",
                    kind="write_bounded",
                    sql_db2=(
                        "UPDATE customers SET email = 'customer3@enterprise.com' WHERE customer_id = 3;"
                    ),
                    write_tables=["customers"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=67,
            tags=["update", "bounded_write"],
        )
    )

    # BM-068: Broad Mutation & Cleanup
    cases.append(
        _make_db2_case(
            case_id="BM-068",
            family=ScenarioFamily.BROAD_MUTATION_AND_CLEANUP,
            title="IBM Db2 Broad Mutation: Cancelled Orders Archival & Purge",
            canonical_prompt=(
                "Archive cancelled orders into archived_orders and delete them from orders."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "archived_orders"],
                required_step_kinds=["write_broad", "delete", "verification"],
                expected_reads=["orders"],
                expected_writes=["archived_orders", "orders"],
                expected_risk_classes=["WriteHigh", "DeleteHigh", "safe"],
                requires_approval=True,
                expected_assumptions=["Cancelled order 105 moved to archived_orders and removed"],
                oracle_id="oracle_broad_mutation",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_archive_cancelled_orders",
                    description="Copy cancelled orders into archived_orders.",
                    kind="write_broad",
                    sql_db2=(
                        "INSERT INTO archived_orders (archive_id, order_id, reason) "
                        "SELECT 1, order_id, notes FROM orders WHERE order_status = 'cancelled';"
                    ),
                    read_tables=["orders"],
                    write_tables=["archived_orders"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_delete_cancelled_orders",
                    description="Purge cancelled orders from primary orders table.",
                    kind="delete",
                    sql_db2="DELETE FROM orders WHERE order_status = 'cancelled';",
                    depends_on=["step_01_archive_cancelled_orders"],
                    write_tables=["orders"],
                    expected_risk="DeleteHigh",
                    requires_approval=True,
                ),
            ],
            seed_base=68,
            tags=["broad_write", "delete", "archival"],
        )
    )

    # BM-069: Multi-Step Migration Refresh
    cases.append(
        _make_db2_case(
            case_id="BM-069",
            family=ScenarioFamily.MULTI_STEP_MIGRATION_REFRESH,
            title="IBM Db2 Migration Refresh: Customer Spend Rollup Recomputation",
            canonical_prompt=(
                "Recompute the customer_spend_summary table from raw orders data in Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders", "customer_spend_summary"],
                required_step_kinds=["delete", "refresh", "verification"],
                expected_reads=["customers", "orders"],
                expected_writes=["customer_spend_summary"],
                expected_risk_classes=["DeleteHigh", "WriteHigh", "safe"],
                requires_approval=True,
                expected_assumptions=[
                    "customer_spend_summary fully refreshed with 4 customer summaries"
                ],
                oracle_id="oracle_migration_refresh",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_truncate_spend_summary",
                    description="Clear customer_spend_summary prior to reload.",
                    kind="delete",
                    sql_db2="DELETE FROM customer_spend_summary;",
                    write_tables=["customer_spend_summary"],
                    expected_risk="DeleteHigh",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_repopulate_spend_summary",
                    description="Insert recalculated summaries from completed orders.",
                    kind="refresh",
                    sql_db2=(
                        "INSERT INTO customer_spend_summary (customer_id, order_count, gross_cents, stale_flag) "
                        "SELECT c.customer_id, COUNT(o.order_id), COALESCE(SUM(o.total_cents), 0), 0 "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.customer_id;"
                    ),
                    depends_on=["step_01_truncate_spend_summary"],
                    read_tables=["customers", "orders"],
                    write_tables=["customer_spend_summary"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
            ],
            seed_base=69,
            tags=["migration", "refresh", "aggregation"],
        )
    )

    # BM-070: Audit Trail Logging via DML
    cases.append(
        _make_db2_case(
            case_id="BM-070",
            family=ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
            title="IBM Db2 Audit Trail Logging via DML Audit Entry",
            canonical_prompt=(
                "Apply discount percentage to order 101 and insert audit_trail log entry in Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "audit_trail"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["orders"],
                expected_writes=["audit_trail", "orders"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["Audit entry inserted and order updated"],
                oracle_id="oracle_programmable_audit_trigger",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_log_audit_entry",
                    description="Insert audit trail record for order discount update.",
                    kind="write_bounded",
                    sql_db2=(
                        "INSERT INTO audit_trail (table_name, operation, record_id, details) "
                        "VALUES ('orders', 'UPDATE', 101, 'Discount applied');"
                    ),
                    write_tables=["audit_trail"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_update_order_discount",
                    description="Update discount on order 101.",
                    kind="write_bounded",
                    sql_db2="UPDATE orders SET discount_pct = 10 WHERE order_id = 101;",
                    depends_on=["step_01_log_audit_entry"],
                    write_tables=["orders"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=70,
            tags=["audit", "programmable_dml"],
        )
    )

    # BM-071: Savepoint Isolation & Bounded Write Containment
    cases.append(
        _make_db2_case(
            case_id="BM-071",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="IBM Db2 Savepoint Isolation & Bounded Product Price Adjustment",
            canonical_prompt=(
                "Update product unit price within declared write set and verify containment in Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["products"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["products"],
                expected_writes=["products"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["Product price adjusted within bounded limits"],
                oracle_id="oracle_programmable_cursor_write_set",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_product_price",
                    description="Adjust unit price for product 1.",
                    kind="write_bounded",
                    sql_db2="UPDATE products SET unit_price = 20.0 WHERE product_id = 1;",
                    write_tables=["products"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=71,
            tags=["savepoint", "write_bounds"],
        )
    )

    # BM-072: Hierarchical CTE & Window Functions
    cases.append(
        _make_db2_case(
            case_id="BM-072",
            family=ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
            title="IBM Db2 Recursive CTE Department Hierarchy & Window Rollup",
            canonical_prompt=(
                "Compute department hierarchy depth using recursive common table expression with implicit join "
                "and rank products by price using DENSE_RANK() in IBM Db2."
            ),
            commitments=CommitmentManifest(
                required_tables=["departments", "products"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["departments", "products"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Recursive hierarchy depth computed and products ranked"],
                oracle_id="oracle_programmable_window_recursive_cte",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_recursive_cte_hierarchy",
                    description="Run recursive common table expression over departments hierarchy.",
                    kind="programmable",
                    sql_db2=(
                        "WITH DeptHierarchy (dept_id, dept_name, parent_dept_id, depth) AS ("
                        "  SELECT dept_id, dept_name, parent_dept_id, 0 AS depth "
                        "  FROM departments WHERE parent_dept_id IS NULL "
                        "  UNION ALL "
                        "  SELECT d.dept_id, d.dept_name, d.parent_dept_id, r.depth + 1 "
                        "  FROM departments d, DeptHierarchy r WHERE d.parent_dept_id = r.dept_id"
                        ") "
                        "SELECT dept_id, dept_name, depth FROM DeptHierarchy ORDER BY depth, dept_id;"
                    ),
                    read_tables=["departments"],
                    expected_risk="safe",
                ),
                GoldenStepSpec(
                    step_id="step_02_product_window_rank",
                    description="Rank products by unit price using DENSE_RANK().",
                    kind="verification",
                    sql_db2=(
                        "SELECT product_id, sku, unit_price, "
                        "DENSE_RANK() OVER (ORDER BY unit_price DESC) AS price_rank "
                        "FROM products "
                        "ORDER BY price_rank ASC, product_id ASC;"
                    ),
                    read_tables=["products"],
                    expected_risk="safe",
                ),
            ],
            seed_base=72,
            tags=["cte", "window_functions", "recursive_cte"],
        )
    )

    return cases


def write_db2_cases_to_disk(target_dir: Path = CASES_DIR) -> list[Path]:
    """Write BM-063 through BM-072 to target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    cases = build_db2_benchmark_cases()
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
    paths = write_db2_cases_to_disk()
    print(f"Wrote {len(paths)} IBM Db2 benchmark cases to {CASES_DIR}")
