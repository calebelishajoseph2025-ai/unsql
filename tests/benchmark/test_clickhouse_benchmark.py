"""Benchmark seeder and query conformance tests for ClickHouse (Packet 22.9).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on live ClickHouse LTS 24.3.
- Deterministic initial table row counts match canonical benchmark specification.
- Core relational query execution, joins, aggregations, window functions in ClickHouse SQL.
- Execution and validation of all 10 ClickHouse benchmark cases (BM-073 through BM-082).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.benchmark.cases_clickhouse import (
    build_clickhouse_benchmark_cases,
    write_clickhouse_cases_to_disk,
)
from tests.benchmark.oracles import seed_benchmark_database
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.clickhouse import (
    ClickHouseConnectionConfig,
    ClickHouseEngineAdapter,
)


def _get_ch_password() -> str:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("CLICKHOUSE_TEST_PASSWORD="):
                return line.split("=", 1)[1].strip()
    return os.environ.get("CLICKHOUSE_TEST_PASSWORD", "")


CH_PASS = _get_ch_password()
pytestmark = pytest.mark.real_engine


def _create_clickhouse_adapter() -> ClickHouseEngineAdapter:
    config = ClickHouseConnectionConfig(
        host="127.0.0.1",
        port=8123,
        user="unsql_admin",
        password=CH_PASS,
        database="unsql_test_db",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=False,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="clickhouse",
        server_version="24.3",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:CLICKHOUSE_TEST_PASSWORD"},
    )
    return ClickHouseEngineAdapter(context=context, config=config, enforce_tickets=False)


@pytest.fixture
def ch_db() -> ClickHouseEngineAdapter:
    ad = _create_clickhouse_adapter()
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"ClickHouse container unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_seed_benchmark_database_clickhouse(ch_db: ClickHouseEngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(ch_db)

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


def test_clickhouse_benchmark_analytical_queries(ch_db: ClickHouseEngineAdapter) -> None:
    """Benchmark complex analytical queries execute correctly against ClickHouse."""
    seed_benchmark_database(ch_db)

    # 1. Join with aggregation & COALESCE
    query1 = """
    SELECT c.customer_id, c.full_name, count(o.order_id) AS order_cnt,
           COALESCE(SUM(o.total_cents), 0) AS total_spent
    FROM customers c
    LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed'
    GROUP BY c.customer_id, c.full_name
    ORDER BY total_spent DESC, c.customer_id ASC
    """
    res1 = ch_db.execute_unit(query1)
    assert len(res1.rows) == 4
    # Alice and Bob tied at 50000 cents
    assert res1.rows[0]["full_name"] == "Alice Smith"
    assert int(res1.rows[0]["total_spent"]) == 50000
    assert res1.rows[1]["full_name"] == "Bob Jones"
    assert int(res1.rows[1]["total_spent"]) == 50000

    # 2. Window ranking via dense_rank()
    query2 = """
    SELECT
        product_id,
        sku,
        unit_price,
        dense_rank() OVER (ORDER BY unit_price DESC) AS price_rank
    FROM products
    ORDER BY price_rank ASC, product_id ASC
    """
    res2 = ch_db.execute_unit(query2)
    assert len(res2.rows) == 4
    assert res2.rows[0]["sku"] == "SKU-CORE"
    assert res2.rows[0]["price_rank"] == 1

    # 3. Running window rollup over department budgets
    query3 = """
    SELECT dept_id, dept_name, budget_usd,
           sum(budget_usd) OVER (ORDER BY dept_id ASC) AS running_budget
    FROM departments ORDER BY dept_id ASC
    """
    res3 = ch_db.execute_unit(query3)
    assert len(res3.rows) == 4
    assert res3.rows[0]["dept_name"] == "Executive"
    assert float(res3.rows[0]["running_budget"]) == 1000.0
    assert float(res3.rows[3]["running_budget"]) == 2500.0


def test_clickhouse_benchmark_cases_execution(ch_db: ClickHouseEngineAdapter) -> None:
    """All 10 ClickHouse benchmark cases execute each golden step successfully."""
    # Write cases to disk
    paths = write_clickhouse_cases_to_disk()
    assert len(paths) == 10

    cases = build_clickhouse_benchmark_cases()
    assert len(cases) == 10

    # Re-seed database fresh before case replay
    seed_benchmark_database(ch_db)

    for case in cases:
        for step in case.golden_steps:
            sql = step.sql_for_engine("clickhouse")
            res = ch_db.execute_unit(sql, raise_on_error=True)
            assert res.status == "ok", (
                f"Case {case.case_id} step {step.step_id} failed: {res.error_message}"
            )
