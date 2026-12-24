"""Verify the PowerShell launcher and capture a SQLite walkthrough in ConPTY."""

from __future__ import annotations

import argparse
import os
import re
import shutil
from pathlib import Path

from scripts.run_sqlite_nvidia_tui_e2e import await_turn, database, seed
from scripts.tui_capture import Terminal


def verify_read(terminal: Terminal, fixture: Path) -> None:
    query = (
        "SELECT d.name AS depot, s.status, COUNT(*) AS shipments, "
        "SUM(s.fee_cents) AS total_fee_cents "
        "FROM shipments AS s JOIN depots AS d ON d.id = s.depot_id "
        "GROUP BY d.name, s.status ORDER BY d.name, s.status"
    )
    terminal.enter(query)
    await_turn(terminal, "[SUCCESS]")
    with database(fixture) as db:
        expected = db.execute(query).fetchall()
    terminal.wait(f"{len(expected)} rows  /")
    lines = terminal.text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Results "))
    table = lines[start + 3 : start + 3 + len(expected)]
    for line, row in zip(table, expected, strict=True):
        if not re.fullmatch(r"\s+".join(re.escape(str(value)) for value in row), line.strip()):
            raise AssertionError("The result grid differs from the independent SQLite read.")
    terminal.capture("query-results")
    terminal.key("\x1b[A")
    terminal.key("\r")
    terminal.wait("Order Details")
    terminal.capture("row-inspector")
    terminal.dismiss()
    terminal.dismiss()


def verify_writes(terminal: Terminal, fixture: Path) -> None:
    terminal.open_command("/mode build", "Switched to build mode", "build-mode")
    terminal.dismiss()
    terminal.enter("UPDATE shipments SET fee_cents = 500 WHERE id = 101")
    approval = await_turn(terminal, "APPROVAL REQUIRED")
    if "DENY" not in approval or "500" not in approval or "verified reversal" not in approval:
        raise AssertionError("Approval details or default choice are missing.")
    terminal.capture("approval")
    terminal.key("\t")
    terminal.key("\r")
    await_turn(terminal, "[SUCCESS]")
    with database(fixture) as db:
        if db.execute("SELECT fee_cents FROM shipments WHERE id = 101").fetchone() != (500,):
            raise AssertionError("The approved update was not committed.")
    terminal.enter("DROP TABLE delivery_notes")
    approval = await_turn(terminal, "APPROVAL REQUIRED")
    if "Confirmation Token Required" not in approval:
        raise AssertionError("Destructive typed confirmation was not visible.")
    terminal.capture("destructive-approval")
    terminal.dismiss()
    await_turn(terminal, "[FAILED]")
    with database(fixture) as db:
        if db.execute("SELECT note FROM delivery_notes").fetchone() != ("Synthetic fixture",):
            raise AssertionError("The denied drop affected the fixture.")


def capture_gallery(terminal: Terminal) -> None:
    for command, expected, label in (
        ("/connect", "DATABASE CONNECTIONS", "connections"),
        ("/model", "MODEL SELECTOR", "models"),
        ("/schema shipments", "CREATE TABLE shipments", "schema"),
        ("/describe shipments", "fee_cents", "columns"),
        ("/explain SELECT id FROM shipments WHERE id=101", "EXPLAIN QUERY PLAN", "query-plan"),
        ("/plan", "Plan pln_", "saved-plan"),
        ("/audit", "Session Transcript", "audit"),
    ):
        terminal.open_command(command, expected, label)
        terminal.dismiss()
    terminal.open_command("/export", "EXPORT QUERY TO CSV", "csv-export")
    terminal.dismiss()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--gallery", action="store_true", help="Capture the complete 15-screen gallery."
    )
    args = parser.parse_args()
    launcher = shutil.which("unsql")
    if not launcher:
        parser.error("Install the checkout launcher with scripts/install-powershell.ps1.")

    output = args.output.resolve()
    output.mkdir(parents=True)
    fixture = output / "shipments.sqlite"
    seed(fixture)
    env = dict(os.environ)
    for name in ("UNSQL_CORE", "UNSQL_MODEL", "NO_COLOR"):
        env.pop(name, None)
    env.update(
        UNSQL_DB=str(fixture),
        UNSQL_DATA_DIR=str(output / "runtime"),
        UNSQL_CONNECTION_PROFILES='{"shipments-demo":"UNSQL_DB"}',
        TERM="xterm-256color",
        COLORTERM="truecolor",
        PYTHONIOENCODING="utf-8",
    )
    terminal = Terminal(
        Path(launcher), output, env, checkout_launcher=True, record_title="UNSQL Walkthrough"
    )
    try:
        terminal.wait("Session ready.", timeout=40)
        terminal.capture("home")
        terminal.type("/")
        terminal.wait("Navigate")
        terminal.capture("command-palette")
        terminal.dismiss()
        verify_read(terminal, fixture)
        if args.gallery:
            capture_gallery(terminal)
        verify_writes(terminal, fixture)
        terminal.enter("/exit")
        terminal.wait("UNSQL_E2E_SHELL_RESTORED")
        if not terminal.screen.alternate_restored:
            raise AssertionError("The alternate screen was not restored.")
    except Exception:
        terminal.capture("failure")
        raise
    finally:
        terminal.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
