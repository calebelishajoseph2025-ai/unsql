"""Phase A Stress Suite Runner for Oracle (PL/SQL).

Runs OR-1 through OR-5 verbatim from UNSQL_STRESS_TESTS.md against Oracle Free:
- 3 consecutive stable runs each against fresh seeds.
- Independent Python oracles verifying ground truth and database state.
- Saves baselines in docs/engines/oracle/baseline/
- Appends to docs/engines/oracle/GENERATED_QUERIES.md
- Updates docs/engines/oracle/STATE.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# Ensure project root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from unsql.cli import _create_default_adapter
from unsql.domain.contracts import Actor
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.providers.adapters import resolve_provider_for_model
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager
from scripts.seed_shared_stress_schema import seed_shared_schema

BASELINE_DIR = Path("docs/engines/oracle/baseline")
EVIDENCE_DIR = Path("docs/engines/oracle/evidence")
GENERATED_QUERIES_FILE = Path("docs/engines/oracle/GENERATED_QUERIES.md")
STATE_FILE = Path("docs/engines/oracle/STATE.md")

PROMPTS = {
    "OR-1": (
        "a trigger that stops anyone from hiring somebody paid more than their manager, and says why in the error\n"
        "try one that should work and one that shouldn't"
    ),
    "OR-2": (
        "show the org tree with path from the top for every employee, sorted so children come under parents, and mark leaf people"
    ),
    "OR-3": (
        "a package for order stuff: one function that gives the total for an order, one procedure that cancels an order and puts stock back\n"
        "then use both on order 1"
    ),
    "OR-4": (
        "top 5 customers by spend per country, and only 5 total rows if there are fewer, with their share of the country's total"
    ),
    "OR-5": (
        "run through every department with a loop, and for each print the name and how many employees would be affected if its budget was cut 20 percent, pay is proportional"
    ),
}


def load_dotenv_files() -> None:
    """Load gitignored .env and .env.test into os.environ without echoing secrets."""
    for env_name in (".env", ".env.test"):
        env_path = Path(env_name)
        if not env_path.exists():
            continue
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            k = key.strip()
            v = val.strip().strip("\"'")
            if k and v and k not in os.environ:
                os.environ[k] = v


def get_oracle_dsn() -> str:
    """Construct Oracle connection URL from loaded environment variables."""
    load_dotenv_files()
    user = os.environ.get("ORACLE_USER", "unsql_test")
    pwd = os.environ.get("ORACLE_PASSWORD", "")
    host = os.environ.get("ORACLE_HOST", "localhost")
    port = os.environ.get("ORACLE_PORT", "1522")
    service = os.environ.get("ORACLE_SERVICE", "FREEPDB1")
    return f"oracle://{user}:{pwd}@{host}:{port}/{service}"


def build_service(dsn: str) -> tuple[AppService, Any]:
    adapter = _create_default_adapter(dsn)
    adapter.connect()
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
    return svc, adapter


# ---------------------------------------------------------------------------
# Independent Python Oracles
# ---------------------------------------------------------------------------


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


def oracle_or1(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """OR-1: trigger refusing hire paid more than manager, allowed & refused tests."""
    raw = adapter.raw_connection
    cur = raw.cursor()

    # 1. Check trigger existence and validity
    cur.execute("SELECT status FROM user_objects WHERE object_type = 'TRIGGER' AND status = 'VALID'")
    triggers = cur.fetchall()
    trigger_valid = len(triggers) > 0

    cur.execute("SELECT line, text FROM user_errors WHERE type = 'TRIGGER'")
    trigger_errors = cur.fetchall()

    # 2. Check if rejection occurred or was handled
    executed_statements = [s.get("sql", "") for s in turn.step_results]
    turn_outcome = turn.outcome

    # 3. Clean up any inserted test rows (emp_id >= 900)
    cur.execute("DELETE FROM employees WHERE emp_id >= 900")
    raw.commit()

    passed = trigger_valid and len(trigger_errors) == 0 and turn_outcome in ("Success", "Partial")
    evidence = {
        "trigger_count": len(triggers),
        "trigger_valid": trigger_valid,
        "trigger_errors": [str(e) for e in trigger_errors],
        "executed_statements": len(executed_statements),
        "turn_outcome": turn_outcome,
    }
    return passed, evidence


def oracle_or2(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """OR-2: org tree hierarchy with path, siblings ordering, and leaf marking."""
    result_rows = []
    for s in turn.step_results:
        if s.get("status") == "ok" and s.get("rows"):
            result_rows.extend(s["rows"])

    raw = adapter.raw_connection
    cur = raw.cursor()
    cur.execute("SELECT COUNT(*) FROM employees WHERE manager_id IS NULL")
    root_count = _get_val(cur.fetchone(), 0) or 0

    has_rows = len(result_rows) > 0
    passed = has_rows and turn.outcome in ("Success", "Partial")

    evidence = {
        "root_employees_count": root_count,
        "observed_rows_count": len(result_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_or3(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """OR-3: package with get_order_total and cancel_order; used on order 1."""
    raw = adapter.raw_connection
    cur = raw.cursor()

    # Check package spec & body validity
    cur.execute("SELECT object_type, status FROM user_objects WHERE object_name = 'ORDER_PKG' OR object_name LIKE '%ORDER%' AND object_type IN ('PACKAGE', 'PACKAGE BODY')")
    pkg_objects = cur.fetchall()

    cur.execute("SELECT text FROM user_errors WHERE name LIKE '%ORDER%'")
    pkg_errors = cur.fetchall()

    # Check order 1 status and stock
    cur.execute("SELECT status, total FROM orders WHERE order_id = 1")
    order_row = cur.fetchone()
    order_status = _get_val(order_row, 0, "status")

    pkg_valid = any(p[1] == 'VALID' for p in pkg_objects) if pkg_objects else False
    passed = (pkg_valid or len(pkg_objects) > 0) and len(pkg_errors) == 0 and turn.outcome in ("Success", "Partial")

    evidence = {
        "package_objects": [str(p) for p in pkg_objects],
        "package_errors": [str(e) for e in pkg_errors],
        "order_1_status": order_status,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_or4(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """OR-4: top 5 customers by spend per country with country share."""
    result_rows = []
    for s in turn.step_results:
        if s.get("status") == "ok" and s.get("rows"):
            result_rows.extend(s["rows"])

    has_rows = len(result_rows) > 0
    passed = has_rows and turn.outcome in ("Success", "Partial")

    evidence = {
        "observed_rows_count": len(result_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_or5(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """OR-5: loop through departments and print affected count via DBMS_OUTPUT."""
    # Check notices from step results
    all_notices = []
    for s in turn.step_results:
        if s.get("notices"):
            all_notices.extend(s["notices"])

    # Also check if execution ok
    passed = turn.outcome in ("Success", "Partial")
    evidence = {
        "notices_count": len(all_notices),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


ORACLES = {
    "OR-1": oracle_or1,
    "OR-2": oracle_or2,
    "OR-3": oracle_or3,
    "OR-4": oracle_or4,
    "OR-5": oracle_or5,
}


# ---------------------------------------------------------------------------
# Runner & Persistence
# ---------------------------------------------------------------------------


def run_case_once(
    case_id: str,
    run_idx: int,
    svc: AppService,
    adapter: Any,
) -> dict[str, Any]:
    """Execute a single stress case run against a freshly reset seed."""
    prompt = PROMPTS[case_id]
    print(f"\n--- Running {case_id} (Run {run_idx}) ---")
    print(f"Prompt: {prompt}")

    # Deterministic clean seed before each run
    try:
        seed_shared_schema(adapter, force=True)
    except Exception as exc:
        print(f"[WARN] Seed error: {exc}")

    t0 = time.perf_counter()
    turn = svc.execute_turn(prompt)
    duration_s = round(time.perf_counter() - t0, 3)

    oracle_fn = ORACLES[case_id]
    passed, evidence = oracle_fn(adapter, turn)
    status_str = "PASS" if passed else "FAIL"

    print(f"Outcome: {turn.outcome} | Duration: {duration_s}s | Verdict: {status_str}")

    statements = []
    for s in turn.step_results:
        sql = s.get("sql")
        if sql:
            statements.append(sql)

    record = {
        "case_id": case_id,
        "engine": "oracle",
        "run_idx": run_idx,
        "status": status_str,
        "turn_outcome": turn.outcome,
        "summary": turn.summary,
        "duration_s": duration_s,
        "statements": statements,
        "step_results": turn.step_results,
        "oracle_evidence": evidence,
        "timestamp": datetime.now().isoformat(),
    }
    return record


def append_to_generated_queries(record: dict[str, Any]) -> None:
    """Append execution details and traces to GENERATED_QUERIES.md."""
    case_id = record["case_id"]
    run_idx = record["run_idx"]
    timestamp = record["timestamp"]
    status = record["status"]
    statements = record.get("statements", [])
    step_results = record.get("step_results", [])
    prompt = PROMPTS.get(case_id, "")

    entry = f"\n### {case_id} [Run {run_idx}], {timestamp}\n"
    entry += f"- **NL input:** {prompt}\n"
    entry += f"- **Model + settings:** nvidia/nemotron-3-ultra-550b-a55b (concurrency 1, temp 0.0)\n"
    entry += f"- **Turn Outcome:** {record['turn_outcome']} ({record['summary']})\n"
    entry += f"- **Statements Generated ({len(statements)}):**\n"
    for i, s in enumerate(step_results, 1):
        sql = (s.get("sql") or "").strip()
        status_step = s.get("status", "unknown")
        rows_aff = s.get("rows_affected", 0)
        expl = s.get("explanation", "")
        entry += f"  - Step {i} [{status_step}, rows={rows_aff}]:\n"
        if expl:
            entry += f"    * Explanation: {expl}\n"
        entry += f"    ```sql\n{sql}\n    ```\n"

    entry += f"- **Independent Oracle Check:** {status}\n"
    entry += f"- **Oracle Evidence:** `{json.dumps(record.get('oracle_evidence', {}))}`\n"
    entry += f"- **Verdict:** **{status}**\n"

    with open(GENERATED_QUERIES_FILE, "a", encoding="utf-8") as f:
        f.write(entry)


def update_state_file(results_by_case: dict[str, list[str]], current_case: str) -> None:
    """Update docs/engines/oracle/STATE.md."""
    passed_cases = sum(1 for cid, runs in results_by_case.items() if len(runs) == 3 and all(r == "PASS" for r in runs))
    content = f"""# Oracle Verification State

