"""Deterministic builder for the 10 ClickHouse benchmark cases (BM-073 through BM-082, D-165)."""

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


def _make_clickhouse_case(  # noqa: PLR0913, PLR0917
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
        is_flagship=(case_id == "BM-073"),
        engines=["clickhouse"],
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        golden_steps=golden_steps,
        variants=[v1, v2],
        tags=tags or ["clickhouse", "olap", "columnar"],
    )


def build_clickhouse_benchmark_cases() -> list[BenchmarkCase]:
    """Construct the 10 required ClickHouse benchmark cases (BM-073 through BM-082)."""
    cases: list[BenchmarkCase] = []

    # BM-073: Flagship Retail Lifecycle
    cases.append(
        _make_clickhouse_case(
            case_id="BM-073",
            family=ScenarioFamily.FLAGSHIP_RETAIL_LIFECYCLE,
            title="ClickHouse Flagship Retail Analytics & Spender Ranking",
            canonical_prompt=(
                "Calculate total completed order spending per customer and rank customers "
                "by total spending using dense_rank() in ClickHouse."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read", "verification"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Rank customers by gross completed cents in ClickHouse"],
                oracle_id="oracle_flagship_retail",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_rank_customers_by_spend",
                    description="Aggregate completed order spend and rank customers using dense_rank().",
                    kind="read",
                    sql_clickhouse=(
                        "SELECT c.customer_id, c.full_name, "
                        "COALESCE(SUM(o.total_cents), 0) AS total_spent, "
                        "dense_rank() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS spend_rank "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.customer_id, c.full_name "
                        "ORDER BY total_spent DESC, c.customer_id ASC;"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=73,
            tags=["flagship", "ranking", "dense_rank"],
        )
    )

    # BM-074: Schema Design with Constraints
    cases.append(
        _make_clickhouse_case(
            case_id="BM-074",
            family=ScenarioFamily.SCHEMA_DESIGN_CONSTRAINTS,
            title="ClickHouse Schema Design: Customer Loyalty Ledger Table",
            canonical_prompt=(
                "Create table loyalty_ledger_ch with entry_id Int32, customer_id Int32, "
                "points Int32, and reason String using MergeTree engine, and seed initial entry."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "loyalty_ledger_ch"],
                required_step_kinds=["ddl", "write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["loyalty_ledger_ch"],
                expected_risk_classes=["structural", "WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["loyalty_ledger_ch created with MergeTree and populated"],
                oracle_id="oracle_schema_design",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_loyalty_ledger",
                    description="Create loyalty_ledger_ch with MergeTree engine.",
                    kind="ddl",
                    sql_clickhouse=(
                        "CREATE TABLE loyalty_ledger_ch ("
                        "entry_id Int32, "
                        "customer_id Int32, "
                        "points Int32, "
                        "reason String) ENGINE = MergeTree ORDER BY entry_id;"
                    ),
                    read_tables=["customers"],
                    write_tables=["loyalty_ledger_ch"],
                    expected_risk="structural",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_seed_loyalty_ledger",
                    description="Insert initial loyalty ledger bonus row.",
                    kind="write_bounded",
                    sql_clickhouse=(
                        "INSERT INTO loyalty_ledger_ch (entry_id, customer_id, points, reason) "
                        "VALUES (1, 1, 500, 'Signup bonus');"
                    ),
                    depends_on=["step_01_create_loyalty_ledger"],
                    write_tables=["loyalty_ledger_ch"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=74,
            tags=["ddl", "mergetree", "schema_design"],
        )
    )

    # BM-075: Relational Gaps & Outer Joins
    cases.append(
        _make_clickhouse_case(
            case_id="BM-075",
            family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
            title="ClickHouse Relational Gaps: Zero-Order Customer Discovery",
            canonical_prompt=(
                "Find all customers who have never placed an order using a LEFT OUTER JOIN in ClickHouse."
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
                    sql_clickhouse=(
                        "SELECT c.customer_id, c.full_name, c.email "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_id IS NULL;"
                    ),
                    read_tables=["customers", "orders"],
                    expected_risk="safe",
                ),
            ],
            seed_base=75,
            tags=["outer_join", "null_handling", "gaps"],
        )
    )

    # BM-076: Aggregation Ties & NULLs
    cases.append(
        _make_clickhouse_case(
            case_id="BM-076",
            family=ScenarioFamily.AGGREGATION_TIES_NULLS,
            title="ClickHouse Aggregation Ties & Customer Spend Grouping",
            canonical_prompt=(
                "Identify customer spend totals and handle identical spend ties between Alice and Bob in ClickHouse."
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
                    sql_clickhouse=(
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
            seed_base=76,
            tags=["aggregation", "ties", "coalesce"],
        )
    )

    # BM-077: Bounded Data Correction
    cases.append(
        _make_clickhouse_case(
            case_id="BM-077",
            family=ScenarioFamily.BOUNDED_DATA_CORRECTION,
            title="ClickHouse Bounded Data Correction: Missing Customer Email",
            canonical_prompt=(
                "Update customer 3 email address to customer3@enterprise.com with synchronous mutation in ClickHouse."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["customers"],
                expected_writes=["customers"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=[
                    "Exactly one customer updated with email via ALTER TABLE UPDATE"
                ],
                oracle_id="oracle_bounded_correction",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_customer_email",
                    description="Update email for customer 3 via synchronous mutation.",
                    kind="write_bounded",
                    sql_clickhouse=(
                        "ALTER TABLE customers UPDATE email = 'customer3@enterprise.com' WHERE customer_id = 3;"
                    ),
                    write_tables=["customers"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=77,
            tags=["mutation", "bounded_write", "alter_table_update"],
        )
    )

    # BM-078: Broad Mutation & Cleanup
    cases.append(
        _make_clickhouse_case(
            case_id="BM-078",
            family=ScenarioFamily.BROAD_MUTATION_AND_CLEANUP,
            title="ClickHouse Broad Mutation: Cancelled Orders Archival & Purge",
            canonical_prompt=(
                "Archive cancelled orders into archived_orders and delete them from orders in ClickHouse."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "archived_orders"],
                required_step_kinds=["write_broad", "delete", "verification"],
                expected_reads=["orders"],
                expected_writes=["archived_orders", "orders"],
                expected_risk_classes=["WriteHigh", "DeleteHigh", "safe"],
                requires_approval=True,
                expected_assumptions=[
                    "Cancelled order 105 moved to archived_orders and deleted via ALTER TABLE DELETE"
                ],
                oracle_id="oracle_broad_mutation",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_archive_cancelled_orders",
                    description="Copy cancelled orders into archived_orders.",
                    kind="write_broad",
                    sql_clickhouse=(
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
                    description="Purge cancelled orders from primary orders table via mutation.",
                    kind="delete",
                    sql_clickhouse="ALTER TABLE orders DELETE WHERE order_status = 'cancelled';",
                    depends_on=["step_01_archive_cancelled_orders"],
                    write_tables=["orders"],
                    expected_risk="DeleteHigh",
                    requires_approval=True,
                ),
            ],
            seed_base=78,
            tags=["broad_write", "delete", "archival", "alter_table_delete"],
        )
    )

    # BM-079: Multi-Step Migration Refresh
    cases.append(
        _make_clickhouse_case(
            case_id="BM-079",
            family=ScenarioFamily.MULTI_STEP_MIGRATION_REFRESH,
            title="ClickHouse Migration Refresh: Customer Spend Rollup Recomputation",
            canonical_prompt=(
                "Create tier_revenue_rollup_ch table and populate with revenue aggregates in ClickHouse."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders", "tier_revenue_rollup_ch"],
                required_step_kinds=["ddl", "refresh", "verification"],
                expected_reads=["customers", "orders"],
                expected_writes=["tier_revenue_rollup_ch"],
                expected_risk_classes=["structural", "WriteHigh", "safe"],
                requires_approval=True,
                expected_assumptions=[
                    "tier_revenue_rollup_ch created and populated with tier aggregates"
                ],
                oracle_id="oracle_migration_refresh",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_create_tier_rollup",
                    description="Create tier_revenue_rollup_ch table.",
                    kind="ddl",
                    sql_clickhouse=(
                        "CREATE TABLE tier_revenue_rollup_ch ("
                        "tier String, "
                        "completed_cents Int64"
                        ") ENGINE = MergeTree ORDER BY tier;"
                    ),
                    write_tables=["tier_revenue_rollup_ch"],
                    expected_risk="structural",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_repopulate_tier_rollup",
                    description="Insert recalculated summaries from completed orders.",
                    kind="refresh",
                    sql_clickhouse=(
                        "INSERT INTO tier_revenue_rollup_ch (tier, completed_cents) "
                        "SELECT c.tier, COALESCE(SUM(o.total_cents), 0) "
                        "FROM customers c "
                        "JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.tier;"
                    ),
                    depends_on=["step_01_create_tier_rollup"],
                    read_tables=["customers", "orders"],
                    write_tables=["tier_revenue_rollup_ch"],
                    expected_risk="WriteHigh",
                    requires_approval=True,
                ),
            ],
            seed_base=79,
            tags=["migration", "refresh", "aggregation"],
        )
    )

    # BM-080: Audit Trail Logging via Mutation Audit Entry
    cases.append(
        _make_clickhouse_case(
            case_id="BM-080",
            family=ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
            title="ClickHouse Analytical Audit Trail Logging via Mutation Audit Entry",
            canonical_prompt=(
                "Apply discount percentage to order 101 and insert audit_trail log entry in ClickHouse."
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
                    sql_clickhouse=(
                        "INSERT INTO audit_trail (audit_id, table_name, operation, record_id, details) "
                        "VALUES (1, 'orders', 'UPDATE', 101, 'Discount applied');"
                    ),
                    write_tables=["audit_trail"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
                GoldenStepSpec(
                    step_id="step_02_update_order_discount",
                    description="Update discount on order 101 via mutation.",
                    kind="write_bounded",
                    sql_clickhouse="ALTER TABLE orders UPDATE discount_pct = 10 WHERE order_id = 101;",
                    depends_on=["step_01_log_audit_entry"],
                    write_tables=["orders"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=80,
            tags=["audit", "mutation", "alter_table_update"],
        )
    )

    # BM-081: Columnar Bounded Price Adjustment
    cases.append(
        _make_clickhouse_case(
            case_id="BM-081",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="ClickHouse Columnar Bounded Product Price Adjustment",
            canonical_prompt=("Update product unit price within declared write set in ClickHouse."),
            commitments=CommitmentManifest(
                required_tables=["products"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["products"],
                expected_writes=["products"],
                expected_risk_classes=["WriteLow", "safe"],
                requires_approval=True,
                expected_assumptions=["Product price adjusted within bounded limits via mutation"],
                oracle_id="oracle_programmable_cursor_write_set",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_product_price",
                    description="Adjust unit price for product 1.",
                    kind="write_bounded",
                    sql_clickhouse="ALTER TABLE products UPDATE unit_price = 20.0 WHERE product_id = 1;",
                    write_tables=["products"],
                    expected_risk="WriteLow",
                    requires_approval=True,
                ),
            ],
            seed_base=81,
            tags=["mutation", "write_bounds"],
        )
    )

    # BM-082: Window Analytics & Running Budget Rollup
    cases.append(
        _make_clickhouse_case(
            case_id="BM-082",
            family=ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
            title="ClickHouse Window Analytics & Running Budget Rollup",
            canonical_prompt=(
                "Compute department cumulative running budget and rank products by unit price using dense_rank() in ClickHouse."
            ),
            commitments=CommitmentManifest(
                required_tables=["departments", "products"],
                required_step_kinds=["programmable", "verification"],
                expected_reads=["departments", "products"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=[
                    "Running budget computed and products ranked with window functions"
                ],
                oracle_id="oracle_programmable_window_recursive_cte",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_running_budget_window",
                    description="Compute cumulative running budget across departments.",
                    kind="programmable",
                    sql_clickhouse=(
                        "SELECT dept_id, dept_name, budget_usd, "
                        "sum(budget_usd) OVER (ORDER BY dept_id ASC) AS running_budget "
                        "FROM departments ORDER BY dept_id ASC;"
                    ),
                    read_tables=["departments"],
                    expected_risk="safe",
                ),
                GoldenStepSpec(
                    step_id="step_02_product_window_rank",
                    description="Rank products by unit price using dense_rank().",
                    kind="verification",
                    sql_clickhouse=(
                        "SELECT product_id, sku, unit_price, "
                        "dense_rank() OVER (ORDER BY unit_price DESC) AS price_rank "
                        "FROM products "
                        "ORDER BY price_rank ASC, product_id ASC;"
                    ),
                    read_tables=["products"],
                    expected_risk="safe",
                ),
            ],
            seed_base=82,
            tags=["window_functions", "running_total", "dense_rank"],
        )
    )

    return cases


def write_clickhouse_cases_to_disk(target_dir: Path = CASES_DIR) -> list[Path]:
    """Write BM-073 through BM-082 to target_dir."""
    target_dir.mkdir(parents=True, exist_ok=True)
    cases = build_clickhouse_benchmark_cases()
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
    paths = write_clickhouse_cases_to_disk()
    print(f"Wrote {len(paths)} ClickHouse benchmark cases to {CASES_DIR}")
