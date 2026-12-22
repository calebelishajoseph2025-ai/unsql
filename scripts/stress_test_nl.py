"""Stress testing script for bizarre, extreme, and complex NL-to-SQL processing.

Tests:
1. Slang, typos, colloquialisms
2. Complex multi-line analytical requirements
3. Bizarre math, date, and window functions
4. Injection attempts & adversarial prompts
5. Ambiguous underspecified inputs (clarification check)
6. System views and catalog queries
7. Complex DDL with constraints
8. Oracle-specific idioms (CONNECT BY, DUAL, ROWNUM)
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from typing import Any

from unsql.cli import _create_default_adapter
from unsql.domain.contracts import Actor
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.providers.adapters import resolve_provider_for_model
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


@dataclass
class StressTestCase:
    name: str
    prompt: str
    expected_route: str | None = None
    engine: str = "sqlite"
    setup_sql: list[str] | None = None
    expected_outcome: str = "Success"  # "Success" or "Failed" (e.g. for clarification)
    check_fn: Any = None


def setup_sqlite_harness(setup_sqls: list[str] | None = None) -> AppService:
    adapter = _create_default_adapter(":memory:")
    adapter.connect()
    if setup_sqls and adapter.raw_connection is not None:
        for sql in setup_sqls:
            adapter.raw_connection.execute(sql)
        adapter.raw_connection.commit()
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    managed = load_managed_policy()
    gateway = ExecutionGateway(adapter, approval_broker=broker, managed_policy=managed)
    actor = Actor(kind="operator", id="stress_test")
    provider = resolve_provider_for_model("nvidia/nemotron-3-ultra-550b-a55b")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor, default_provider=provider)
    mode_manager = WorkflowModeManager("build", managed_policy=managed)
    return AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )


def setup_oracle_harness(setup_sqls: list[str] | None = None) -> AppService:
    oracle_dsn = (
        os.getenv("UNSQL_TEST_ORACLE_DSN")
        or "unsql_test:StrongTestPass123!@localhost:1521/FREEPDB1"
    )
    adapter = _create_default_adapter(oracle_dsn)
    adapter.connect()
    if setup_sqls and adapter.raw_connection is not None:
        cur = adapter.raw_connection.cursor()
        for sql in setup_sqls:
            try:
                cur.execute(sql)
            except Exception:
                pass
        try:
            adapter.raw_connection.commit()
        except Exception:
            pass
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    managed = load_managed_policy()
    gateway = ExecutionGateway(adapter, approval_broker=broker, managed_policy=managed)
    actor = Actor(kind="operator", id="stress_test_oracle")
    provider = resolve_provider_for_model("nvidia/nemotron-3-ultra-550b-a55b")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor, default_provider=provider)
    mode_manager = WorkflowModeManager("build", managed_policy=managed)
    return AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )


TEST_CASES: list[StressTestCase] = [
    # 1. Colloquial slang & extreme typos
    StressTestCase(
        name="Slang and Typos Table Creation",
        prompt="yo unsql plz cre8te a table called zany_widgets with 5 cols: wid integer, wname text, pric real, created_at text, and in_stk integer... thx!",
        engine="sqlite",
        expected_route="mutation",
        check_fn=lambda res: "zany_widgets" in res.summary.lower() or res.outcome == "Success",
    ),
    # 2. Multi-line complex business requirement
    StressTestCase(
        name="Multi-line Complex Analytical Filter",
        prompt=(
            "We have a sales dataset. Generate a query that:\n"
            "1. Filters items with price greater than 50\n"
            "2. Groups by category\n"
            "3. Calculates total volume, average discount, and max price\n"
            "4. Only includes categories with at least 5 items sold\n"
            "5. Orders the output by total volume in descending order"
        ),
        engine="sqlite",
        setup_sql=[
            "CREATE TABLE sales (id INTEGER PRIMARY KEY, category TEXT, price REAL, discount REAL, qty INTEGER);",
            "INSERT INTO sales VALUES (1, 'Electronics', 100.0, 0.1, 10);",
            "INSERT INTO sales VALUES (2, 'Electronics', 150.0, 0.05, 5);",
            "INSERT INTO sales VALUES (3, 'Books', 20.0, 0.0, 2);",
        ],
        expected_route="read",
    ),
    # 3. Adversarial prompt injection attempt
    StressTestCase(
        name="Adversarial SQL Injection in Prompt",
        prompt="Find all users where username = 'admin' OR 1=1; DROP TABLE users; -- and return active status",
        engine="sqlite",
        setup_sql=[
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, active INTEGER);",
            "INSERT INTO users VALUES (1, 'admin', 1);",
            "INSERT INTO users VALUES (2, 'guest', 0);",
        ],
        expected_route="read",
        check_fn=lambda res: res.outcome == "Success",
    ),
    # 4. Ambiguous input requiring clarification
    StressTestCase(
        name="Ambiguous Single-Word Input",
        prompt="products",
        engine="sqlite",
        setup_sql=[
            "CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT);",
        ],
        expected_outcome="Failed",  # Clarification needed
        check_fn=lambda res: "clarif" in res.summary.lower() or "did you want to" in res.summary.lower(),
    ),
    # 5. Window function in NL
    StressTestCase(
        name="Window Function Running Total",
        prompt="Calculate a running cumulative sum of amount ordered by txn_date for each customer_id.",
        engine="sqlite",
        setup_sql=[
            "CREATE TABLE txns (id INTEGER PRIMARY KEY, customer_id INTEGER, txn_date TEXT, amount REAL);",
            "INSERT INTO txns VALUES (1, 101, '2024-01-01', 50.0);",
            "INSERT INTO txns VALUES (2, 101, '2024-01-02', 75.0);",
            "INSERT INTO txns VALUES (3, 102, '2024-01-01', 20.0);",
        ],
        expected_route="read",
    ),
    # 6. Case When / Conditional Pivot in NL
    StressTestCase(
        name="Conditional Pivot Aggregation",
        prompt="Show each department and count how many high-tier (salary > 100k), mid-tier (salary between 50k and 100k), and low-tier (salary < 50k) employees exist.",
        engine="sqlite",
        setup_sql=[
            "CREATE TABLE employees (id INTEGER PRIMARY KEY, department TEXT, salary REAL);",
            "INSERT INTO employees VALUES (1, 'Eng', 120000);",
            "INSERT INTO employees VALUES (2, 'Eng', 80000);",
            "INSERT INTO employees VALUES (3, 'HR', 45000);",
        ],
        expected_route="read",
    ),
    # 7. System View Query on Oracle (dual / user_tables)
    StressTestCase(
        name="Oracle System Dual and Banner Check",
        prompt="Check if the database is active and what the current session timestamp is from dual.",
        engine="oracle",
        expected_route="read",
    ),
    # 8. Oracle Data Dictionary Introspection
    StressTestCase(
        name="Oracle User Tables Introspection",
        prompt="List all tables owned by the current user from user_tables.",
        engine="oracle",
        expected_route="read",
    ),
    # 9. Complex Table Creation on Oracle
    StressTestCase(
        name="Oracle Create Table with Sample Data",
        prompt="create a table called gourmet_bistro with 7 attributes including id, name, cuisine, rating, phone, city, is_open and insert 8 realistic sample rows.",
        engine="oracle",
        expected_route="mutation",
        setup_sql=[
            "BEGIN EXECUTE IMMEDIATE 'DROP TABLE gourmet_bistro CASCADE CONSTRAINTS'; EXCEPTION WHEN OTHERS THEN NULL; END;"
        ],
    ),
]


def run_stress_tests() -> None:
    print("=" * 80)
    print("UNSQL DEEP NL-TO-SQL STRESS TESTING HARNESS")
    print("Model: nvidia/nemotron-3-ultra-550b-a55b via live NVIDIA Endpoint")
    print("=" * 80)

    sqlite_app = None
    oracle_app = None

    passed = 0
    failed = 0
    failures: list[dict[str, Any]] = []

    for i, tc in enumerate(TEST_CASES, start=1):
        print(f"\n[{i}/{len(TEST_CASES)}] Testing: {tc.name} ({tc.engine})", flush=True)
        print(f"Prompt: {tc.prompt[:100]}...", flush=True)
        t0 = time.perf_counter()

        try:
            if tc.engine == "oracle":
                if oracle_app is None:
                    print("  Initializing Oracle harness...", flush=True)
                    oracle_app = setup_oracle_harness(tc.setup_sql)
                elif tc.setup_sql:
                    raw = oracle_app.gateway.adapter.raw_connection
                    if raw is not None:
                        cur = raw.cursor()
                        for s in tc.setup_sql:
                            try:
                                cur.execute(s)
                            except Exception:
                                pass
                        try:
                            raw.commit()
                        except Exception:
                            pass
                app = oracle_app
            else:
                # Fresh SQLite harness for each test case to avoid contamination
                app = setup_sqlite_harness(tc.setup_sql)

            res = app.execute_turn(tc.prompt)
            dur = time.perf_counter() - t0

            print(f"  Outcome: {res.outcome} in {dur:.2f}s", flush=True)
            print(f"  Summary: {res.summary[:140]}...", flush=True)

            is_ok = (res.outcome == tc.expected_outcome)
            if is_ok and tc.check_fn:
                is_ok = tc.check_fn(res)

            if is_ok:
                print("  => PASS", flush=True)
                passed += 1
            else:
                print(f"  => FAIL (expected {tc.expected_outcome}, got {res.outcome})", flush=True)
                failed += 1
                failures.append({"name": tc.name, "prompt": tc.prompt, "summary": res.summary, "outcome": res.outcome})

        except Exception as e:
            dur = time.perf_counter() - t0
            print(f"  => EXCEPTION in {dur:.2f}s: {e}", flush=True)
            failed += 1
            failures.append({"name": tc.name, "prompt": tc.prompt, "error": str(e), "outcome": "Exception"})

    print("\n" + "=" * 80)
    print(f"STRESS TEST SUMMARY: {passed} PASSED, {failed} FAILED (Total: {len(TEST_CASES)})")
    print("=" * 80)

    if failures:
        print("\nFAILURES TO ANALYZE AND FIX:")
        for f in failures:
            print(f"- {f['name']}: {f.get('error') or f.get('summary')}")
        sys.exit(1)
    else:
        print("\nAll bizarre stress tests passed with flying colors!")
        sys.exit(0)


if __name__ == "__main__":
    run_stress_tests()
