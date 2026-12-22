"""UNSQL Master Campaign Fresh Reset Script.

Executes Phase 1 of the UNSQL Five-Engine Concurrent Live Verification Protocol:
1. Safely removes all previous campaign progress, evidence, runtime state, and databases.
2. Completely purges SQLite's previous campaign database collection (db1.sqlite, db2.sqlite, db3.sqlite, WAL, SHM, journals).
3. Re-initializes clean scratch directories for SQLite (scratch/sqlite/).
4. Initializes clean progress.json, NVIDIA_QUERIES.md, regression_map.json, failures/, logs/, reports/, screenshots/ for all 10 engines.
5. Generates a fresh global campaign ID: e.g. unsql-campaign-20261119-001.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "CASES"
EVIDENCE_DIR = CASES_DIR / "evidence"

CAMPAIGN_ID = f"unsql-live-campaign-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"

ENGINES = [
    ("sqlite", 1, "3.53.1", "sqlite.md", "SL"),
    ("postgresql", 2, "16.8-alpine", "postgresql.md", "PG"),
    ("mysql", 3, "8.4.4", "mysql.md", "MY"),
    ("mariadb", 4, "11.4.5", "mariadb.md", "MA"),
    ("oracle", 5, "23ai Free", "oracle.md", "OR"),
    ("sql-server", 1, "2022-latest", "sql-server.md", "MS"),
    ("db2", 2, "11.5.9.0", "db2.md", "DB"),
    ("access", 3, "64-bit ACE ODBC", "access.md", "AC"),
    ("snowflake", 4, "Cloud Warehouse", "snowflake.md", "SN"),
    ("aurora", 5, "PostgreSQL-Compatible", "aurora.md", "AU"),
]


def purge_sqlite_campaign_dbs() -> list[str]:
    purged: list[str] = []
    scratch_sqlite = ROOT / "scratch" / "sqlite"
    if scratch_sqlite.is_dir():
        for p in list(scratch_sqlite.iterdir()):
            try:
                if p.is_file():
                    p.unlink()
                    purged.append(str(p))
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                    purged.append(str(p))
            except Exception as e:
                print(f"Warning: could not delete {p}: {e}")
    scratch_sqlite.mkdir(parents=True, exist_ok=True)

    # Check for temporary sqlite files in scratch
    scratch_dir = ROOT / "scratch"
    for p in scratch_dir.glob("test*.db*"):
        try:
            p.unlink()
            purged.append(str(p))
        except Exception:
            pass
    for p in scratch_dir.glob("*.sqlite*"):
        try:
            p.unlink()
            purged.append(str(p))
        except Exception:
            pass

    return purged


def purge_disposable_runtime_dirs() -> list[str]:
    purged: list[str] = []
    unsql_local = ROOT / ".unsql-local"
    if unsql_local.is_dir():
        for p in unsql_local.iterdir():
            if p.is_dir() and p.name.endswith("_campaign_run"):
                shutil.rmtree(p, ignore_errors=True)
                purged.append(str(p))
            elif p.is_dir() and p.name in (
                "sqlite-command-check",
                "sqlite-nvidia-run-1",
                "sqlite-nvidia-run-2",
                "sqlite-nvidia-smoke",
                "mb0001_test",
            ):
                shutil.rmtree(p, ignore_errors=True)
                purged.append(str(p))
    return purged


def reset_engine_evidence(engine: str, key_idx: int, version: str) -> None:
    eng_dir = EVIDENCE_DIR / engine
    eng_dir.mkdir(parents=True, exist_ok=True)

    # Subdirectories
    for subdir_name in ["failures", "logs", "reports", "screenshots"]:
        sub = eng_dir / subdir_name
        if sub.is_dir():
            shutil.rmtree(sub, ignore_errors=True)
        sub.mkdir(parents=True, exist_ok=True)

    # Consolidated NVIDIA_QUERIES.md
    md_file = eng_dir / "NVIDIA_QUERIES.md"
    md_content = f"""# UNSQL Live Verification Campaign — {engine.upper()} Query & Response History

- Campaign ID: `{CAMPAIGN_ID}`
- Engine: `{engine}`
- Version: `{version}`
- Dedicated Key: `NVIDIA_API_KEY_{key_idx}`
- Model: `nvidia/nemotron-3.5-lightning-30b-a3b`
- Completion Budget: `4096 tokens`
- Provider Timeout: `300s`
- Concurrency: `1 scheduled case at a time, 1 inference in flight`
- Total Scheduled Cases: `1,162` (1,062 Make-or-Break + 100 Native)
- Started: `{datetime.now(UTC).isoformat()}`

