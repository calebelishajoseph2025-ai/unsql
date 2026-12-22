"""Benchmark seeder and query conformance tests for MariaDB and MySQL (Packet 13.10).

Verifies:
- Seeding canonical benchmark dataset (8 tables) on live MariaDB 11.4 and MySQL 8.4 containers.
- Deterministic initial table row counts match canonical benchmark specification.
- Core relational query execution, joins, aggregations, and window functions on MySQL/MariaDB.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.benchmark.oracles import seed_benchmark_database
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter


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
MARIADB_PASS = CREDS.get("MARIADB_TEST_PASSWORD", os.environ.get("MARIADB_TEST_PASSWORD", ""))
MYSQL_PASS = CREDS.get("MYSQL_TEST_PASSWORD", os.environ.get("MYSQL_TEST_PASSWORD", ""))


def _create_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="unsql_admin",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


@pytest.fixture(params=["mariadb", "mysql"])
def db(request: pytest.FixtureRequest) -> MySQLEngineAdapter:
    ad = _create_adapter(request.param)
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"{request.param} container unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_seed_benchmark_database_mysql_and_mariadb(db: MySQLEngineAdapter) -> None:
    """Canonical 8-table dataset seeds deterministically with exact expected row counts."""
    counts = seed_benchmark_database(db)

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


def test_benchmark_analytical_queries(db: MySQLEngineAdapter) -> None:
    """Benchmark complex analytical queries execute correctly against seeded dataset."""
    seed_benchmark_database(db)

    # 1. Join with aggregation
    query1 = """
    SELECT c.customer_id, c.full_name, COUNT(o.order_id) AS order_cnt,
           COALESCE(SUM(o.total_cents), 0) AS total_spent
    FROM customers c
    LEFT JOIN orders o ON c.customer_id = o.customer_id AND o.order_status = 'completed'
    GROUP BY c.customer_id, c.full_name
    ORDER BY total_spent DESC, c.customer_id ASC;
    """
    res1 = db.execute_query(query1)
    assert len(res1.rows) == 4
    # Alice and Bob tied at 50000
    assert res1.rows[0]["full_name"] == "Alice Smith"
    assert int(res1.rows[0]["total_spent"]) == 50000
    assert res1.rows[1]["full_name"] == "Bob Jones"
    assert int(res1.rows[1]["total_spent"]) == 50000

    # 2. Window ranking
    query2 = """
    SELECT
        product_id,
        sku,
        unit_price,
        DENSE_RANK() OVER (ORDER BY unit_price DESC) AS price_rank
    FROM products
    ORDER BY price_rank ASC, product_id ASC;
    """
    res2 = db.execute_query(query2)
    assert len(res2.rows) == 4
    assert res2.rows[0]["sku"] == "SKU-CORE"
    assert res2.rows[0]["price_rank"] == 1
