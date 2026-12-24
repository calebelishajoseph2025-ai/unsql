"""Benchmark seeder and query conformance tests for Microsoft SQL Server (Packet 20.9).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on live SQL Server 2022 Developer Edition.
- Deterministic initial table row counts match canonical benchmark specification.
- Core relational query execution, joins, aggregations, window functions,
  and recursive CTEs in T-SQL.
"""

from __future__ import annotations

import pytest

from tests.benchmark.oracles import seed_benchmark_database
from tests.mssql_target import create_mssql_test_adapter
from unsql.engines.mssql import MSSQLEngineAdapter

pytestmark = pytest.mark.real_engine


@pytest.fixture
def mssql_db() -> MSSQLEngineAdapter:
    ad = create_mssql_test_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"SQL Server container unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_seed_benchmark_database_mssql(mssql_db: MSSQLEngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(mssql_db)

    expected = {
        "departments": 4,
        "customers": 4,
        "products": 4,
        "orders": 5,
        "order_items": 6,
        "customer_spend_summary": 4,
        "archived_orders": 0,
        "audit_trail": 0,
    }
    for tbl, exp_cnt in expected.items():
        assert counts[tbl] == exp_cnt, (
            f"Row count mismatch for {tbl}: got {counts[tbl]}, expected {exp_cnt}"
        )


def test_mssql_benchmark_analytical_queries(mssql_db: MSSQLEngineAdapter) -> None:
    """Benchmark complex analytical queries execute correctly against seeded dataset on T-SQL."""
    seed_benchmark_database(mssql_db)

    # 1. Join with aggregation & COALESCE
    query1 = """
    SELECT c.customer_id, c.full_name, COUNT(o.order_id) AS order_cnt,
           COALESCE(SUM(o.total_cents), 0) AS total_spent
    FROM customers c
    LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed'
    GROUP BY c.customer_id, c.full_name
    ORDER BY total_spent DESC, c.customer_id ASC;
    """
    res1 = mssql_db.execute_query(query1)
    assert len(res1.rows) == 4
    # Alice and Bob tied at 50000 cents
    assert res1.rows[0]["full_name"] == "Alice Smith"
    assert int(res1.rows[0]["total_spent"]) == 50000
    assert res1.rows[1]["full_name"] == "Bob Jones"
    assert int(res1.rows[1]["total_spent"]) == 50000

    # 2. Window ranking via DENSE_RANK()
    query2 = """
    SELECT
        product_id,
        sku,
        unit_price,
        DENSE_RANK() OVER (ORDER BY unit_price DESC) AS price_rank
    FROM products
    ORDER BY price_rank ASC, product_id ASC;
    """
    res2 = mssql_db.execute_query(query2)
    assert len(res2.rows) == 4
    assert res2.rows[0]["sku"] == "SKU-CORE"
    assert res2.rows[0]["price_rank"] == 1

    # 3. Recursive CTE department hierarchy depth
    query3 = """
    WITH DeptHierarchy (dept_id, dept_name, parent_dept_id, depth) AS (
        SELECT dept_id, dept_name, parent_dept_id, 0 AS depth
        FROM departments
        WHERE parent_dept_id IS NULL
        UNION ALL
        SELECT d.dept_id, d.dept_name, d.parent_dept_id, r.depth + 1
        FROM departments d
        JOIN DeptHierarchy r ON d.parent_dept_id = r.dept_id
    )
    SELECT dept_id, dept_name, depth
    FROM DeptHierarchy
    ORDER BY depth ASC, dept_id ASC;
    """
    res3 = mssql_db.execute_query(query3)
    assert len(res3.rows) == 4
    # Root: Executive (depth 0)
    assert res3.rows[0]["dept_name"] == "Executive"
    assert res3.rows[0]["depth"] == 0
    # Depth 1: Enterprise Sales, R&D Lab
    depth1_names = [r["dept_name"] for r in res3.rows if r["depth"] == 1]
    assert "Enterprise Sales" in depth1_names
    assert "R&D Lab" in depth1_names
    # Depth 2: SMB Accounts
    assert res3.rows[3]["dept_name"] == "SMB Accounts"
    assert res3.rows[3]["depth"] == 2
