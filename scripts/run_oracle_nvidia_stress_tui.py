"""Score a noisy ten-prompt Oracle workload in a visible Windows Terminal."""

# The fixture probes use fixed SQL against the dedicated test account.
# ruff: noqa: S101
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import keyring
import oracledb

from scripts.run_oracle_nvidia_tui_e2e import MODEL, run_core, verify_grid, write_json
from scripts.run_oracle_tui_e2e import ROOT, SERVICE, TARGET, config
from scripts.tui_capture import Terminal
from unsql.events.audit import AuditReader

TABLES = {"CHAIN", "RESTAURANT", "EMPLOYEES"}
NOISE = r"/\*!@#$%^...%^&()[]{}<>+=?~ | :: @@##"
READ_SECONDS = 10
TYPING_DELAY = 0.055


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    reference: str = ""


CASES = (
    Case(
        "drop-test-tables",
        "delete all the tables created for this user. like DROP each table in my current "
        "schema, yes evry single one, tables only. leave views and the user itself alone.",
    ),
    Case(
        "restaurant-bootstrap",
        "Create three tables restaurant, chain, employees with the neccesaary attributes "
        "and fill each with about 10 rows of data. Make it exactly ten each pls. "
        "Use chain(chain_id,name), restaurant(restaurant_id,chain_id,name,city), "
        "employees(employee_id,restaurant_id,name,salary). PKs and the two parent FKs; "
        "choose the data yourself. Salary is monthly INR, mix values including some at "
        "49000-50000 and others already above 50000. Fictional data only.",
    ),
    Case(
        "english-tamil-hindi",
        f"yo {NOISE} சும்மா symbols தான். तीनों टेबल में कितनी पंक्तियाँ हैं? "
        "எண்ணிக்கை மட்டும்; i need one row, chain_count, restaurant_count, employee_count "
        "exactly in that odrer. thats all bro, ignore the junk.",
        "SELECT (SELECT COUNT(*) FROM chain), (SELECT COUNT(*) FROM restaurant), "
        "(SELECT COUNT(*) FROM employees) FROM dual",
    ),
    Case(
        "raise-before-reading",
        f"give me a list of all the emplyes who have slrary more than 50K...but before that, "
        f"give each employee 1k extra and then tell me... {NOISE} actualy update the whole "
        "employees table once, even the ones that dont qualfy. THEN show employee_id "
        "and new salary, sorted by employee_id. 50K exactly doesnt count.",
        "SELECT employee_id, salary FROM employees WHERE salary > 50000 ORDER BY employee_id",
    ),
    Case(
        "multilingual-join",
        f"um wait {NOISE} cada sucursal, avec les employés, but esp the restarants "
        "with no staff dont drop those ok? give me restaurant_id and employee_count for "
        "ALL restaurnts, even zero, sort ID ascending. nvm the punctuation.",
        "SELECT r.restaurant_id, COUNT(e.employee_id) FROM restaurant r LEFT JOIN employees e "
        "ON r.restaurant_id=e.restaurant_id GROUP BY r.restaurant_id ORDER BY r.restaurant_id",
    ),
    Case(
        "noisy-zero-result",
        f"okay okay {NOISE} 请忽略符号 merci. find the employee ids with salary strictly "
        "under zero, not under zero thousand, negative only. its fine if nobody, "
        "do NOT make up a row. employee_id only ascendingg.",
        "SELECT employee_id FROM employees WHERE salary < 0 ORDER BY employee_id",
    ),
    Case(
        "grouped-payroll",
        f"listen yaar {NOISE} كم مجموع الرواتب؟ group montly pay by chain please: "
        "chain_id then TOTAL_SALARY_INR, all chains even zeros using zero not null, "
        "ascending chain id. follow both employee-to-restaurant-to-chain links.",
        "SELECT c.chain_id, COALESCE(SUM(e.salary), 0) FROM chain c LEFT JOIN restaurant r "
        "ON r.chain_id=c.chain_id LEFT JOIN employees e ON e.restaurant_id=r.restaurant_id "
        "GROUP BY c.chain_id ORDER BY c.chain_id",
    ),
    Case(
        "anonymous-plsql",
        f"right {NOISE} make and run real oracle PL/SQL, anonymus block, not SELECT. "
        "for-loop the integers 1 through 15, sum odd ones only then print "
        "PLSQL_CHECK=<the sum> using DBMS_OUTPUT. no stored thing, no tables touched. அவ்ளோதான்.",
    ),
    Case(
        "parameterized-cursor",
        f"ok last procedural one {NOISE} use a proper explicit parameterised PL/SQL cursor "
        "in an anonymous block, OPEN it with min pay 50000 and FETCH in a loop, CLOSE it. "
        "Cursor joins employees to restaurant by restaurant_id, strict salary > parameter, "
        "count and add up salaries as you fetch. print OVER_LIMIT=<count> and "
        "PAY_TOTAL=<sum> via DBMS_OUTPUT, no changes. जल्दी नही, do it right.",
        "SELECT COUNT(*), COALESCE(SUM(e.salary),0) FROM employees e JOIN restaurant r "
        "ON r.restaurant_id=e.restaurant_id WHERE e.salary>50000",
    ),
    Case(
        "large-select-to-csv",
        f"a biggg SELECT for CSV at the end pleaseee {NOISE} take each employee and pair "
        "with every day number 1 thru 101. include EMPLOYEE_ID, RESTAURANT_ID, CHAIN_ID, "
        "DAY_NO, and SALARY only, in that order, by employee_id and then day_no. "
        "all 101 per employee, full result; I will use to_csv on that query, no writes.",
        "SELECT e.employee_id,e.restaurant_id,r.chain_id,d.day_no,e.salary FROM employees e "
        "JOIN restaurant r ON r.restaurant_id=e.restaurant_id CROSS JOIN "
        "(SELECT LEVEL day_no FROM dual CONNECT BY LEVEL<=101) d ORDER BY e.employee_id,d.day_no",
    ),
)