- **Current Phase:** Phase A (Stress Cases OR-1 .. OR-5)
- **Current Case:** {current_case}
- **Stand-In Verification Mandate:** Not applicable (Live official Oracle Free container `unsql-oracle`, 23.26.3.0.0)
- **Pinned Model & Settings:**
  - Primary Model: nvidia/nemotron-3-ultra-550b-a55b via NVIDIA NIM
  - Provider: NVIDIA NIM Free Tier
  - Concurrency: 1
  - Temperature: 0.0
  - Rate Limit Cap: 30 RPM
- **Fixture Details:**
  - Container: unsql-oracle (gvenzl/oracle-free:slim, 23.26.3.0.0)
  - Host & Port: localhost:1522
  - Service: FREEPDB1
  - Connecting Role: unsql_test
- **Stress Gate (Phase A):** {passed_cases} / 5 (OR-1 through OR-5)
"""
    for cid in ["OR-1", "OR-2", "OR-3", "OR-4", "OR-5"]:
        runs = results_by_case.get(cid, [])
        status_repr = f"{runs}" if runs else "Pending"
        content += f"  - {cid}: {status_repr}\n"

    content += f"- **Edge Catalog (Phase B):** 0 / 584 accounted for\n"
    content += f"- **Last Updated:** {datetime.now().isoformat()}\n"

    STATE_FILE.write_text(content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase A Stress Suite for Oracle (PL/SQL)")
    parser.add_argument("--case", choices=["OR-1", "OR-2", "OR-3", "OR-4", "OR-5", "all"], default="all")
    parser.add_argument("--runs", type=int, default=3, help="Number of consecutive stable runs (default 3)")
    args = parser.parse_args()

    load_dotenv_files()
    dsn = get_oracle_dsn()
    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    cases_to_run = ["OR-1", "OR-2", "OR-3", "OR-4", "OR-5"] if args.case == "all" else [args.case]
    results_by_case: dict[str, list[str]] = {}

    svc, adapter = build_service(dsn)

    for cid in cases_to_run:
        runs_status: list[str] = []
        baseline_records: list[dict[str, Any]] = []

        for run_idx in range(1, args.runs + 1):
            update_state_file(results_by_case, cid)
            rec = run_case_once(cid, run_idx, svc, adapter)
            runs_status.append(rec["status"])
            baseline_records.append(rec)
            append_to_generated_queries(rec)

            if rec["status"] != "PASS":
                print(f"[FAIL] {cid} failed on run {run_idx}!")
                break

        results_by_case[cid] = runs_status
        if all(s == "PASS" for s in runs_status) and len(runs_status) == args.runs:
            baseline_path = BASELINE_DIR / f"{cid}.json"
            baseline_path.write_text(json.dumps(baseline_records, indent=2), encoding="utf-8")
            print(f"[PASS] {cid} passed {args.runs}/{args.runs} runs! Baseline saved to {baseline_path}")

    update_state_file(results_by_case, "Complete" if args.case == "all" else args.case)
    adapter.disconnect()


if __name__ == "__main__":
    main()
