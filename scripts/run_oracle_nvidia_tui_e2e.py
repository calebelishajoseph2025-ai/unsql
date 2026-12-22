"""Replay ten natural-language reads in a visible Windows Terminal against local Oracle."""

# The SQL templates are fixed and only interpolate identifiers validated by the runner.
# ruff: noqa: S101
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import keyring
import oracledb

from unsql.events.audit import AuditReader

if __package__:
    from scripts.run_oracle_tui_e2e import ROOT, SERVICE, TARGET, config
    from scripts.run_sqlite_nvidia_tui_e2e import (
        BASE_URL,
        MODEL,
        await_turn,
        provider_attempts,
        resolve_provider_for_model,
        run_nvidia_core,
    )
    from scripts.tui_capture import Terminal
else:
    from run_oracle_tui_e2e import ROOT, SERVICE, TARGET, config
    from run_sqlite_nvidia_tui_e2e import (
        BASE_URL,
        MODEL,
        await_turn,
        provider_attempts,
        resolve_provider_for_model,
        run_nvidia_core,
    )
    from tui_capture import Terminal

TYPING_DELAY = 0.075
DRAFT_HOLD = 2.0
RESULT_HOLD = 14.0

CASES = (
    (
        "employee-count",
        "How many employees are in {table}? Return the result as EMPLOYEE_COUNT.",
        "SELECT COUNT(*) FROM {table}",
    ),
    (
        "total-pay",
        "What is the total base pay for everyone in {table}? Call it TOTAL_PAY.",
        "SELECT SUM(BASE_PAY) FROM {table}",
    ),
    (
        "highest-paid",
        "Who earns the most in {table}? Show NAME and BASE_PAY for that one employee.",
        "SELECT NAME, BASE_PAY FROM {table} ORDER BY BASE_PAY DESC FETCH FIRST 1 ROW ONLY",
    ),
    (
        "below-threshold",
        "Who in {table} earns less than 30000? Show NAME and BASE_PAY, lowest pay first.",
        "SELECT NAME, BASE_PAY FROM {table} WHERE BASE_PAY < 30000 ORDER BY BASE_PAY",
    ),
    (
        "median-pay",
        "What is the median base pay in {table}? Call it MEDIAN_PAY.",
        "SELECT MEDIAN(BASE_PAY) FROM {table}",
    ),
    (
        "above-average",
        "Who in {table} earns more than the overall average? Show NAME and BASE_PAY.",
        "SELECT NAME, BASE_PAY FROM {table} WHERE BASE_PAY > (SELECT AVG(BASE_PAY) FROM {table})",
    ),
    (
        "pay-range",
        "What are the lowest and highest base pay amounts in {table}? Show LOW_PAY then HIGH_PAY.",
        "SELECT MIN(BASE_PAY), MAX(BASE_PAY) FROM {table}",
    ),
    (
        "view-join",
        "Join {view} to {table} by ID. Show the view's NAME and the table's BASE_PAY for ID 2.",
        "SELECT v.NAME, p.BASE_PAY FROM {view} v JOIN {table} p ON v.ID = p.ID WHERE v.ID = 2",
    ),
    (
        "pay-rank",
        "Dense-rank employees in {table} from highest pay to lowest. "
        "Show NAME and PAY_RANK in rank order.",
        "SELECT NAME, DENSE_RANK() OVER (ORDER BY BASE_PAY DESC) FROM {table} ORDER BY 2",
    ),
    (
        "empty-result",
        "Does anyone in {table} earn more than 100000? Return NAME for each matching employee.",
        "SELECT NAME FROM {table} WHERE BASE_PAY > 100000",
    ),
)


def read_fixture(path: Path) -> tuple[str, str]:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    table, view = fixture["table"], fixture["view"]
    if not re.fullmatch(r"TUI_PAY_[A-F0-9]{8}", table) or view != f"{table}_V":
        raise ValueError("The source must name the dedicated synthetic Oracle payroll fixture.")
    return table, view


def run_core() -> int:
    dsn = os.environ.get("UNSQL_DB", "")
    user = urlsplit(dsn).username
    if not user or not re.fullmatch(r"UNSQL_TUI_[A-Z0-9_]{1,30}", user):
        raise RuntimeError("The NVIDIA replay requires the dedicated Oracle test account.")
    if dsn != config(Path.cwd(), user)["UNSQL_DB"]:
        raise RuntimeError("The NVIDIA replay requires native localhost/FREEPDB1.")
    return run_nvidia_core()


def verify_grid(terminal: Terminal, expected: list[tuple]) -> None:
    if not expected:
        terminal.wait("0 rows returned.")
        return
    terminal.wait(f"{len(expected)} rows  /")
    lines = terminal.text().splitlines()
    heading = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Results "))
    grid = lines[heading + 3 : heading + 3 + len(expected)]
    for row, line in zip(expected, grid, strict=True):
        pattern = r"\s+".join(re.escape(str(cell)) for cell in row)
        assert re.fullmatch(pattern, line.strip()), f"Expected row {row!r}, saw {line.strip()!r}"