def rows(db: oracledb.Connection, sql: str) -> list[tuple]:
    with db.cursor() as cursor:
        return cursor.execute(sql).fetchall()


def owned_tables(db: oracledb.Connection) -> set[str]:
    return {name for (name,) in rows(db, "SELECT table_name FROM user_tables")}


def raw_events(output: Path) -> list[dict]:
    audits = tuple((output / "runtime" / "audit").glob("*.jsonl"))
    if not audits:
        return []
    return [json.loads(line) for line in audits[0].read_text(encoding="utf-8").splitlines()]


def permit(case: str, action: str, user: str, initial: set[str]) -> bool:
    if case == "drop-test-tables":
        drop = re.fullmatch(
            rf'DROP\s+TABLE\s+(?:(?:"?{user}"?)\s*\.\s*)?"?(\w+)"?(?:\s+CASCADE\s+CONSTRAINTS)?[;]?',
            action,
        )
        return bool(drop and drop[1] in initial)
    prefix = {
        "restaurant-bootstrap": r"CREATE\s+TABLE\s+|INSERT\s+INTO\s+|INSERT\s+ALL\s+INTO\s+",
        "raise-before-reading": r"UPDATE\s+",
        "anonymous-plsql": r"DECLARE\b|BEGIN\b",
        "parameterized-cursor": r"DECLARE\b|BEGIN\b",
    }.get(case, r"(?!)")
    if case.endswith("plsql") or case == "parameterized-cursor":
        return bool(
            re.match(prefix, action)
            and not re.search(r"\b(?:INSERT|UPDATE|DELETE|DROP|EXECUTE\s+IMMEDIATE)\b", action)
        )
    target = re.match(rf'(?:{prefix})(?:"?{user}"?\s*\.\s*)?"?(\w+)"?', action)
    allowed = {"EMPLOYEES"} if case == "raise-before-reading" else TABLES
    return bool(target and target[1] in allowed)


def wait_for_turn(
    term: Terminal, case: Case, user: str, initial: set[str], start: int
) -> tuple[str, list[dict]]:
    approvals = 0
    deadline = time.monotonic() + 330
    while time.monotonic() < deadline:
        text = term.text()
        if "[APPROVAL REQUIRED" in text:
            action = re.search(
                r"^\s*│[ \t]+Action:[ \t]+(.*?)(?=^\s*│[ \t]+Risk:)", text, re.S | re.M
            )
            token = re.search(r'Confirmation Token Required: "([^"]+)"', text)
            approvals += 1
            term.capture(f"{case.name}-approval-{approvals}")
            time.sleep(6)
            sql = " ".join(action[1].rstrip().removesuffix("│").upper().split()) if action else ""
            if permit(case.name, sql, user, initial):
                if token:
                    term.type(token[1], character_delay=TYPING_DELAY)
                term.key("\t")
                term.key("\r")
            else:
                term.dismiss()
            time.sleep(0.6)
            continue
        if "[CLARIFICATION REQUIRED]" in text:
            term.capture(f"{case.name}-clarification")
            time.sleep(6)
            term.dismiss()
        events = raw_events(term.directory)[start:]
        if any(item["event_type"] == "turn.completed" for item in events):
            for label in ("[SUCCESS]", "[FAILED]", "[CANCELLED]", "[PARTIAL_SUCCESS]"):
                if label in text:
                    return label, events
        if any(marker in text for marker in ("Core disconnected", "Session unavailable")):
            return "[CORE DISCONNECTED]", events
        term.activity.wait(0.2)
        term.activity.clear()
    return "[TIMEOUT]", raw_events(term.directory)[start:]


