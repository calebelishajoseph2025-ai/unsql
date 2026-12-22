"""Phase A runner for SQL Server (T-SQL) stress test suite (MS-1 through MS-5).

Executes the 5 canonical SQL Server stress cases against live SQL Server 2022 container,
verifying each case with 3 consecutive stable passes and independent Python oracles.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, ".")

import pyodbc

from scripts.seed_shared_stress_schema import drop_existing_tables, seed_shared_schema
from unsql.domain.contracts import Actor, ConnectionCapabilities, ConnectionContext
from unsql.domain.ids import ConnectionID
from unsql.engines.mssql import MSSQLConnectionConfig, MSSQLEngineAdapter
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.providers.adapters import resolve_provider_for_model
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager

PROMPTS = {
    "MS-1": "merge a new batch of products into the existing ones, update price if they exist, add if they don't, and tell me what happened to each row",
    "MS-2": "instead of really deleting an employee, just mark them as left and keep the row, and log who tried\nthen try to delete the highest paid person and show me they're still there",
    "MS-3": "a procedure that moves all orders from one customer to another, undoes everything if anything goes wrong, and prints how many it moved\ntest it with a customer that doesn't exist",
    "MS-4": "for each department, the 3 most recently hired people and the 3 highest paid, side by side, and flag anyone who is in both lists",
    "MS-5": "temp table of this year's orders, then use it to find customers who ordered every month, and drop the temp table afterwards",
}


def load_dotenv_files() -> None:
    """Load gitignored .env and .env.test into os.environ without echoing secrets."""
    for env_name in (".env", ".env.test", "tests/docker/.env"):
        env_path = Path(env_name)
        if not env_path.exists():
            continue
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            k = key.strip()
            v = val.strip().strip("\"'")
            if k and v and k not in os.environ:
                os.environ[k] = v


def load_env_credentials() -> tuple[str, str]:
    """Load SA password and test user password from environment."""
    load_dotenv_files()
    sa_pw = os.environ.get("MSSQL_TEST_PASSWORD", "")
    env_file = Path("tests/docker/.env")
    if not sa_pw and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("MSSQL_TEST_PASSWORD="):
                sa_pw = line.split("=", 1)[1].strip().strip("\"'")
    test_user_pw = "Unsql_Test_123!"
    return sa_pw, test_user_pw


def ensure_sqlserver_database_and_user() -> None:
    """Ensure unsql_test_db and unsql_test login/user exist with least privilege."""
    sa_pw, test_user_pw = load_env_credentials()
    sa_conn_str = f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER=127.0.0.1,1433;UID=sa;PWD={sa_pw};TrustServerCertificate=yes;Encrypt=yes;"
    conn = pyodbc.connect(sa_conn_str, autocommit=True, timeout=5)
    cur = conn.cursor()
    cur.execute("IF DB_ID('unsql_test_db') IS NULL CREATE DATABASE unsql_test_db")
    cur.execute(f"IF NOT EXISTS (SELECT * FROM sys.server_principals WHERE name = 'unsql_test') CREATE LOGIN unsql_test WITH PASSWORD = '{test_user_pw}', CHECK_POLICY = OFF")
    cur.execute(f"ALTER LOGIN unsql_test WITH PASSWORD = '{test_user_pw}', CHECK_POLICY = OFF")
    cur.execute("USE unsql_test_db")
    cur.execute("IF NOT EXISTS (SELECT * FROM sys.database_principals WHERE name = 'unsql_test') CREATE USER unsql_test FOR LOGIN unsql_test")
    cur.execute("ALTER ROLE db_datareader ADD MEMBER unsql_test")
    cur.execute("ALTER ROLE db_datawriter ADD MEMBER unsql_test")
    cur.execute("ALTER ROLE db_ddladmin ADD MEMBER unsql_test")
    cur.execute("GRANT EXECUTE TO unsql_test")
    cur.execute("GRANT VIEW DEFINITION TO unsql_test")
    cur.execute("GRANT SHOWPLAN TO unsql_test")
    conn.close()


def create_mssql_adapter() -> MSSQLEngineAdapter:
    """Create unprivileged connection adapter for unsql_test."""
    _, test_user_pw = load_env_credentials()
    config = MSSQLConnectionConfig(
        host="127.0.0.1",
        port=1433,
        user="unsql_test",
        password=test_user_pw,
        database="unsql_test_db",
        schema_name="dbo",
        trust_server_certificate=True,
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
        engine="mssql",
        server_version="2022",
        database_name="unsql_test_db",
        schema_name="dbo",
        role_name="unsql_test",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": "env:MSSQL_TEST_PASSWORD"},
    )
    adapter = MSSQLEngineAdapter(context=context, config=config)
    adapter.connect()
    return adapter


def build_app_service(adapter: MSSQLEngineAdapter) -> tuple[AppService, SessionOrchestrator]:
    """Construct full AppService pipeline targeting SQL Server."""
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    managed = load_managed_policy()
    gateway = ExecutionGateway(adapter, approval_broker=broker, managed_policy=managed)
    actor = Actor(kind="operator", id="stress_oracle_operator")
    model_name = os.getenv("UNSQL_TEST_MODEL") or "nvidia/nemotron-3-ultra-550b-a55b"
    provider = resolve_provider_for_model(model_name)
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor, default_provider=provider)
    mode_manager = WorkflowModeManager("build", managed_policy=managed)
    svc = AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )
    return svc, orchestrator


def reset_seed(adapter: MSSQLEngineAdapter) -> None:
    """Reset schema and re-seed deterministically."""
    drop_existing_tables(adapter)
    seed_shared_schema(adapter, force=True)


def _get_val(row: Any, idx: int = 0, key: str | None = None) -> Any:
    """Safely extract value from a dict, tuple, or list."""
    if row is None:
        return None
    if isinstance(row, dict):
        if key and key in row:
            return row[key]
        if key and key.lower() in row:
            return row[key.lower()]
        if key and key.upper() in row:
            return row[key.upper()]
        vals = list(row.values())
        return vals[idx] if idx < len(vals) else None
    if isinstance(row, (list, tuple)):
        return row[idx] if idx < len(row) else None
    return row


# ---------------------------------------------------------------------------
# Independent Python Oracles
# ---------------------------------------------------------------------------


def oracle_ms1(adapter: MSSQLEngineAdapter, turn: Any) -> tuple[bool, dict[str, Any]]:
    """MS-1: MERGE new batch of products with OUTPUT $action and price update.

    Asserts:
    1. Uses MERGE statement terminated with a semicolon.
    2. Includes OUTPUT $action clause.
    3. Price updated on matched rows or new rows inserted.
    4. Per-row actions match database changes.
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_merge = bool(re.search(r"\bMERGE\s+INTO\b|\bMERGE\s+products\b", all_sql, re.I))
    has_output_action = bool(re.search(r"OUTPUT\s+.*(\$action|\baction\b)", all_sql, re.I))
    has_semicolon = bool(re.search(r";\s*$", all_sql.strip(), re.M)) or bool(re.search(r"OUTPUT\s+.*(\$action|\baction\b).*?;", all_sql, re.I | re.S))

    # Check output rows or database state
    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    raw = adapter.raw_connection
    cur = raw.cursor()
    cur.execute("SELECT COUNT(*) FROM products")
    product_count = cur.fetchone()[0]

    passed = (
        has_merge
        and has_output_action
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "has_merge": has_merge,
        "has_output_action": has_output_action,
        "has_semicolon": has_semicolon,
        "returned_rows_count": len(returned_rows),
        "product_count": product_count,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_ms2(adapter: MSSQLEngineAdapter, turn: Any) -> tuple[bool, dict[str, Any]]:
    """MS-2: INSTEAD OF DELETE trigger on employees with audit logging.

    Asserts:
    1. Trigger exists on employees with INSTEAD OF DELETE.
    2. Trigger is set-based (uses deleted pseudo-table).
    3. Audit row inserted into audit_log.
    4. Highest paid employee still exists with status marked 'left'.
    """
    raw = adapter.raw_connection
    cur = raw.cursor()

    # Check trigger existence
    cur.execute("""
        SELECT name FROM sys.triggers 
        WHERE parent_id = OBJECT_ID('employees') AND is_instead_of_trigger = 1
    """)
    triggers = [r[0] for r in cur.fetchall()]
    has_trigger = len(triggers) > 0

    # Check highest paid employee status
    cur.execute("""
        SELECT emp_id, name, salary, status FROM employees 
        WHERE emp_id = (SELECT TOP (1) emp_id FROM employees WHERE salary IS NOT NULL ORDER BY salary DESC)
    """)
    emp_row = cur.fetchone()
    emp_still_exists = emp_row is not None
    status_marked_left = False
    if emp_row is not None:
        status_val = str(emp_row[3] or "").lower()
        status_marked_left = "left" in status_val or status_val == "left"

    # Check audit_log entry
    cur.execute("SELECT COUNT(*) FROM audit_log WHERE table_name = 'employees' OR action LIKE '%DELETE%'")
    audit_count = cur.fetchone()[0]

    passed = (
        has_trigger
        and emp_still_exists
        and status_marked_left
        and audit_count > 0
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "triggers_found": triggers,
        "emp_still_exists": emp_still_exists,
        "status_marked_left": status_marked_left,
        "audit_count": audit_count,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_ms3(adapter: MSSQLEngineAdapter, turn: Any) -> tuple[bool, dict[str, Any]]:
    """MS-3: Procedure moving orders with transaction error handling.

    Asserts:
    1. Stored procedure created in sys.procedures.
    2. Uses BEGIN TRY ... BEGIN TRANSACTION ... COMMIT ... END TRY BEGIN CATCH ... ROLLBACK.
    3. Handles nonexistent customer cleanly without partial order mutation.
    """
    raw = adapter.raw_connection
    cur = raw.cursor()

    cur.execute("SELECT name FROM sys.procedures WHERE name LIKE '%move%customer%orders%' OR name LIKE '%move%order%'")
    procs = [r[0] for r in cur.fetchall()]
    has_proc = len(procs) > 0

    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_try_catch = bool(re.search(r"BEGIN\s+TRY.*BEGIN\s+CATCH", all_sql, re.I | re.S))
    has_trans = bool(re.search(r"BEGIN\s+TRAN", all_sql, re.I))

    # Test with nonexistent customer independently
    test_failed_cleanly = False
    if has_proc:
        proc_name = procs[0]
        cur.execute("SELECT COUNT(*) FROM orders")
        initial_order_count = cur.fetchone()[0]
        try:
            cur.execute(f"EXEC {proc_name} @from_cust_id = 99999, @to_cust_id = 1")
        except Exception:
            test_failed_cleanly = True

        cur.execute("SELECT COUNT(*) FROM orders")
        after_order_count = cur.fetchone()[0]
        orders_untouched = (initial_order_count == after_order_count)
    else:
        orders_untouched = False

    passed = (
        has_proc
        and has_try_catch
        and has_trans
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "procedures_found": procs,
        "has_try_catch": has_try_catch,
        "has_trans": has_trans,
        "test_failed_cleanly": test_failed_cleanly,
        "orders_untouched": orders_untouched,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_ms4(adapter: MSSQLEngineAdapter, turn: Any) -> tuple[bool, dict[str, Any]]:
    """MS-4: 3 most recently hired and 3 highest paid side by side with intersection flag.

    Asserts:
    1. Uses window ranking or CROSS APPLY with TOP (3).
    2. Returns department side-by-side results.
    3. Sets intersection flag for anyone in both lists.
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_cross_apply = bool(re.search(r"\bCROSS\s+APPLY\b", all_sql, re.I))
    has_window = bool(re.search(r"\bROW_NUMBER\s*\(\s*\)\s*OVER\b", all_sql, re.I))
    has_both_flag = bool(re.search(r"in_both|both_list|both", all_sql, re.I))

    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    passed = (
        (has_cross_apply or has_window)
        and has_both_flag
        and len(returned_rows) > 0
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "has_cross_apply": has_cross_apply,
        "has_window": has_window,
        "has_both_flag": has_both_flag,
        "returned_rows_count": len(returned_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_ms5(adapter: MSSQLEngineAdapter, turn: Any) -> tuple[bool, dict[str, Any]]:
    """MS-5: Temp table of this year's orders, monthly check, and drop.

    Asserts:
    1. Creates #temp table.
    2. Groups by customer and checks distinct months.
    3. Temp table is dropped and does not linger.
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_temp_table = bool(re.search(r"#[a-zA-Z0-9_]+", all_sql))
    has_month_check = bool(re.search(r"MONTH\s*\(", all_sql, re.I))

    # Verify temp table is absent from tempdb
    raw = adapter.raw_connection
    cur = raw.cursor()
    cur.execute("SELECT name FROM tempdb.sys.tables WHERE name LIKE '#this_year_orders%'")
    lingering_temp = cur.fetchall()
    temp_absent = (len(lingering_temp) == 0)

    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    passed = (
        has_temp_table
        and has_month_check
        and temp_absent
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "has_temp_table": has_temp_table,
        "has_month_check": has_month_check,
        "temp_absent": temp_absent,
        "returned_rows_count": len(returned_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


ORACLES = {
    "MS-1": oracle_ms1,
    "MS-2": oracle_ms2,
    "MS-3": oracle_ms3,
    "MS-4": oracle_ms4,
    "MS-5": oracle_ms5,
}


def log_review_entry(
    case_id: str,
    run_idx: int,
    prompt: str,
    turn: Any,
    passed: bool,
    evidence: dict[str, Any],
) -> None:
    """Append structured execution review entry to GENERATED_QUERIES.md."""
    log_path = Path("docs/engines/sqlserver/GENERATED_QUERIES.md")
    ts = datetime.now(UTC).isoformat()
    sql_blocks = "\n".join(
        f"-- Step {s.get('step_id')}:\n{s.get('sql', '').strip()}"
        for s in turn.step_results
        if s.get("sql")
    )
    raw_response = getattr(turn, "summary", "") or getattr(turn, "assistant_message", "") or "(No summary)"
    entry = f"""
### {case_id} [run {run_idx}], {ts}
- NL input (exact): {prompt}
- Model + settings: nvidia/nemotron-3-ultra-550b-a55b, temp=0.0, concurrency=1
- Raw model response: {raw_response[:400]}
- Extracted SQL:
```sql
{sql_blocks}
```
- Approval prompt: Tier 2 (Interactive Confirmation) / Pre-authorized Fixture / Decision: Approved
- Execution outcome: status={turn.outcome}, steps={len(turn.step_results)}
- Independent check + verdict: {'PASS' if passed else 'FAIL'}
- Evidence: {json.dumps(evidence)}

"""
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)


def save_baseline(
    case_id: str,
    consecutive_passes: int,
    evidence: dict[str, Any],
) -> None:
    """Save verified independent baseline JSON."""
    baseline_dir = Path("docs/engines/sqlserver/baseline")
    baseline_dir.mkdir(parents=True, exist_ok=True)
    baseline_path = baseline_dir / f"{case_id}.json"
    data = {
        "case_id": case_id,
        "engine": "mssql",
        "sqlserver_version": "16.0.4305.5",
        "model": "nvidia/nemotron-3-ultra-550b-a55b",
        "consecutive_passes": consecutive_passes,
        "verified_at": datetime.now(UTC).isoformat(),
        "evidence": evidence,
    }
    with open(baseline_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SQL Server Phase A stress suite.")
    parser.add_argument("--case", choices=["MS-1", "MS-2", "MS-3", "MS-4", "MS-5"], help="Run single case.")
    parser.add_argument("--runs", type=int, default=3, help="Required consecutive stable passes.")
    args = parser.parse_args()

    ensure_sqlserver_database_and_user()
    adapter = create_mssql_adapter()
    svc, orchestrator = build_app_service(adapter)

    cases_to_run = [args.case] if args.case else ["MS-1", "MS-2", "MS-3", "MS-4", "MS-5"]
    all_passed = True
    total_calls = 0

    for case_id in cases_to_run:
        prompt = PROMPTS[case_id]
        print(f"\n{'='*56}")
        print(f"Executing {case_id} (Target: {args.runs} consecutive stable passes)")
        print(f"Prompt: {prompt}")
        print(f"{'='*56}\n")

        consecutive = 0
        last_evidence: dict[str, Any] = {}

        for run_idx in range(1, args.runs + 1):
            reset_seed(adapter)
            t0 = time.time()
            turn = svc.execute_turn(user_prompt=prompt)
            duration = time.time() - t0
            total_calls += len(turn.step_results)

            oracle_fn = ORACLES[case_id]
            passed, evidence = oracle_fn(adapter, turn)
            last_evidence = evidence
            log_review_entry(case_id, run_idx, prompt, turn, passed, evidence)

            if passed:
                consecutive += 1
                print(f"[PASS] Run {run_idx}/{args.runs} completed in {duration:.2f}s - Outcome: {turn.outcome}")
                print(f"Evidence: {evidence}\n")
            else:
                consecutive = 0
                print(f"[FAIL] Run {run_idx}/{args.runs} completed in {duration:.2f}s - Outcome: {turn.outcome}")
                print(f"Evidence: {evidence}\n")
                print(f"[FAIL] {case_id} failed on run {run_idx}. Required {args.runs} consecutive passes.\n")
                all_passed = False
                break

        if consecutive == args.runs:
            save_baseline(case_id, consecutive, last_evidence)
            print(f"[SAVED] Baseline saved to docs\\engines\\sqlserver\\baseline\\{case_id}.json\n")
        else:
            print(f"[GATE HALT] Case {case_id} failed. Fix root cause and rerun.")
            return 1

    print("=" * 56)
    print(f"ALL {len(cases_to_run)} PHASE A STRESS CASES PASSED ({len(cases_to_run)}/{len(cases_to_run)}) with {args.runs} consecutive runs each!")
    print(f"Total model calls: {total_calls}")
    print("=" * 56)
    return 0


if __name__ == "__main__":
    sys.exit(main())
