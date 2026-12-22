"""Test MB-0001 live through Go TUI and genuine NVIDIA Nemotron Ultra."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_deps = ROOT / ".unsql-local" / "tui-e2e-deps"
if _deps.is_dir() and str(_deps) not in sys.path:
    sys.path.insert(0, str(_deps))

from scripts.tui_capture import Terminal
from unsql.domain.redaction import Redactor

MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
SCRATCH_DIR = ROOT / "scratch" / "sqlite"
SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
DB1_PATH = SCRATCH_DIR / "db1.sqlite"
DB2_PATH = SCRATCH_DIR / "db2.sqlite"
DB3_PATH = SCRATCH_DIR / "db3.sqlite"

OUTPUT_DIR = ROOT / ".unsql-local" / "mb0001_test"
if OUTPUT_DIR.exists():
    shutil.rmtree(OUTPUT_DIR)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

if DB1_PATH.exists():
    DB1_PATH.unlink()

PROMPT_MB0001 = (
    "pls make a brand new scratch databse db1 for moon-gravity resturants. "
    "Create chain, restaurant and employees, then invent and insert around ten rows for each. "
    "For each table ask me first which collumns I want, with a suggested set, a more detailed set "
    "and a place to tipe my own fields. Ask there for each table before building them, even if I forgot to list fields. "
    "If this target needs a passwrod, open the masked local setup and I'll add it. "
    "Link the three tables, and give me a 1–10 slot ledger for each after you check what got written."
)


def make_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("NO_COLOR",):
        env.pop(name, None)
    env["PATH"] = str((ROOT / ".venv" / "Scripts").resolve()) + os.pathsep + env["PATH"]
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + str((ROOT / "src").resolve()) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("UNSQL_CORE", None)
    env.update(
        UNSQL_DB=str(DB1_PATH),
        UNSQL_DB1=str(DB1_PATH),
        UNSQL_DB2=str(DB2_PATH),
        UNSQL_DB3=str(DB3_PATH),
        UNSQL_CONNECTION_PROFILES=json.dumps({"db1": "UNSQL_DB1", "db2": "UNSQL_DB2", "db3": "UNSQL_DB3"}),
        UNSQL_MODEL=MODEL,
        UNSQL_DATA_DIR=str(OUTPUT_DIR / "runtime"),
        TERM="xterm-256color",
        COLORTERM="truecolor",
        CLICOLOR_FORCE="1",
        PYTHONIOENCODING="utf-8",
    )
    return env


def main():
    binary = ROOT / "unsql-tui.exe"
    env = make_env()
    print("Launching Terminal with unsql-tui.exe...")
    terminal = Terminal(binary, OUTPUT_DIR, env, record_title="MB-0001 Test")
    try:
        print("Waiting for session ready...")
        terminal.wait("Session ready.", timeout=30)
        terminal.wait(MODEL, timeout=10)
        terminal.capture("01-home")
        print("Home screen verified.")

        print("Switching to build mode...")
        terminal.open_command("/mode build", "Switched to build mode", "build-mode")
        terminal.dismiss()
        time.sleep(0.5)

        print("Entering MB-0001 prompt...")
        terminal.type(PROMPT_MB0001)
        terminal.capture("02-draft")
        terminal.key("\r")

        # Now watch for clarification dialog, approval, or completion
        print("Waiting for turn interaction...")
        deadline = time.monotonic() + 180
        clarified = False
        approved = False

        while time.monotonic() < deadline:
            txt = terminal.text()
            if not clarified and ("Choose table fields" in txt or "[CLARIFICATION REQUIRED]" in txt):
                print("Clarification modal detected! Answering table questions...")
                terminal.capture("03-clarification")
                for _ in range(6):
                    terminal.key("\r")
                    time.sleep(0.3)
                    if "Choose table fields" not in terminal.text() and "[CLARIFICATION REQUIRED]" not in terminal.text():
                        break
                clarified = True
                print("Clarification submitted.")
                continue

            if "[APPROVAL REQUIRED" in txt:
                print("Approval gate detected!")
                terminal.capture("04-approval")
                # Check if typed confirmation is required
                m = re.search(r'Confirmation Token Required: "([^"]+)"', txt)
                if m:
                    token = m.group(1)
                    print(f"Typing confirmation token: {token}")
                    terminal.type(token)
                    terminal.key("\t")
                else:
                    # Switch choice to approve if on deny
                    if "[Approve]" not in txt or "Choice: approve" not in txt:
                        terminal.key("\t")
                terminal.key("\r")
                approved = True
                time.sleep(1.0)
                continue

            if "[SUCCESS]" in txt:
                print("Turn SUCCEEDED!")
                terminal.capture("05-success")
                break

            if "[FAILED]" in txt:
                print("Turn FAILED!")
                terminal.capture("05-failed")
                break

            terminal.activity.wait(0.2)
            terminal.activity.clear()

        # Check DB1 tables and rows
        print("Checking DB1 database...")
        if DB1_PATH.is_file():
            with sqlite3.connect(DB1_PATH) as conn:
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                print("Tables in DB1:", tables)
                for t in tables:
                    count = conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                    print(f"Table {t} count: {count}")
        else:
            print("DB1 file was not created!")

    finally:
        terminal.enter("/exit")
        time.sleep(0.5)
        terminal.close()
        print("Terminal closed.")


if __name__ == "__main__":
    main()