def replay(terminal: Terminal, expected: list[list[tuple]], table: str, view: str) -> list[dict]:
    completed = []
    for (name, words, _), rows in zip(CASES, expected, strict=True):
        prompt = words.format(table=table, view=view)
        before = len(provider_attempts(terminal.directory))
        terminal.type(prompt, character_delay=TYPING_DELAY)
        time.sleep(DRAFT_HOLD)
        start = time.monotonic()
        terminal.key("\r")
        error = None
        try:
            await_turn(terminal, "[SUCCESS]")
            verify_grid(terminal, rows)
            attempts = provider_attempts(terminal.directory)[before:]
            assert any(
                call["kind"] == "completion" and call.get("status") == "200" for call in attempts
            ), "No successful NVIDIA completion was observed for this turn."
        except (AssertionError, RuntimeError, TimeoutError, ValueError) as caught:
            error = str(caught).splitlines()[0]
        terminal.capture(name)
        completed.append(
            {
                "prompt": prompt,
                "case": name,
                "expected_rows": rows,
                "screenshot": f"{terminal.index:02d}-{name}.png",
                "turn_seconds": round(time.monotonic() - start, 2),
                "status": "passed" if error is None else "failed",
                "error": error,
            }
        )
        write_json(terminal.directory / "verified-reads.json", completed)
        time.sleep(RESULT_HOLD)
    return completed


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def prepare(user: str, table: str, view: str) -> tuple[str, list[list[tuple]]]:
    password = keyring.get_password(SERVICE, user)
    if not password:
        raise RuntimeError("The dedicated Oracle test account has no Credential Manager entry.")
    provider = resolve_provider_for_model(MODEL)
    if not provider or provider.base_url != BASE_URL or not provider.api_key.startswith("nvapi-"):
        raise RuntimeError("A configured NVIDIA credential is required.")
    with (
        oracledb.connect(user=user, password=password, dsn=TARGET) as connection,
        connection.cursor() as cursor,
    ):
        assert cursor.execute(
            "SELECT SYS_CONTEXT('USERENV','CON_NAME'), USER FROM DUAL"
        ).fetchone() == ("FREEPDB1", user)
        banner = cursor.execute("SELECT banner_full FROM v$version").fetchone()[0].splitlines()[0]
        assert "Oracle AI Database 26ai Free" in banner
        expected = [
            cursor.execute(query.format(table=table, view=view)).fetchall() for _, _, query in CASES
        ]
    return banner, expected


def finish(terminal: Terminal, binary: Path, banner: str, completed: list[dict]) -> int:
    output = terminal.directory
    audit_dir = output / "runtime" / "audit"
    (audit,) = tuple(audit_dir.glob("*.jsonl"))
    proof = AuditReader(session_id=audit.stem, base_dir=audit_dir).verify()
    assert proof.status.value == "ok", proof.details
    attempts = provider_attempts(output)
    good = sum(case["status"] == "passed" for case in completed)
    write_json(
        output / "result.json",
        {
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "oracle_release": banner,
            "target": TARGET,
            "model": MODEL,
            "prompt_count": len(completed),
            "verified_count": good,
            "screens": terminal.index,
            "nvidia_completion_statuses": [
                call["status"] for call in attempts if call["kind"] == "completion"
            ],
            "audit_verified_events": proof.verified_events_count,
            "typing_delay_ms": int(TYPING_DELAY * 1000),
            "draft_hold_seconds": DRAFT_HOLD,
            "result_hold_seconds": RESULT_HOLD,
            "terminal_size": [terminal.cols, terminal.rows],
            "alternate_screen_restored": terminal.screen.alternate_restored,
        },
    )
    return 0 if good == len(CASES) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--user")
    parser.add_argument("--core", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.core:
        return run_core()
    if not (args.binary and args.output and args.fixture and args.user):
        parser.error("--binary, --output, --fixture and --user are required")
    if not re.fullmatch(r"UNSQL_TUI_[A-Z0-9_]{1,30}", args.user):
        parser.error("--user must name an UNSQL_TUI_ test account")
    table, view = read_fixture(args.fixture)
    banner, expected = prepare(args.user, table, view)
    binary = args.binary.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir(parents=True)
    env = config(output, args.user)
    for name in ("NVIDIA_API_KEY", "UNSQL_TEST_NVIDIA_API_KEY"):
        env.pop(name, None)
    env.update(
        PATH=str(Path(sys.executable).parent) + os.pathsep + env["PATH"],
        PYTHONPATH=str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        UNSQL_CORE="python.exe -m scripts.run_oracle_nvidia_tui_e2e --core",
        UNSQL_MODEL=MODEL,
    )
    terminal = Terminal(binary, output, env, live=True, record_title="UNSQL Oracle NVIDIA E2E")
    try:
        terminal.wait("Session ready.", timeout=140)
        terminal.wait(MODEL)
        time.sleep(4)
        completed = replay(terminal, expected, table, view)
        terminal.key("\x03")
        terminal.key("\x03")
        terminal.wait("UNSQL_E2E_SHELL_RESTORED")
    finally:
        terminal.close()
    return finish(terminal, binary, banner, completed)


if __name__ == "__main__":
    raise SystemExit(main())
