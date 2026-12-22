"""Benchmark seeder and query conformance tests for IBM Db2 (Packet 21.9).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on live IBM Db2 LUW 11.5.9.0.
- Deterministic initial table row counts match canonical benchmark specification.
- Core relational query execution, joins, aggregations, window functions,
  and recursive CTEs in Db2 SQL.
- Execution and validation of all 10 Db2 benchmark cases (BM-063 through BM-072).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.benchmark.cases_db2 import build_db2_benchmark_cases, write_db2_cases_to_disk
from tests.benchmark.oracles import seed_benchmark_database
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.db2 import Db2ConnectionConfig, Db2EngineAdapter


def _load_env_passwords() -> dict[str, str]:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    creds = {}
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            raw_line = line.strip()
            if "=" in raw_line and not raw_line.startswith("#"):
                k, v = raw_line.split("=", 1)
                creds[k.strip()] = v.strip()
    return creds


CREDS = _load_env_passwords()
DB2_PASS = CREDS.get("DB2_TEST_PASSWORD", os.environ.get("DB2_TEST_PASSWORD", "Unsql_Db2_Pass123!"))


def _create_db2_adapter() -> Db2EngineAdapter:
    os.environ["UNSQL_TEST_ALLOW_DB2INST1"] = "1"
    config = Db2ConnectionConfig(
        host="127.0.0.1",
        port=50000,
        user="db2inst1",
        password=DB2_PASS,
        database="unsqldb",
        schema_name="DB2INST1",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=True,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=True,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="db2",
        server_version="11.5",
        database_name="unsqldb",
        schema_name="DB2INST1",
        role_name="db2inst1",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:DB2_TEST_PASSWORD"},
    )
    return Db2EngineAdapter(context=context, config=config)


@pytest.fixture
def db2_db() -> Db2EngineAdapter:
    ad = _create_db2_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"Db2 container unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_seed_benchmark_database_db2(db2_db: Db2EngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(db2_db)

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


def test_db2_benchmark_analytical_queries(db2_db: Db2EngineAdapter) -> None:
    """Benchmark complex analytical queries execute correctly against seeded dataset on Db2."""
    seed_benchmark_database(db2_db)

    # 1. Join with aggregation & COALESCE
    query1 = """
    SELECT c.customer_id, c.full_name, COUNT(o.order_id) AS order_cnt,
           COALESCE(SUM(o.total_cents), 0) AS total_spent
    FROM customers c
    LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed'
    GROUP BY c.customer_id, c.full_name
    ORDER BY total_spent DESC, c.customer_id ASC
    """
    res1 = db2_db.execute_unit(query1)
    assert len(res1.rows) == 4
    # Alice and Bob tied at 50000 cents
    assert res1.rows[0]["FULL_NAME"] == "Alice Smith"
    assert int(res1.rows[0]["TOTAL_SPENT"]) == 50000
    assert res1.rows[1]["FULL_NAME"] == "Bob Jones"
    assert int(res1.rows[1]["TOTAL_SPENT"]) == 50000

    # 2. Window ranking via DENSE_RANK()
    query2 = """
    SELECT
        product_id,
        sku,
        unit_price,
        DENSE_RANK() OVER (ORDER BY unit_price DESC) AS price_rank
    FROM products
    ORDER BY price_rank ASC, product_id ASC
    """
    res2 = db2_db.execute_unit(query2)
    assert len(res2.rows) == 4
    assert res2.rows[0]["SKU"] == "SKU-CORE"
    assert res2.rows[0]["PRICE_RANK"] == 1

    # 3. Recursive CTE department hierarchy depth (Db2 syntax with implicit join)
    query3 = """
    WITH DeptHierarchy (dept_id, dept_name, parent_dept_id, depth) AS (
        SELECT dept_id, dept_name, parent_dept_id, 0 AS depth
        FROM departments
        WHERE parent_dept_id IS NULL
        UNION ALL
        SELECT d.dept_id, d.dept_name, d.parent_dept_id, r.depth + 1
        FROM departments d, DeptHierarchy r
        WHERE d.parent_dept_id = r.dept_id
    )
    SELECT dept_id, dept_name, depth
    FROM DeptHierarchy
    ORDER BY depth ASC, dept_id ASC
    """
    res3 = db2_db.execute_unit(query3)
    assert len(res3.rows) == 4
    # Root: Executive (depth 0)
    assert res3.rows[0]["DEPT_NAME"] == "Executive"
    assert res3.rows[0]["DEPTH"] == 0
    # Depth 1: Enterprise Sales, R&D Lab
    depth1_names = [r["DEPT_NAME"] for r in res3.rows if r["DEPTH"] == 1]
    assert "Enterprise Sales" in depth1_names
    assert "R&D Lab" in depth1_names
    # Depth 2: SMB Accounts
    assert res3.rows[3]["DEPT_NAME"] == "SMB Accounts"
    assert res3.rows[3]["DEPTH"] == 2


def test_db2_benchmark_cases_execution(db2_db: Db2EngineAdapter) -> None:
    """All 10 IBM Db2 benchmark cases execute each golden step successfully."""
    # Write cases to disk
    paths = write_db2_cases_to_disk()
    assert len(paths) == 10

    cases = build_db2_benchmark_cases()
    assert len(cases) == 10

    # Re-seed database fresh before case replay
    seed_benchmark_database(db2_db)

    for case in cases:
        for step in case.golden_steps:
            sql = step.sql_for_engine("db2")
            res = db2_db.execute_unit(sql, raise_on_error=True)
            assert res.status == "ok", (
                f"Case {case.case_id} step {step.step_id} failed: {res.error_message}"
            )
        db2_db.commit()
