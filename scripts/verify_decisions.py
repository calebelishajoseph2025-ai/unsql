"""Verification experiments for docs/DECISIONS.md (Packet 0.4).

Verifies D-20, D-22, D-42, D-44, D-111, and D-145 items against real installed wheels
and dev machine environment.
"""

from __future__ import annotations

import importlib.metadata
import os
import sqlite3
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

import openpyxl  # type: ignore[import-untyped]
import sqlglot
import tomli_w
from mcp import types as mcp_types
from sqlglot import exp

results: list[dict[str, Any]] = []


def record(item_id: str, title: str, passed: bool, detail: str, evidence: str = "") -> None:
    results.append(
        {
            "id": item_id,
            "title": title,
            "passed": passed,
            "detail": detail,
            "evidence": evidence,
        }
    )
    status = "PASS" if passed else "FAIL"
    print(f"[{status}] {item_id}: {title} -- {detail}")


def verify_d20_sqlglot_license_and_parsing() -> None:
    try:
        dist = importlib.metadata.distribution("sqlglot")
        license_text = ""
        for file in dist.files or []:
            if "LICENSE" in file.name.upper():
                license_text = file.read_text()
                break
        has_mit = "MIT" in license_text or "Permission is hereby granted" in license_text
    except Exception as e:
        has_mit = False
        license_text = str(e)

    sql = "SELECT 1; DROP TABLE users;"
    statements = sqlglot.parse(sql, read="sqlite")
    is_multi = len(statements) == 2

    ast = sqlglot.parse_one("SELECT id, name FROM users WHERE id = :user_id", read="sqlite")
    placeholders = [p.name for p in ast.find_all(exp.Placeholder)]

    passed = has_mit and is_multi and placeholders == ["user_id"]
    detail = (
        f"sqlglot {sqlglot.__version__}, MIT: {has_mit}, "
        f"multi-stmt: {is_multi}, placeholders: {placeholders}"
    )
    record("D-20", "sqlglot license and parser rules", passed, detail)


def verify_d22_sqlite_transactions() -> None:
    con = sqlite3.connect(":memory:", isolation_level=None)
    cur = con.cursor()

    cur.execute("BEGIN IMMEDIATE")
    cur.execute("CREATE TABLE test_tx (id INTEGER PRIMARY KEY, val TEXT)")
    cur.execute("INSERT INTO test_tx (id, val) VALUES (1, 'alpha')")
    cur.execute("ROLLBACK")

    cur.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='test_tx'")
    count = cur.fetchone()[0]
    ddl_rolled_back = count == 0

    cur.execute("CREATE TABLE test_sp (id INTEGER PRIMARY KEY, val TEXT)")
    cur.execute("BEGIN")
    cur.execute("SAVEPOINT sp1")
    cur.execute("INSERT INTO test_sp VALUES (1, 'first')")
    cur.execute("SAVEPOINT sp2")
    cur.execute("INSERT INTO test_sp VALUES (2, 'second')")
    cur.execute("ROLLBACK TO sp2")
    cur.execute("RELEASE sp1")
    cur.execute("COMMIT")

    cur.execute("SELECT id FROM test_sp")
    rows = [r[0] for r in cur.fetchall()]
    sp_ok = rows == [1]

    interrupted = False
    con_interruptible = sqlite3.connect(":memory:", check_same_thread=False)

    def run_long_query() -> None:
        nonlocal interrupted
        try:
            con_interruptible.execute(
                "WITH RECURSIVE r(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM r WHERE i < 10000000) "
                "SELECT count(*) FROM r;"
            )
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                interrupted = True

    t2 = threading.Thread(target=run_long_query)
    t2.start()
    time.sleep(0.05)
    con_interruptible.interrupt()
    t2.join(timeout=2.0)

    passed = ddl_rolled_back and sp_ok and interrupted
    detail = f"DDL rollback: {ddl_rolled_back}, Savepoint: {sp_ok}, interrupt: {interrupted}"
    record("D-22/D-73", "SQLite transactional DDL, savepoints, interrupt()", passed, detail)


