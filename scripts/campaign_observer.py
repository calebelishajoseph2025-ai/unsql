"""UNSQL Campaign Observer and Windows Toast Notifier.

Monitors Batch 1 and Batch 2 verification campaigns:
- Sends Windows Toast Notifications for every 50 tests an engine passes (50, 100, 150...).
- Alerts immediately if an engine breaks down / fails.
- Alerts when a broken engine is repaired and verified.
- Alerts when the 5-engine parallel execution is resumed.
- Alerts when an engine completes its entire test suite (1,162 cases).
- Safeguards against solo runaway execution.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = ROOT / "CASES" / "evidence"
OBSERVER_STATE_FILE = EVIDENCE_DIR / ".observer_state.json"
CENTRAL_LEDGER_FILE = EVIDENCE_DIR / "central_campaign_ledger.json"

ENGINES = [
    "sqlite",
    "postgresql",
    "mysql",
    "mariadb",
    "oracle",
    "sql-server",
    "db2",
    "access",
    "snowflake",
    "aurora",
]


def send_windows_toast(title: str, message: str, level: str = "info") -> None:
    try:
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "notify.py"),
                "--title", title,
                "--message", message,
                "--level", level,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except Exception as e:
        print(f"Failed to send toast: {e}", file=sys.stderr)


def load_observer_state() -> dict[str, Any]:
    if OBSERVER_STATE_FILE.is_file():
        try:
            return json.loads(OBSERVER_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "engine_milestones": {},      # engine -> last announced milestone (multiple of 50)
        "engine_states": {},          # engine -> last known state ("READY", "RUNNING", "FAILED", etc.)
        "engine_failures_seen": {},   # engine -> list of failure case_ids already notified
        "engine_fixes_count": {},     # engine -> count of fixes already notified
        "engine_completed_notified": {}, # engine -> bool
        "parallel_active_notified": False,
    }


def save_observer_state(state: dict[str, Any]) -> None:
    OBSERVER_STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def check_and_notify() -> None:
    state = load_observer_state()

    # 1. Inspect all engines
    active_running_engines: list[str] = []

    for eng in ENGINES:
        prog_file = EVIDENCE_DIR / eng / "progress.json"
        if not prog_file.is_file():
            continue

        try:
            prog = json.loads(prog_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        current_state = prog.get("state", "UNKNOWN")
        passed = prog.get("passed_cases", 0)
        completed = prog.get("scheduled_cases_completed", 0)
        total = prog.get("scheduled_cases_total", 1162)
        curr_case = prog.get("current_scheduled_case", "N/A")

        if current_state == "RUNNING":
            active_running_engines.append(eng)

        # A. Check 50-test milestones
        last_ms = state["engine_milestones"].get(eng, 0)
        current_ms = (passed // 50) * 50
        if current_ms > last_ms and current_ms > 0:
            send_windows_toast(
                title=f"UNSQL: {eng.upper()} Passed {current_ms} Tests!",
                message=f"{eng.upper()} has qualified {passed} / {total} cases. Currently on {curr_case}.",
                level="info",
            )
            state["engine_milestones"][eng] = current_ms

        # B. Check engine failure / breakdown
        prev_state = state["engine_states"].get(eng, "UNKNOWN")
        if current_state == "FAILED" and prev_state != "FAILED":
            fail_state = prog.get("current_failure_state") or {}
            fail_id = fail_state.get("case_id", curr_case)
            fail_err = fail_state.get("error", "Unknown error")
            fail_err_short = fail_err[:120] if fail_err else "Check failure report"
            send_windows_toast(
                title=f"UNSQL: {eng.upper()} Breakdown at {fail_id}!",
                message=f"Queue halted for diagnosis: {fail_err_short}",
                level="error",
            )

        # Also inspect failures directory
        failures_dir = EVIDENCE_DIR / eng / "failures"
        if failures_dir.is_dir():
            seen_failures = set(state["engine_failures_seen"].get(eng, []))
            for fpath in failures_dir.glob("*.json"):
                cid = fpath.stem
                if cid not in seen_failures:
                    seen_failures.add(cid)
                    try:
                        fdata = json.loads(fpath.read_text(encoding="utf-8"))
                        err_snippet = fdata.get("error", "")[:120]
                        send_windows_toast(
                            title=f"UNSQL: {eng.upper()} Breakdown at {cid}!",
                            message=f"{fdata.get('category', '')}: {err_snippet}",
                            level="error",
                        )
                    except Exception:
                        pass
            state["engine_failures_seen"][eng] = list(seen_failures)

        # C. Check engine repairs
        fixes = prog.get("fixes_applied", [])
        last_fixes_count = state["engine_fixes_count"].get(eng, 0)
        if len(fixes) > last_fixes_count:
            new_fix = fixes[-1]
            fix_id = new_fix.get("case_id", "Unknown")
            fix_desc = new_fix.get("root_cause", "Defect repaired")[:120]
            send_windows_toast(
                title=f"UNSQL: {eng.upper()} Repaired ({fix_id})",
                message=f"Fix verified & regressions passed: {fix_desc}",
                level="info",
            )
            state["engine_fixes_count"][eng] = len(fixes)

        # D. Check full suite completion
        if completed >= total and not state["engine_completed_notified"].get(eng, False):
            send_windows_toast(
                title=f"UNSQL: {eng.upper()} SUITE COMPLETE!",
                message=f"All {total} scheduled cases finished! Passed: {passed}, Failed: {prog.get('failed_cases', 0)}.",
                level="info",
            )
            state["engine_completed_notified"][eng] = True

        state["engine_states"][eng] = current_state

    # 2. Check parallel vs solo status
    if len(active_running_engines) >= 3:
        if not state.get("parallel_active_notified", False):
            names = ", ".join(e.upper() for e in active_running_engines)
            send_windows_toast(
                title="UNSQL: Parallel Execution Active",
                message=f"Concurrent verification running across {len(active_running_engines)} engines: {names}",
                level="info",
            )
            state["parallel_active_notified"] = True
    elif len(active_running_engines) == 0:
        state["parallel_active_notified"] = False

    save_observer_state(state)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="Run continuously in polling watch mode")
    parser.add_argument("--interval", type=int, default=15, help="Poll interval in seconds")
    args = parser.parse_args()

    if args.watch:
        print(f"Starting campaign observer watch (interval {args.interval}s)...")
        try:
            while True:
                check_and_notify()
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print("Observer stopped.")
    else:
        check_and_notify()
    return 0


if __name__ == "__main__":
    sys.exit(main())
