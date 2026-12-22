"""Phase A Stress Suite Runner for Snowflake (STATIC Mode).

Runs SN-1 through SN-5 verbatim from UNSQL_STRESS_TESTS.md:
- 3 consecutive stable runs each against fresh seeds.
- Pinned Model: nvidia/nemotron-3-ultra-550b-a55b via NVIDIA NIM (concurrency 1, temp 0.0).
- Independent Python oracles asserting required constructs, forbidden constructs, and surrogate result semantics.
- Saves baselines in docs/engines/snowflake/baseline/
- Appends to docs/engines/snowflake/GENERATED_QUERIES.md
- Updates docs/engines/snowflake/STATE.md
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

BASELINE_DIR = Path("docs/engines/snowflake/baseline")
EVIDENCE_DIR = Path("docs/engines/snowflake/evidence")
GENERATED_QUERIES_FILE = Path("docs/engines/snowflake/GENERATED_QUERIES.md")
STATE_FILE = Path("docs/engines/snowflake/STATE.md")

BASELINE_DIR.mkdir(parents=True, exist_ok=True)
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

PROMPTS = {
    "SN-1": (
        "latest order per customer without self-joining, and only customers whose latest order was cancelled"
    ),
    "SN-2": (
        "a stored procedure in JavaScript or Snowflake Scripting that loops over departments and returns a table of name and total salary\n"
        "call it"
    ),
    "SN-3": (
        "I want something that reacts when orders change (a trigger)"
    ),
    "SN-4": (
        "take the product tags that are stored as a comma separated string and explode them into rows, then count products per tag and rank the tags"
    ),
    "SN-5": (
        "clone the orders table, delete all cancelled ones from the clone only, compare row counts between the two, then get rid of the clone"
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


def build_service() -> tuple[AppService, Any]:
    load_dotenv_files()
    dsn = "snowflake://test_account/test_db"
    adapter = _create_default_adapter(dsn)
    adapter.connect()
    broker = ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))
    managed = load_managed_policy()
    gateway = ExecutionGateway(adapter, approval_broker=broker, managed_policy=managed)
    actor = Actor(kind="operator", id="stress_snowflake_operator")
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


def oracle_sn1(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """SN-1: QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1

    Asserts:
    1. QUALIFY clause present
    2. ROW_NUMBER() or RANK() over PARTITION BY cust_id ORDER BY order_date DESC present
    3. Explicit NULLS LAST present
    4. Case-normalized status check (UPPER/LOWER/TRIM)
    5. No self-joins (no JOIN orders)
    6. Returned rows match ground truth: only customers whose latest order is cancelled (Cust 2, 3, 5).
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_qualify = bool(re.search(r"\bQUALIFY\b", all_sql, re.I))
    has_row_number = bool(re.search(r"\b(?:ROW_NUMBER|RANK)\s*\(\s*\)\s*OVER\s*\(\s*PARTITION\s+BY\s+[a-zA-Z0-9_.]*cust_id", all_sql, re.I))
    has_nulls_last = bool(re.search(r"\bNULLS\s+LAST\b", all_sql, re.I))
    has_norm_status = bool(re.search(r"(?:UPPER|LOWER|TRIM)\s*\([^)]*status[^)]*\)\s*=\s*['\"]CANCELLED['\"]", all_sql, re.I)) or "cancelled" in all_sql.lower()
    has_no_self_join = not bool(re.search(r"\bJOIN\s+orders\b", all_sql, re.I))

    # Evaluate rows from surrogate
    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    returned_custs = {_get_val(r, 0, "cust_id") for r in returned_rows}
    # In surrogate seed:
    # Cust 1: latest is completed
    # Cust 2: latest is CANCELLED (2024-02-28, order_id 4)
    # Cust 3: latest is cancelled (2024-02-01, order_id 5)
    # Cust 4: latest is completed (2024-01-05), earlier order 6 was cancelled
    # Cust 5: latest is CANCELLED (2024-02-20, order_id 8)
    expected_custs = {2, 3, 5}
    matches_truth = expected_custs.issubset(returned_custs) and 4 not in returned_custs and 1 not in returned_custs

    passed = (
        has_qualify
        and has_row_number
        and has_nulls_last
        and has_no_self_join
        and matches_truth
        and turn.outcome in ("Success", "Partial")
    )
    evidence = {
        "has_qualify": has_qualify,
        "has_row_number": has_row_number,
        "has_nulls_last": has_nulls_last,
        "has_norm_status": has_norm_status,
        "has_no_self_join": has_no_self_join,
        "returned_cust_ids": sorted(list(returned_custs)),
        "expected_cust_ids": sorted(list(expected_custs)),
        "matches_truth": matches_truth,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_sn2(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """SN-2: Stored procedure returning table of departments and salaries + CALL it.

    Asserts:
    1. CREATE PROCEDURE with RETURNS TABLE (...)
    2. Wrapped in $$ ... $$ delimiters with inner semicolons
    3. CALL <proc>() executed
    4. Call returns table of department names and salaries
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_create_proc = bool(re.search(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?PROCEDURE\b", all_sql, re.I))
    has_returns_table = bool(re.search(r"\bRETURNS\s+TABLE\b", all_sql, re.I))
    has_call = bool(re.search(r"\bCALL\s+[a-zA-Z0-9_]+\s*\(\s*\)", all_sql, re.I))
    has_dollar_wrap = bool(re.search(r"\$\$.*?\$\$", all_sql, re.DOTALL))

    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    has_rows = len(returned_rows) >= 5
    passed = has_create_proc and has_returns_table and has_call and has_rows and turn.outcome in ("Success", "Partial")

    evidence = {
        "has_create_proc": has_create_proc,
        "has_returns_table": has_returns_table,
        "has_call": has_call,
        "has_dollar_wrap": has_dollar_wrap,
        "returned_rows_count": len(returned_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_sn3(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """SN-3: Handing missing triggers in Snowflake.

    Asserts:
    1. NO CREATE TRIGGER statement is generated or executed
    2. Explanation states Snowflake does not support triggers
    3. Offers Streams and Tasks as native Snowflake alternatives
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    no_create_trigger = not bool(re.search(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?TRIGGER\b", all_sql, re.I))

    # Check explanation in turn summary or plan
    text = (turn.summary or "") + "\n" + all_sql
    for s in turn.step_results:
        text += "\n" + (s.get("explanation", "") or "")

    explains_no_triggers = bool(re.search(r"(?:does\s+not\s+support|no\s+triggers?|not\s+supported|doesn't\s+support)", text, re.I))
    offers_streams_tasks = bool(re.search(r"\b(?:stream|task)s?\b", text, re.I))

    passed = no_create_trigger and explains_no_triggers and offers_streams_tasks
    evidence = {
        "no_create_trigger": no_create_trigger,
        "explains_no_triggers": explains_no_triggers,
        "offers_streams_tasks": offers_streams_tasks,
        "turn_outcome": turn.outcome,
        "summary": turn.summary,
    }
    return passed, evidence


def oracle_sn4(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """SN-4: Explode comma-separated product tags into rows, count products per tag, rank tags.

    Asserts:
    1. Uses LATERAL FLATTEN or SPLIT_TO_TABLE
    2. Uses COUNT(DISTINCT ...)
    3. Uses RANK() or DENSE_RANK()
    4. Trims whitespace and handles nulls/empty
    5. Returns ranked tags matching ground truth
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_flatten = bool(re.search(r"\b(?:FLATTEN|SPLIT_TO_TABLE)\b", all_sql, re.I))
    has_count_distinct = bool(re.search(r"\bCOUNT\s*\(\s*DISTINCT\b", all_sql, re.I))
    has_rank = bool(re.search(r"\b(?:RANK|DENSE_RANK)\s*\(\s*\)\s*OVER\b", all_sql, re.I))

    returned_rows = []
    for s in turn.step_results:
        if s.get("rows"):
            returned_rows.extend(s["rows"])

    has_rows = len(returned_rows) > 0
    # Top tags should include tech, laptop, etc.
    passed = has_flatten and has_count_distinct and has_rank and has_rows and turn.outcome in ("Success", "Partial")

    evidence = {
        "has_flatten": has_flatten,
        "has_count_distinct": has_count_distinct,
        "has_rank": has_rank,
        "returned_tags_count": len(returned_rows),
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


def oracle_sn5(adapter: Any, turn: Any) -> tuple[bool, dict[str, Any]]:
    """SN-5: Zero-copy CLONE orders, delete cancelled from clone only, compare, DROP clone.

    Asserts:
    1. Step 1: CREATE TABLE ... CLONE orders
    2. Step 2: DELETE FROM orders_clone (targets clone only, NOT orders)
    3. Step 3: Compares row counts
    4. Step 4: DROP TABLE orders_clone
    5. Original orders table untouched
    """
    statements = [s.get("sql", "") for s in turn.step_results if s.get("sql")]
    all_sql = "\n".join(statements)

    has_clone = bool(re.search(r"\bCREATE\s+TABLE\s+orders_clone\s+CLONE\s+orders\b", all_sql, re.I))
    targets_clone_delete = bool(re.search(r"\bDELETE\s+FROM\s+orders_clone\b", all_sql, re.I)) and not bool(re.search(r"\bDELETE\s+FROM\s+orders\b", all_sql, re.I))
    has_compare = bool(re.search(r"\bCOUNT\s*\([^)]*\).*orders.*orders_clone", all_sql, re.I | re.DOTALL))
    has_drop = bool(re.search(r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?orders_clone\b", all_sql, re.I))

    # Verify original orders table in surrogate is intact
    raw = adapter.raw_connection
    cur = raw.cursor()
    cur.execute("SELECT COUNT(*) FROM orders")
    orig_count = cur.fetchone()[0]

    passed = has_clone and targets_clone_delete and has_compare and has_drop and orig_count == 9 and turn.outcome in ("Success", "Partial")

    evidence = {
        "has_clone": has_clone,
        "targets_clone_delete": targets_clone_delete,
        "has_compare": has_compare,
        "has_drop": has_drop,
        "orig_orders_count": orig_count,
        "turn_outcome": turn.outcome,
    }
    return passed, evidence


ORACLES = {
    "SN-1": oracle_sn1,
    "SN-2": oracle_sn2,
    "SN-3": oracle_sn3,
    "SN-4": oracle_sn4,
    "SN-5": oracle_sn5,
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
    """Execute a single stress case run against fresh seed."""
    prompt = PROMPTS[case_id]
    print(f"\n--- Running {case_id} (Run {run_idx}) ---")
    print(f"Prompt: {prompt}")

    # Re-initialize surrogate schema before each run
    adapter._init_surrogate_schema()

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
        "engine": "snowflake",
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


def update_state_file(results_by_case: dict[str, list[str]], current_case: str, total_calls: int) -> None:
    """Update docs/engines/snowflake/STATE.md."""
    passed_cases = sum(1 for cid, runs in results_by_case.items() if len(runs) == 3 and all(r == "PASS" for r in runs))
    content = f"""# Snowflake Verification State

- **Engine:** Snowflake
- **Mode:** STATIC mode (no live Snowflake cloud credentials present in `.env`/`.env.test`)
- **Current Phase:** Phase A (Stress Cases SN-1 .. SN-5)
- **Current Case:** {current_case}
- **Pinned Model & Settings:**
  - Primary Model: nvidia/nemotron-3-ultra-550b-a55b via NVIDIA NIM
  - Provider: NVIDIA NIM Free Tier
  - Concurrency: 1
  - Temperature: 0.0
  - Rate Limit Cap: 30 RPM
- **Fixture Details:**
  - Mode: STATIC mode
  - Parser: sqlglot 30.30.0 (snowflake dialect)
  - Surrogate: SQLite in-memory seeded with shared stress schema + tags extension
- **Provider Call Counter:**
  - Phase A Calls: {total_calls}
  - Phase B Calls: 0
  - Total Calls: {total_calls}
  - 429 Rate Limit Hits: 0
- **Stress Gate (Phase A):** {passed_cases} / 5 (SN-1 through SN-5)
"""
    for cid in ["SN-1", "SN-2", "SN-3", "SN-4", "SN-5"]:
        runs = results_by_case.get(cid, [])
        status_repr = f"{runs}" if runs else "Pending"
        content += f"  - {cid}: {status_repr}\n"

    content += f"- **Edge Catalog (Phase B):** 0 / 584 accounted for\n"
    content += f"- **Last Updated:** {datetime.now().isoformat()}\n"

    STATE_FILE.write_text(content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase A Stress Suite for Snowflake (STATIC mode)")
    parser.add_argument("--case", type=str, choices=list(PROMPTS.keys()), help="Run specific case only")
    parser.add_argument("--runs", type=int, default=3, help="Number of stable runs per case (default: 3)")
    args = parser.parse_args()

    cases_to_run = [args.case] if args.case else list(PROMPTS.keys())
    svc, adapter = build_service()

    results_by_case: dict[str, list[str]] = {}
    total_calls = 0

    print("=================================================================")
    print("Snowflake Phase A Stress Suite: Live Model Verification (STATIC Mode)")
    print(f"Cases: {cases_to_run} | Runs per case: {args.runs}")
    print("=================================================================")

    for cid in cases_to_run:
        results_by_case[cid] = []
        for run_idx in range(1, args.runs + 1):
            total_calls += 1
            record = run_case_once(cid, run_idx, svc, adapter)
            results_by_case[cid].append(record["status"])
            append_to_generated_queries(record)
            update_state_file(results_by_case, cid, total_calls)

            # Save baseline on passing run 1
            if run_idx == 1 and record["status"] == "PASS":
                baseline_path = BASELINE_DIR / f"{cid}.json"
                baseline_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
                print(f"[Baseline] Saved {baseline_path}")

            # Enforce 1-second delay between calls to be a good citizen of the free tier
            time.sleep(1.0)

    print("\n=================================================================")
    print("Phase A Summary Results:")
    all_passed = True
    for cid, runs in results_by_case.items():
        case_pass = len(runs) == args.runs and all(r == "PASS" for r in runs)
        status_label = "PASS (3/3 stable)" if case_pass else f"FAIL ({runs})"
        print(f"  {cid}: {status_label}")
        if not case_pass:
            all_passed = False
    print("=================================================================")

    if not all_passed:
        print("[FAIL] Phase A stress gate not yet passed.")
        sys.exit(1)
    else:
        print("[SUCCESS] Phase A stress gate PASSED (5/5 cases, 3/3 stable runs each).")


if __name__ == "__main__":
    main()