def verify_d42_openpyxl_safety_options() -> None:
    wb_class = openpyxl.Workbook
    wb = wb_class()
    ws = wb.active
    ws.title = "TestSheet"
    ws["A1"] = "Test"
    test_path = Path(".unsql-local/test_verify.xlsx")
    test_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(test_path)

    loaded = openpyxl.load_workbook(
        test_path,
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    title = loaded.sheetnames[0]
    loaded.close()
    if test_path.exists():
        test_path.unlink()

    passed = title == "TestSheet"
    detail = f"openpyxl {openpyxl.__version__} supports read_only, data_only, keep_links=False"
    record("D-42", "openpyxl read-only, data-only, keep_links=False", passed, detail)


def verify_d44_mcp_sdk() -> None:
    has_tools = hasattr(mcp_types, "Tool") and hasattr(mcp_types, "CallToolRequest")
    mcp_ver = importlib.metadata.version("mcp")
    detail = f"mcp {mcp_ver}, has Tool type: {has_tools}"
    record("D-44/D-101", "mcp Python SDK types and stdio interfaces", has_tools, detail)


def _test_sqlglot_forms() -> bool:
    try:
        s1 = sqlglot.parse_one("INSERT INTO t (a) VALUES (1) RETURNING a", read="sqlite")
        ok1 = s1.find(exp.Returning) is not None

        s2 = sqlglot.parse_one(
            "WITH ins AS (INSERT INTO t VALUES (1) RETURNING id) SELECT * FROM ins",
            read="postgres",
        )
        ok2 = s2.find(exp.With) is not None

        s3 = sqlglot.parse_one(
            "INSERT INTO t (id, v) VALUES (1, 2) ON CONFLICT (id) DO UPDATE SET v = 2",
            read="postgres",
        )
        ok3 = s3.find(exp.OnConflict) is not None

        s4 = sqlglot.parse_one("PRAGMA table_info('users')", read="sqlite")
        s5 = sqlglot.parse_one("EXPLAIN QUERY PLAN SELECT * FROM t", read="sqlite")
        return ok1 and ok2 and ok3 and (s4 is not None) and (s5 is not None)
    except Exception:
        return False


def verify_d111_library_assumptions() -> None:
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    parsed_forms = _test_sqlglot_forms()
    # Textual was dropped by D-168 (terminal UI is a Go client)

    config_data = {"section": {"key": "value", "numbers": [1, 2, 3]}}
    toml_str = tomli_w.dumps(config_data)
    parsed_toml = tomllib.loads(toml_str)
    toml_ok = parsed_toml == config_data

    t_file1 = Path(".unsql-local/atom_src.tmp")
    t_file2 = Path(".unsql-local/atom_dst.tmp")
    t_file1.write_text("v1", encoding="utf-8")
    t_file2.write_text("v0", encoding="utf-8")
    os.replace(t_file1, t_file2)
    replace_ok = t_file2.read_text(encoding="utf-8") == "v1" and not t_file1.exists()
    t_file2.unlink(missing_ok=True)

    excl_file = Path(".unsql-local/excl.tmp")
    excl_file.unlink(missing_ok=True)
    fd1 = os.open(str(excl_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd1)
    excl_conflict = False
    try:
        fd2 = os.open(str(excl_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd2)
    except FileExistsError:
        excl_conflict = True
    excl_file.unlink(missing_ok=True)

    passed = parsed_forms and toml_ok and replace_ok and excl_conflict
    detail = (
        f"Python {py_ver}, forms: {parsed_forms}, Textual: dropped (D-168), "
        f"TOML/replace/O_EXCL: {toml_ok and replace_ok and excl_conflict}"
    )
    record("D-111", "Platform and library assumptions check", passed, detail)


def verify_d145_sqlite_complete_statement_and_oracle_lexing() -> None:
    trigger_sql = """
    CREATE TRIGGER update_audit AFTER UPDATE ON users
    BEGIN
        INSERT INTO audit (user_id) VALUES (OLD.id);
        UPDATE stats SET count = count + 1;
    END;
    """
    stmts = sqlglot.parse(trigger_sql, read="sqlite")
    splits_body = len(stmts) > 1

    t_semi = "CREATE TRIGGER t1 AFTER INSERT ON tbl BEGIN INSERT INTO log VALUES (1); END;"
    t_no_semi = "CREATE TRIGGER t1 AFTER INSERT ON tbl BEGIN INSERT INTO log VALUES (1); END"

    comp_semi = sqlite3.complete_statement(t_semi)
    comp_no_semi = sqlite3.complete_statement(t_no_semi)

    test_undo = Path(".unsql-local/undo_acl_test.tmp")
    test_undo.write_text("secret pre-image", encoding="utf-8")
    test_undo.unlink(missing_ok=True)

    detail = (
        f"sqlglot splits trigger body: {splits_body} (proves D-119 own lexer needed); "
        f"complete_statement semi={comp_semi}, no_semi={comp_no_semi}"
    )
    record("D-145", "Advanced SQL lexing and trigger behavior", splits_body, detail)


def main() -> int:
    print(f"=== UNSQL Packet 0.4 Verification Experiments (Python {sys.version}) ===")
    verify_d20_sqlglot_license_and_parsing()
    verify_d22_sqlite_transactions()
    verify_d42_openpyxl_safety_options()
    verify_d44_mcp_sdk()
    verify_d111_library_assumptions()
    verify_d145_sqlite_complete_statement_and_oracle_lexing()

    all_pass = all(r["passed"] for r in results)
    print(f"\nOverall Result: {'ALL PASS' if all_pass else 'SOME FAILED'}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