---
"""
    md_file.write_text(md_content, encoding="utf-8")

    # Clean progress.json
    prog_file = eng_dir / "progress.json"
    prog_data = {
        "campaign_id": CAMPAIGN_ID,
        "engine": engine,
        "version": version,
        "assigned_key_env": f"NVIDIA_API_KEY_{key_idx}",
        "active_database_target": None,
        "application_revision": None,
        "worker_identity": f"{engine}-worker-1",
        "state": "READY",
        "current_scheduled_case": "MB-0001",
        "last_completed_scheduled_case": None,
        "next_queued_scheduled_case": "MB-0001",
        "scheduled_cases_total": 1162,
        "scheduled_cases_completed": 0,
        "passed_cases": 0,
        "first_attempt_successes": 0,
        "initial_failures": 0,
        "recovered_failures": 0,
        "unresolved_failures": 0,
        "blocked_cases": 0,
        "untested_cases": 1162,
        "original_nvidia_inference_requests": 0,
        "clarification_requests": 0,
        "continuation_requests": 0,
        "infrastructure_retries": 0,
        "post_fix_retests": 0,
        "supplemental_regression_requests": 0,
        "total_live_inference_attempts": 0,
        "generated_sql_count": 0,
        "executed_sql_count": 0,
        "rate_limit_events": 0,
        "current_failure_state": None,
        "fixes_applied": [],
        "pending_regression_tests": [],
        "regression_results": [],
        "evidence_file_paths": {
            "nvidia_queries": f"CASES/evidence/{engine}/NVIDIA_QUERIES.md",
            "progress": f"CASES/evidence/{engine}/progress.json",
            "regression_map": f"CASES/evidence/{engine}/regression_map.json",
            "screenshots_dir": f"CASES/evidence/{engine}/screenshots/",
            "logs_dir": f"CASES/evidence/{engine}/logs/",
            "failures_dir": f"CASES/evidence/{engine}/failures/",
            "reports_dir": f"CASES/evidence/{engine}/reports/",
        },
        "known_quota_or_endpoint_blockers": [],
        "last_checkpoint": datetime.now(UTC).isoformat(),
        "heartbeat": datetime.now(UTC).isoformat(),
    }
    prog_file.write_text(json.dumps(prog_data, indent=2), encoding="utf-8")

    # Initialize regression_map.json
    reg_map_file = eng_dir / "regression_map.json"
    reg_map_data = {
        "engine": engine,
        "campaign_id": CAMPAIGN_ID,
        "categories": {
            "A_original_failed": [],
            "B_closely_related": [],
            "C_opposite_contrast": [],
            "D_boundary_edge": [],
            "E_cross_feature": [],
        },
        "operation_index": {},
        "function_index": {},
        "dialect_rules": {},
    }
    reg_map_file.write_text(json.dumps(reg_map_data, indent=2), encoding="utf-8")


def reset_central_ledger() -> None:
    central_file = EVIDENCE_DIR / "central_campaign_ledger.json"
    central_data = {
        "campaign_id": CAMPAIGN_ID,
        "created_at": datetime.now(UTC).isoformat(),
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "active_batch": "Batch 1",
        "batch_1_engines": ["sqlite", "postgresql", "mysql", "mariadb", "oracle"],
        "batch_2_engines": ["sql-server", "db2", "access", "snowflake", "aurora"],
        "batch_2_authorized": False,
        "key_assignments": {
            "sqlite": "NVIDIA_API_KEY_1",
            "postgresql": "NVIDIA_API_KEY_2",
            "mysql": "NVIDIA_API_KEY_3",
            "mariadb": "NVIDIA_API_KEY_4",
            "oracle": "NVIDIA_API_KEY_5",
            "sql-server": "NVIDIA_API_KEY_1 (Batch 2)",
            "db2": "NVIDIA_API_KEY_2 (Batch 2)",
            "access": "NVIDIA_API_KEY_3 (Batch 2)",
            "snowflake": "NVIDIA_API_KEY_4 (Batch 2)",
            "aurora": "NVIDIA_API_KEY_5 (Batch 2)",
        },
        "global_scheduled_cases_total": 11620,
        "global_scheduled_cases_completed": 0,
        "global_actual_inference_requests": 0,
        "global_passed_cases": 0,
        "global_failed_cases": 0,
        "global_blocked_cases": 0,
        "active_workers": {},
        "status": "INITIALIZED",
    }
    central_file.write_text(json.dumps(central_data, indent=2), encoding="utf-8")


def main() -> None:
    print(f"================================================================================")
    print(f"  UNSQL COMPLETE FRESH CAMPAIGN RESET")
    print(f"  New Campaign ID: {CAMPAIGN_ID}")
    print(f"================================================================================")

    # 1. Purge SQLite campaign databases
    print("Purging previous disposable SQLite campaign databases...")
    purged_sqlite = purge_sqlite_campaign_dbs()
    print(f"  Purged {len(purged_sqlite)} SQLite artifacts.")
    for p in purged_sqlite:
        print(f"    - {p}")

    # 2. Purge disposable runtime dirs
    print("Purging disposable runtime directories in .unsql-local/...")
    purged_local = purge_disposable_runtime_dirs()
    print(f"  Purged {len(purged_local)} runtime directories.")
    for p in purged_local:
        print(f"    - {p}")

    # 3. Reset evidence directories and ledgers for all 10 engines
    print("Resetting evidence directories and ledgers for all 10 engines...")
    for eng, key_idx, version, suite, prefix in ENGINES:
        reset_engine_evidence(eng, key_idx, version)
        print(f"  Initialized fresh evidence for {eng.upper()} (Key {key_idx}, version {version})")

    # 4. Reset central campaign ledger
    reset_central_ledger()
    print("Reset central campaign ledger at CASES/evidence/central_campaign_ledger.json")

    print(f"\n================================================================================")
    print(f"  FRESH CAMPAIGN RESET COMPLETE — ALL 10 ENGINES AT 0 / 1,162")
    print(f"================================================================================\n")


if __name__ == "__main__":
    main()
