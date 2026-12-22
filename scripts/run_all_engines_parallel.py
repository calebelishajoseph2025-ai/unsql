"""UNSQL — Batch 1 Five-Engine Concurrent Parallel Verification Orchestrator.

Governing Protocol:
- Batch 1: 5 concurrent engines (SQLite, PostgreSQL, MySQL, MariaDB, Oracle).
- Strict 1-Key-Per-Engine Pinning:
  * SQLite     -> NVIDIA_API_KEY_1
  * PostgreSQL -> NVIDIA_API_KEY_2
  * MySQL      -> NVIDIA_API_KEY_3
  * MariaDB    -> NVIDIA_API_KEY_4
  * Oracle     -> NVIDIA_API_KEY_5
- Model: nvidia/nemotron-3.5-lightning-30b-a3b (4096 tokens, 300s timeout)
- 1,162 scheduled cases per engine (1,062 shared Make-or-Break + 100 native)
- Total Batch 1 cases: 5,810
- All 5 engines start from case 1 (MB-0001)
- Real Windows ConPTY Go TUI, real IPC, real database execution
- Stops upon Batch 1 completion and requests authorization before starting Batch 2.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = ROOT / "CASES" / "evidence"
CENTRAL_LEDGER_FILE = EVIDENCE_DIR / "central_campaign_ledger.json"

BATCH_1_ENGINES = [
    ("sqlite", 1, ""),        # SQLite starts from MB-0001 with clean scratch databases
    ("postgresql", 2, ""),    # PostgreSQL starts from MB-0001
    ("mysql", 3, ""),         # MySQL starts from MB-0001
    ("mariadb", 4, ""),       # MariaDB starts from MB-0001
    ("oracle", 5, ""),        # Oracle starts from MB-0001
]


def load_engine_progress(engine: str) -> dict[str, Any]:
    prog_file = EVIDENCE_DIR / engine / "progress.json"
    if prog_file.is_file():
        try:
            return json.loads(prog_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "engine": engine,
        "state": "PENDING",
        "current_scheduled_case": "N/A",
        "scheduled_cases_completed": 0,
        "passed_cases": 0,
        "failed_cases": 0,
    }


def update_central_ledger(
    workers: dict[str, subprocess.Popen],
    configs: list[tuple[str, int, str]],
) -> None:
    if not CENTRAL_LEDGER_FILE.is_file():
        return

    try:
        data = json.loads(CENTRAL_LEDGER_FILE.read_text(encoding="utf-8"))
    except Exception:
        return

    total_completed = 0
    total_passed = 0
    total_failed = 0
    total_inferences = 0
    worker_states: dict[str, Any] = {}

    for eng, key_idx, _ in configs:
        proc = workers.get(eng)
        is_running = proc.poll() is None if proc else False
        prog = load_engine_progress(eng)

        state = prog.get("state", "UNKNOWN")
        if not is_running and proc:
            state = f"EXIT({proc.returncode})"

        done = prog.get("scheduled_cases_completed", 0)
        passed = prog.get("passed_cases", 0)
        failed = prog.get("failed_cases", 0)
        inferences = prog.get("total_live_inference_attempts", 0)
        curr = prog.get("current_scheduled_case", "N/A")

        total_completed += done
        total_passed += passed
        total_failed += failed
        total_inferences += inferences

        worker_states[eng] = {
            "key": f"NVIDIA_API_KEY_{key_idx}",
            "pid": proc.pid if proc else None,
            "running": is_running,
            "state": state,
            "completed": done,
            "passed": passed,
            "failed": failed,
            "current_case": curr,
        }

    data["global_scheduled_cases_completed"] = total_completed
    data["global_passed_cases"] = total_passed
    data["global_failed_cases"] = total_failed
    data["global_actual_inference_requests"] = total_inferences
    data["active_workers"] = worker_states
    data["last_updated"] = datetime.now(UTC).isoformat()

    CENTRAL_LEDGER_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def generate_batch_1_report(configs: list[tuple[str, int, str]]) -> Path:
    report_file = EVIDENCE_DIR / "BATCH_1_AGGREGATE_REPORT.md"
    lines = [
        "# UNSQL Batch 1 — Five-Engine Verification Aggregate Report",
        "",
        f"- Date: `{datetime.now(UTC).isoformat()}`",
        "- Model: `nvidia/nemotron-3.5-lightning-30b-a3b`",
        "- Completion Token Budget: `4096`",
        "- Provider Timeout: `300s`",
        "- Target Engines: `SQLite`, `PostgreSQL`, `MySQL`, `MariaDB`, `Oracle`",
        "- Total Scheduled Cases: `5,810` (1,162 per engine)",
        "",
        "## Per-Engine Results Summary",
        "",
        "| Engine | Dedicated Key | Version | Scheduled | Completed | Passed | Failed | Blocked | State |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    total_sched = 0
    total_done = 0
    total_passed = 0
    total_failed = 0

    for eng, key_idx, _ in configs:
        prog = load_engine_progress(eng)
        sched = prog.get("scheduled_cases_total", 1162)
        done = prog.get("scheduled_cases_completed", 0)
        passed = prog.get("passed_cases", 0)
        failed = prog.get("failed_cases", 0)
        blocked = prog.get("blocked_cases", 0)
        state = prog.get("state", "UNKNOWN")
        version = prog.get("version", "N/A")

        total_sched += sched
        total_done += done
        total_passed += passed
        total_failed += failed

        lines.append(
            f"| **{eng.upper()}** | `NVIDIA_API_KEY_{key_idx}` | `{version}` | {sched} | {done} | {passed} | {failed} | {blocked} | `{state}` |"
        )

    lines.extend([
        "",
        f"**Batch 1 Aggregate:** Completed: `{total_done} / {total_sched}`, Passed: `{total_passed}`, Failed: `{total_failed}`.",
        "",
        "## Next Actions",
        "",
        "Per contract instructions, Batch 2 (SQL Server, IBM Db2, Microsoft Access, Snowflake, Amazon Aurora) ",
        "requires explicit owner authorization before launching.",
        "",
    ])

    report_file.write_text("\n".join(lines), encoding="utf-8")
    return report_file


def main() -> int:
    parser = argparse.ArgumentParser(description="UNSQL 5-Engine Concurrent Live Verification Orchestrator")
    parser.add_argument("--engines", nargs="*", default=[e[0] for e in BATCH_1_ENGINES], help="Engines to run concurrently")
    parser.add_argument("--poll-interval", type=int, default=10, help="Status polling interval in seconds")
    parser.add_argument("--max-cases", type=int, default=1162, help="Max cases per engine")
    args = parser.parse_args()

    active_configs = [e for e in BATCH_1_ENGINES if e[0] in args.engines]
    print(f"\n================================================================================")
    print(f"  UNSQL BATCH 1 — FIVE-ENGINE CONCURRENT VERIFICATION ORCHESTRATOR")
    print(f"================================================================================")
    print(f"Model: nvidia/nemotron-3.5-lightning-30b-a3b | max_tokens: 4096 | timeout: 300s")
    print(f"Active Engines ({len(active_configs)}): {', '.join(e[0].upper() for e in active_configs)}")
    print(f"Key Pinning: Exactly 1 dedicated NVIDIA API key per active engine.")
    print(f"Queue Isolation (Rule 21): Engine failures isolate only the affected queue.")
    print(f"Healthy engines run continuously and uninterrupted.")
    print(f"================================================================================\n")

    workers: dict[str, subprocess.Popen] = {}
    log_handles: dict[str, Any] = {}

    for eng, key_idx, retest_case in active_configs:
        ev_dir = EVIDENCE_DIR / eng
        ev_dir.mkdir(parents=True, exist_ok=True)
        logs_dir = ev_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        worker_log = logs_dir / "worker.log"
        f = worker_log.open("a", encoding="utf-8", buffering=1)
        log_handles[eng] = f

        cmd = [
            sys.executable,
            str(ROOT / "scripts" / "run_engine_campaign.py"),
            "--engine", eng,
            "--key-index", str(key_idx),
            "--max-cases", str(args.max_cases),
        ]
        if retest_case:
            cmd.extend(["--retest-case", retest_case])

        print(f"Spawning worker for {eng.upper()} (Pinned Key #{key_idx}) -> logging to {worker_log}")
        proc = subprocess.Popen(
            cmd,
            stdout=f,
            stderr=subprocess.STDOUT,
            cwd=str(ROOT),
            text=True,
        )
        workers[eng] = proc
        time.sleep(1.0)  # Stagger initial launches slightly to avoid initial lock contention

    print(f"\nAll {len(workers)} engine workers launched concurrently. Monitoring Batch 1...\n")

    failed_workers: dict[str, int] = {}
    reported_failures: set[str] = set()
    try:
        while True:
            all_done = True
            print(f"\n--- [BATCH 1 FIVE-ENGINE STATUS] {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S UTC')} ---")
            print(f"{'Engine':<14} | {'Key':<5} | {'PID':<6} | {'State':<10} | {'Done':<5} | {'Pass':<5} | {'Fail':<5} | {'Current Case':<12}")
            print(f"{'-'*14}-+-{'-'*5}-+-{'-'*6}-+-{'-'*10}-+-{'-'*5}-+-{'-'*5}-+-{'-'*5}-+-{'-'*12}")

            for eng, key_idx, _ in active_configs:
                proc = workers.get(eng)
                is_running = proc.poll() is None if proc else False
                if is_running:
                    all_done = False

                prog = load_engine_progress(eng)
                state = prog.get("state", "UNKNOWN")
                if not is_running and proc:
                    state = f"EXIT({proc.returncode})"
                    if proc.returncode != 0:
                        failed_workers[eng] = proc.returncode
                        if eng not in reported_failures:
                            reported_failures.add(eng)
                            print(f"\n[RULE 21 QUEUE ISOLATION] Engine {eng.upper()} queue halted on failure (exit code {proc.returncode}). Healthy engines continue uninterrupted.", flush=True)

                done_cnt = prog.get("scheduled_cases_completed", 0)
                pass_cnt = prog.get("passed_cases", 0)
                fail_cnt = prog.get("failed_cases", 0)
                curr_case = prog.get("current_scheduled_case", "N/A")

                print(f"{eng:<14} | #{key_idx:<4} | {proc.pid if proc else '-':<6} | {state:<10} | {done_cnt:<5} | {pass_cnt:<5} | {fail_cnt:<5} | {curr_case:<12}")

            update_central_ledger(workers, active_configs)

            if all_done:
                print("\nAll active Batch 1 engine workers have finished their scheduled queue runs.")
                break

            time.sleep(args.poll_interval)
    finally:
        for f in log_handles.values():
            try:
                f.close()
            except Exception:
                pass

    rep = generate_batch_1_report(active_configs)
    print(f"\nBatch 1 Aggregate Report generated: {rep}")
    if failed_workers:
        print(f"\nBATCH 1 STATUS: {len(failed_workers)} engine queue(s) halted on failure: {', '.join(failed_workers.keys()).upper()}. Other engines progressed.")
        return 1
    print("\nBATCH 1 COMPLETE. HALTING FOR OWNER AUTHORIZATION BEFORE BATCH 2.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