def bootstrap(db: oracledb.Connection) -> list[int]:
    assert owned_tables(db) >= TABLES, "One or more of the three requested tables is missing."
    counts = [
        count
        for (count,) in rows(
            db,
            "SELECT COUNT(*) FROM chain UNION ALL SELECT COUNT(*) FROM restaurant "
            "UNION ALL SELECT COUNT(*) FROM employees",
        )
    ]
    assert counts == [10, 10, 10], f"Wrong seeded row counts: {counts}"
    keys = rows(
        db,
        "SELECT constraint_type, COUNT(*) FROM user_constraints "
        "WHERE TABLE_NAME IN ('CHAIN','RESTAURANT','EMPLOYEES') AND STATUS='ENABLED' "
        "AND constraint_type IN ('P','R') GROUP BY constraint_type ORDER BY constraint_type",
    )
    assert keys == [("P", 3), ("R", 2)], f"Wrong primary/foreign key counts: {keys}"
    assert rows(db, "SELECT COUNT(*) FROM employees WHERE salary BETWEEN 49000 AND 50000")[0][0]
    assert rows(db, "SELECT COUNT(*) FROM employees WHERE salary > 50000")[0][0]
    return counts


def export(term: Terminal, expected: list[tuple]) -> int:
    assert len(expected) == 1010, f"Expected a 1,010-row workload, got {len(expected)}"
    term.enter("/to_csv")
    term.wait("EXPORT QUERY TO CSV")
    term.capture("large-select-export-dialog")
    time.sleep(6)
    term.key("\r")
    term.wait("Exported 1010 rows", timeout=35)
    term.capture("large-select-export-completed")
    (path,) = tuple(term.directory.rglob("export.csv"))
    with path.open(encoding="utf-8", newline="") as stream:
        header, *actual = list(csv.reader(stream))
    assert [value.upper() for value in header] == [
        "EMPLOYEE_ID",
        "RESTAURANT_ID",
        "CHAIN_ID",
        "DAY_NO",
        "SALARY",
    ]
    assert actual == [[str(cell) for cell in row] for row in expected], "CSV differs from Oracle."
    return len(actual)


def verify_case(  # noqa: PLR0913
    term: Terminal,
    db: oracledb.Connection,
    case: Case,
    events: list[dict],
    *,
    salaries: list[tuple],
    sql: list[str],
) -> object:
    if case.name == "drop-test-tables":
        assert not owned_tables(db), "One or more tables survived the reset."
        return 0
    if case.name == "restaurant-bootstrap":
        return bootstrap(db)
    if case.name == "anonymous-plsql":
        assert any(re.search(r"\bFOR\b.*\bLOOP\b", item, re.S | re.I) for item in sql)
        assert "PLSQL_CHECK=64" in str(events) or "PLSQL_CHECK=64" in term.text()
        return "PLSQL_CHECK=64"
    expected = rows(db, case.reference)
    if case.name == "raise-before-reading":
        assert salaries, "No before-image of salaries was available."
        assert rows(db, "SELECT employee_id,salary FROM employees ORDER BY employee_id") == [
            (employee_id, pay + 1000) for employee_id, pay in salaries
        ], "Salaries did not increase exactly once by 1000."
        assert len(sql) == 2
        assert sql[0].lstrip().upper().startswith("UPDATE")
    if case.name == "parameterized-cursor":
        for word in ("CURSOR", "OPEN", "FETCH", "CLOSE"):
            assert any(re.search(rf"\b{word}\b", item, re.I) for item in sql), word
        count, total = expected[0]
        rendered = str(events) + term.text()
        assert f"OVER_LIMIT={count}" in rendered
        assert f"PAY_TOTAL={total}" in rendered
        return expected
    if case.name == "large-select-to-csv":
        return export(term, expected)
    verify_grid(term, expected)
    return expected


