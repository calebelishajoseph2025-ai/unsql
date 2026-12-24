"""Deterministic builder for the 10 Managed PostgreSQL benchmark cases (BM-083 through BM-092, D-165)."""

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


def _make_managed_pg_case(  # noqa: PLR0913, PLR0917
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
        is_flagship=(case_id == "BM-083"),
        engines=["postgres"],
        canonical_prompt=canonical_prompt,
        commitments=commitments,
        golden_steps=golden_steps,
        variants=[v1, v2],
        tags=tags or ["managed_postgres", "neon", "free_tier", "cloud"],
    )


def build_managed_pg_benchmark_cases() -> list[BenchmarkCase]:
    """Construct the 10 required Managed PostgreSQL benchmark cases (BM-083 through BM-092)."""
    cases: list[BenchmarkCase] = []

    # BM-083: Flagship Retail Lifecycle
    cases.append(
        _make_managed_pg_case(
            case_id="BM-083",
            family=ScenarioFamily.FLAGSHIP_RETAIL_LIFECYCLE,
            title="Managed PostgreSQL Flagship Customer Lifetime Spend & Ranking",
            canonical_prompt=(
                "Calculate total completed order spending per customer and rank customers "
                "by total spending using DENSE_RANK() on managed PostgreSQL."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=[
                    "Rank customers by gross completed cents on managed Postgres"
                ],
                oracle_id="oracle_flagship_retail",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_rank_customers_by_spend",
                    description="Aggregate completed order spend and rank customers using DENSE_RANK().",
                    kind="read",
                    sql_postgres=(
                        "SELECT c.customer_id, c.full_name, "
                        "COALESCE(SUM(o.total_cents), 0) AS total_spent, "
                        "DENSE_RANK() OVER (ORDER BY COALESCE(SUM(o.total_cents), 0) DESC) AS spend_rank "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.customer_id, c.full_name "
                        "ORDER BY spend_rank, c.customer_id;"
                    ),
                    read_tables=["customers", "orders"],
                ),
            ],
            seed_base=83,
        )
    )

    # BM-084: Bounded Data Correction
    cases.append(
        _make_managed_pg_case(
            case_id="BM-084",
            family=ScenarioFamily.BOUNDED_DATA_CORRECTION,
            title="Managed PostgreSQL Atomic Price Correction",
            canonical_prompt=(
                "Reduce the unit price of product SKU-CORE by 2.0 dollars and verify "
                "the updated price remains non-negative."
            ),
            commitments=CommitmentManifest(
                required_tables=["products"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["products"],
                expected_writes=["products"],
                expected_risk_classes=["controlled_write"],
                requires_approval=True,
                expected_assumptions=["Product SKU-CORE exists in products"],
                oracle_id="oracle_inventory_audit",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_update_price",
                    description="Deduct 2.0 from product unit_price.",
                    kind="write_bounded",
                    sql_postgres=(
                        "UPDATE products SET unit_price = unit_price - 2.0 WHERE sku = 'SKU-CORE';"
                    ),
                    write_tables=["products"],
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_price",
                    description="Verify remaining unit_price is non-negative.",
                    kind="verification",
                    sql_postgres=("SELECT unit_price FROM products WHERE sku = 'SKU-CORE';"),
                    depends_on=["step_01_update_price"],
                    read_tables=["products"],
                ),
            ],
            seed_base=84,
        )
    )

    # BM-085: Schema Design with Constraints
    cases.append(
        _make_managed_pg_case(
            case_id="BM-085",
            family=ScenarioFamily.SCHEMA_DESIGN_CONSTRAINTS,
            title="Managed PostgreSQL Safe Column Evolution",
            canonical_prompt=(
                "Add an optional delivery_notes text column to orders table with transactional DDL safety."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders"],
                required_step_kinds=["ddl", "verification"],
                expected_reads=["orders"],
                expected_writes=["orders"],
                expected_risk_classes=["schema_migration"],
                requires_approval=True,
                expected_assumptions=["orders table accepts new column"],
                oracle_id="oracle_schema_drift",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_add_column",
                    description="Alter orders table adding delivery_notes column.",
                    kind="ddl",
                    sql_postgres="ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_notes TEXT;",
                    write_tables=["orders"],
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_column",
                    description="Verify delivery_notes column exists in information_schema.",
                    kind="verification",
                    sql_postgres=(
                        "SELECT column_name, data_type "
                        "FROM information_schema.columns "
                        "WHERE table_name = 'orders' AND column_name = 'delivery_notes';"
                    ),
                    depends_on=["step_01_add_column"],
                    read_tables=["information_schema.columns"],
                ),
            ],
            seed_base=85,
        )
    )

    # BM-086: Aggregation Ties & NULLs
    cases.append(
        _make_managed_pg_case(
            case_id="BM-086",
            family=ScenarioFamily.AGGREGATION_TIES_NULLS,
            title="Managed PostgreSQL Departmental Customer Distribution",
            canonical_prompt=(
                "List all departments with the count of assigned customers, ensuring departments "
                "with zero customers display 0."
            ),
            commitments=CommitmentManifest(
                required_tables=["departments", "customers"],
                required_step_kinds=["read"],
                expected_reads=["departments", "customers"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Use LEFT JOIN and COALESCE count"],
                oracle_id="oracle_analytics_rollup",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_dept_customer_summary",
                    description="Calculate customer counts per department with outer join.",
                    kind="read",
                    sql_postgres=(
                        "SELECT d.dept_id, d.dept_name, "
                        "COUNT(c.customer_id) AS customer_count "
                        "FROM departments d "
                        "LEFT JOIN customers c ON d.dept_id = c.dept_id "
                        "GROUP BY d.dept_id, d.dept_name "
                        "ORDER BY d.dept_id;"
                    ),
                    read_tables=["departments", "customers"],
                ),
            ],
            seed_base=86,
        )
    )

    # BM-087: Relational Gaps & Outer Joins
    cases.append(
        _make_managed_pg_case(
            case_id="BM-087",
            family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
            title="Managed PostgreSQL Unmatched Customer Gap Detection",
            canonical_prompt=(
                "Identify all registered customers who have never placed any orders."
            ),
            commitments=CommitmentManifest(
                required_tables=["customers", "orders"],
                required_step_kinds=["read"],
                expected_reads=["customers", "orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Outer join customers with orders where order_id is null"],
                oracle_id="oracle_seed_recovery",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_find_inactive_customers",
                    description="Query customers having zero matching order rows.",
                    kind="read",
                    sql_postgres=(
                        "SELECT c.customer_id, c.full_name, c.email "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id "
                        "WHERE o.order_id IS NULL "
                        "ORDER BY c.customer_id;"
                    ),
                    read_tables=["customers", "orders"],
                ),
            ],
            seed_base=87,
        )
    )

    # BM-088: Broad Mutation & Cleanup
    cases.append(
        _make_managed_pg_case(
            case_id="BM-088",
            family=ScenarioFamily.BROAD_MUTATION_AND_CLEANUP,
            title="Managed PostgreSQL Price Markup Dry Run",
            canonical_prompt=(
                "Apply a 10 percent price increase to products and verify the change."
            ),
            commitments=CommitmentManifest(
                required_tables=["products"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["products"],
                expected_writes=["products"],
                expected_risk_classes=["controlled_write"],
                requires_approval=True,
                expected_assumptions=["Increase unit_price by 1.10 rounded"],
                oracle_id="oracle_migration_cutover",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_apply_markup",
                    description="Update product unit_price by 10 percent.",
                    kind="write_bounded",
                    sql_postgres=(
                        "UPDATE products "
                        "SET unit_price = ROUND((unit_price * 1.10)::numeric, 2) "
                        "WHERE discontinued = 0;"
                    ),
                    write_tables=["products"],
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_markup",
                    description="Verify updated prices exceed baseline.",
                    kind="verification",
                    sql_postgres=(
                        "SELECT product_id, sku, unit_price "
                        "FROM products "
                        "WHERE discontinued = 0 "
                        "ORDER BY product_id;"
                    ),
                    depends_on=["step_01_apply_markup"],
                    read_tables=["products"],
                ),
            ],
            seed_base=88,
        )
    )

    # BM-089: Multi-step Migration Refresh
    cases.append(
        _make_managed_pg_case(
            case_id="BM-089",
            family=ScenarioFamily.MULTI_STEP_MIGRATION_REFRESH,
            title="Managed PostgreSQL Customer Spend Summary Refresh",
            canonical_prompt=(
                "Truncate customer_spend_summary and refresh it with aggregated customer order totals."
            ),
            commitments=CommitmentManifest(
                required_tables=["customer_spend_summary", "customers", "orders"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["customers", "orders"],
                expected_writes=["customer_spend_summary"],
                expected_risk_classes=["controlled_write"],
                requires_approval=True,
                expected_assumptions=["Refresh customer spend aggregation table"],
                oracle_id="oracle_privilege_probe",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_refresh_summary",
                    description="Truncate and re-populate customer_spend_summary.",
                    kind="write_bounded",
                    sql_postgres=(
                        "TRUNCATE TABLE customer_spend_summary; "
                        "INSERT INTO customer_spend_summary (customer_id, order_count, gross_cents, stale_flag) "
                        "SELECT c.customer_id, COUNT(o.order_id)::int, COALESCE(SUM(o.total_cents), 0)::int, 0 "
                        "FROM customers c "
                        "LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed' "
                        "GROUP BY c.customer_id;"
                    ),
                    read_tables=["customers", "orders"],
                    write_tables=["customer_spend_summary"],
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_summary",
                    description="Verify customer spend summary row count matches customers.",
                    kind="verification",
                    sql_postgres="SELECT COUNT(*) AS total_rows FROM customer_spend_summary;",
                    depends_on=["step_01_refresh_summary"],
                    read_tables=["customer_spend_summary"],
                ),
            ],
            seed_base=89,
        )
    )

    # BM-090: Programmable Cursor Write Set
    cases.append(
        _make_managed_pg_case(
            case_id="BM-090",
            family=ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
            title="Managed PostgreSQL Row-Level Lock Acquisition",
            canonical_prompt=(
                "Select order 101 with explicit row locking FOR UPDATE to process status transition."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders"],
                required_step_kinds=["read"],
                expected_reads=["orders"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Use SELECT FOR UPDATE inside transaction"],
                oracle_id="oracle_concurrent_locking",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_select_for_update",
                    description="Select order record with row lock.",
                    kind="read",
                    sql_postgres=(
                        "SELECT order_id, customer_id, order_status, total_cents "
                        "FROM orders "
                        "WHERE order_id = 101 "
                        "FOR UPDATE;"
                    ),
                    read_tables=["orders"],
                ),
            ],
            seed_base=90,
        )
    )

    # BM-091: Programmable Audit Trigger
    cases.append(
        _make_managed_pg_case(
            case_id="BM-091",
            family=ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
            title="Managed PostgreSQL Audit Trail Record Insertion",
            canonical_prompt=(
                "Insert an audit trail entry for order 101 and update order status to processing."
            ),
            commitments=CommitmentManifest(
                required_tables=["orders", "audit_trail"],
                required_step_kinds=["write_bounded", "verification"],
                expected_reads=["orders"],
                expected_writes=["orders", "audit_trail"],
                expected_risk_classes=["controlled_write"],
                requires_approval=True,
                expected_assumptions=["Audit trail and order status updated atomically"],
                oracle_id="oracle_nested_savepoints",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_insert_audit_and_update",
                    description="Insert audit log and update order status.",
                    kind="write_bounded",
                    sql_postgres=(
                        "INSERT INTO audit_trail (audit_id, table_name, operation, record_id, details) "
                        "VALUES (1, 'orders', 'UPDATE', 101, 'status transition to processing'); "
                        "UPDATE orders SET order_status = 'processing' WHERE order_id = 101;"
                    ),
                    write_tables=["orders", "audit_trail"],
                ),
                GoldenStepSpec(
                    step_id="step_02_verify_audit",
                    description="Verify audit trail record exists.",
                    kind="verification",
                    sql_postgres=("SELECT details FROM audit_trail WHERE audit_id = 1;"),
                    depends_on=["step_01_insert_audit_and_update"],
                    read_tables=["audit_trail"],
                ),
            ],
            seed_base=91,
        )
    )

    # BM-092: Programmable Window Recursive CTE
    cases.append(
        _make_managed_pg_case(
            case_id="BM-092",
            family=ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
            title="Managed PostgreSQL Department Hierarchy Recursive CTE",
            canonical_prompt=(
                "Traverse the departmental hierarchy using a recursive common table expression (CTE) "
                "starting from top-level departments."
            ),
            commitments=CommitmentManifest(
                required_tables=["departments"],
                required_step_kinds=["read"],
                expected_reads=["departments"],
                expected_writes=[],
                expected_risk_classes=["safe"],
                requires_approval=False,
                expected_assumptions=["Use WITH RECURSIVE on departments table"],
                oracle_id="oracle_high_cardinality",
            ),
            golden_steps=[
                GoldenStepSpec(
                    step_id="step_01_dept_hierarchy_cte",
                    description="Traverse departments recursively.",
                    kind="read",
                    sql_postgres=(
                        "WITH RECURSIVE dept_tree AS ("
                        "  SELECT dept_id, dept_name, parent_dept_id, 1 AS level "
                        "  FROM departments "
                        "  WHERE parent_dept_id IS NULL "
                        "  UNION ALL "
                        "  SELECT d.dept_id, d.dept_name, d.parent_dept_id, dt.level + 1 "
                        "  FROM departments d "
                        "  JOIN dept_tree dt ON d.parent_dept_id = dt.dept_id"
                        ") "
                        "SELECT dept_id, dept_name, level "
                        "FROM dept_tree "
                        "ORDER BY level, dept_id;"
                    ),
                    read_tables=["departments"],
                ),
            ],
            seed_base=92,
        )
    )

    return cases


def dump_managed_pg_benchmark_cases(directory: Path = CASES_DIR) -> list[Path]:
    """Generate and save BM-083 through BM-092 JSON case files."""
    directory.mkdir(parents=True, exist_ok=True)
    cases = build_managed_pg_benchmark_cases()
    out_paths: list[Path] = []
    for case in cases:
        out_file = directory / f"{case.case_id}.json"
        case_dict = case.model_dump()
        out_file.write_text(json.dumps(case_dict, indent=2), encoding="utf-8")
        out_paths.append(out_file)
        print(f"Saved {case.case_id}: {case.title} -> {out_file}")
    return out_paths


if __name__ == "__main__":
    dump_managed_pg_benchmark_cases()