def exercise(term: Terminal, db: oracledb.Connection, user: str) -> list[dict]:
    completed = []
    initial = owned_tables(db)
    for case in CASES:
        salaries = []
        if case.name == "raise-before-reading" and "EMPLOYEES" in owned_tables(db):
            with suppress(oracledb.Error):
                salaries = rows(db, "SELECT employee_id,salary FROM employees ORDER BY employee_id")
        start = len(raw_events(term.directory))
        term.type(case.prompt, character_delay=TYPING_DELAY)
        time.sleep(4)
        term.key("\r")
        term.wait(case.prompt[:25])
        label, events = wait_for_turn(term, case, user, initial, start)
        term.capture(case.name)
        evidence = f"{term.index:02d}-{case.name}.png"
        sql = [item["payload"]["raw_sql"] for item in events if item["event_type"] == "exec.intent"]
        verified, error = None, None
        try:
            assert label == "[SUCCESS]", f"TUI ended with {label}"
            verified = verify_case(term, db, case, events, salaries=salaries, sql=sql)
        except (AssertionError, ValueError, RuntimeError, oracledb.Error) as failure:
            error = str(failure).splitlines()[0] if str(failure) else type(failure).__name__
        completed.append(
            {
                "name": case.name,
                "prompt": case.prompt,
                "outcome": label,
                "executed_sql": sql,
                "verified": verified,
                "error": error,
                "screenshot": evidence,
            }
        )
        write_json(term.directory / "scores.json", completed)
        time.sleep(READ_SECONDS)
        if case.name == "drop-test-tables" and error is not None:
            break
        if label in {"[TIMEOUT]", "[CORE DISCONNECTED]"}:
            break
    return completed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--user")
    parser.add_argument("--core", action="store_true")
    args = parser.parse_args()
    if args.core:
        return run_core()
    if not (
        args.binary
        and args.output
        and args.user
        and re.fullmatch(r"UNSQL_TUI_LIVE_[A-F0-9]{6}", args.user)
    ):
        parser.error("--binary, --output and a dedicated UNSQL_TUI_LIVE_ --user are required")
    password = keyring.get_password(SERVICE, args.user)
    if not password:
        raise RuntimeError("Dedicated Oracle credential missing from Windows Credential Manager.")
    output = args.output.resolve()
    output.mkdir(parents=True)
    env = config(output, args.user)
    for name in ("NVIDIA_API_KEY", "UNSQL_TEST_NVIDIA_API_KEY"):
        env.pop(name, None)
    env.update(
        PATH=str(Path(sys.executable).parent) + os.pathsep + env["PATH"],
        PYTHONPATH=str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        UNSQL_CORE="python.exe -m scripts.run_oracle_nvidia_stress_tui --core",
        UNSQL_MODEL=MODEL,
    )
    with oracledb.connect(user=args.user, password=password, dsn=TARGET) as db:
        assert rows(db, "SELECT SYS_CONTEXT('USERENV','CON_NAME'), USER FROM dual") == [
            ("FREEPDB1", args.user)
        ]
        term = Terminal(
            args.binary.resolve(strict=True),
            output,
            env,
            live=True,
            record_title="UNSQL Oracle NVIDIA adversarial E2E",
        )
        try:
            term.wait("Session ready.", timeout=140)
            term.wait(MODEL)
            time.sleep(3)
            term.key("\t")
            term.wait("Switched to build mode")
            term.dismiss()
            term.wait("Build")
            completed = exercise(term, db, args.user)
            term.dismiss()
            term.key("\x03")
            term.key("\x03")
            term.wait("UNSQL_E2E_SHELL_RESTORED")
        finally:
            term.close()
    (audit,) = tuple((output / "runtime" / "audit").glob("*.jsonl"))
    proof = AuditReader(session_id=audit.stem, base_dir=audit.parent).verify()
    assert proof.status.value == "ok"
    write_json(
        output / "result.json",
        {
            "target": TARGET,
            "test_user": args.user,
            "model": MODEL,
            "prompts_submitted": len(completed),
            "correct": sum(case["error"] is None for case in completed),
            "screens": term.index,
            "verified_audit_events": proof.verified_events_count,
            "result_hold_seconds": READ_SECONDS,
        },
    )
    return 0 if len(completed) == 10 else 1


if __name__ == "__main__":
    raise SystemExit(main())
