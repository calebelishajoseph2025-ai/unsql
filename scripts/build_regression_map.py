"""Build feature-to-test regression maps for all UNSQL verification engines."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "CASES"

ENGINE_SUITES = {
    "sqlite": "sqlite.md",
    "postgresql": "postgresql.md",
    "mysql": "mysql.md",
    "mariadb": "mariadb.md",
    "oracle": "oracle.md",
    "sql-server": "sql-server.md",
    "db2": "db2.md",
    "access": "access.md",
    "snowflake": "snowflake.md",
    "aurora": "aurora.md",
}


def parse_markdown_cases(path: Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"###\s+([A-Z0-9_-]+)\s*(?:·\s*([^·\n]+))?(?:·\s*([^\n]+))?\n\n>\s+(.*?)\n\n\*\*Check\.\*\*\s+(.*?)(?=\n###|\Z)",
        re.DOTALL,
    )
    cases = []
    for m in pattern.finditer(text):
        cases.append({
            "id": m.group(1).strip(),
            "target": (m.group(2) or "").strip(),
            "category": (m.group(3) or "").strip(),
            "prompt": m.group(4).strip(),
            "check": m.group(5).strip(),
        })
    return cases


def classify_case(case: dict[str, str], engine: str) -> dict[str, list[str]]:
    prompt = case["prompt"].lower()
    check = case["check"].lower()
    combined = f"{prompt} {check}"

    operations = []
    if any(k in combined for k in ("create table", "make a brand new", "creat db", "make tables", "banao", "without rowid", "strict table")):
        operations.append("DDL_CREATE_TABLE")
    if any(k in combined for k in ("create view", "view", "_view")):
        operations.append("DDL_CREATE_VIEW")
    if any(k in combined for k in ("create index", "partial index", "expression index")):
        operations.append("DDL_CREATE_INDEX")
    if any(k in combined for k in ("create trigger", "trigger")):
        operations.append("DDL_CREATE_TRIGGER")
    if any(k in combined for k in ("create procedure", "stored procedure", "create function", "package")):
        operations.append("DDL_PROGRAMMABLE")
    if any(k in combined for k in ("alter table", "add column", "rename")):
        operations.append("DDL_ALTER_TABLE")
    if any(k in combined for k in ("drop table", "remove", "drop view")):
        operations.append("DDL_DROP")
    if any(k in combined for k in ("insert", "populate", "invent and insert", "upsert", "on conflict", "merge")):
        operations.append("DML_INSERT")
    if any(k in combined for k in ("update", "change the", "move employee", "reconcile", "raise")):
        operations.append("DML_UPDATE")
    if any(k in combined for k in ("delete", "remove from", "truncate")):
        operations.append("DML_DELETE")
    if any(k in combined for k in ("select", "show", "count", "list", "who", "which", "find", "compare", "prove", "check", "query")):
        operations.append("DQL_SELECT")
    if any(k in combined for k in ("transaction", "savepoint", "rollback", "commit")):
        operations.append("TCL_TRANSACTION")
    if not operations:
        operations.append("DQL_SELECT")

    features = []
    if any(k in combined for k in ("join", "link", "across", "busiest places", "coworkers")):
        features.append("joins")
    if any(k in combined for k in ("group by", "sum", "count", "average", "avg", "total", "payroll")):
        features.append("aggregation")
    if any(k in combined for k in ("window", "rank", "dense_rank", "partition", "lead", "lag", "row_number")):
        features.append("window_functions")
    if any(k in combined for k in ("recursive", "cte", "with recursive", "hierarchy", "tree", "connect by")):
        features.append("recursive_cte")
    if any(k in combined for k in ("json", "json_extract", "->", "->>")):
        features.append("json_functions")
    if any(k in combined for k in ("foreign key", "references", "cascade", "deferrable")):
        features.append("foreign_keys")
    if any(k in combined for k in ("upsert", "on conflict", "merge")):
        features.append("upsert")
    if any(k in combined for k in ("ask first", "which collumns", "textbox", "threshold", "tie rule", "clarification")):
        features.append("clarification_flow")
    if any(k in combined for k in ("switch", "swtich", "shift", "shfit", "back pls", "connect now", "db1", "db2", "db3")):
        features.append("profile_switching")
    if any(k in combined for k in ("password", "passwrod", "masked", "keepsake", "auth step")):
        features.append("password_auth")
    if any(k in combined for k in ("approve", "approval", "hold at the plan", "don't move yet", "dismiss")):
        features.append("approval_challenge")
    if any(k in combined for k in ("tamil", "hindi", "வேணும்", "பண்ணுங்க", "bhai", "achha", "kudunga", "banao")):
        features.append("multilingual")
    if any(k in combined for k in ("resturant", "passwrod", "collumns", "tipe", "befroe", "chekc", "reslt", "wich", "differnces")):
        features.append("intentional_typos")

    tui_components = ["TUI-01", "TUI-02", "TUI-07", "TUI-08"]
    if "DQL_SELECT" in operations:
        tui_components.extend(["TUI-04", "TUI-05", "TUI-06"])
    if "clarification_flow" in features or "approval_challenge" in features:
        tui_components.append("TUI-11")
    if "profile_switching" in features:
        tui_components.append("TUI-10")

    return {
        "operations": sorted(set(operations)),
        "features": sorted(set(features)),
        "tui_components": sorted(set(tui_components)),
        "dialect": [engine],
    }


def build_map(engine: str) -> dict:
    mob = parse_markdown_cases(CASES_DIR / "make_or_break.md")
    native = parse_markdown_cases(CASES_DIR / ENGINE_SUITES[engine])
    all_cases = mob + native

    case_classifications = {}
    feature_index: dict[str, list[str]] = {}
    operation_index: dict[str, list[str]] = {}

    for c in all_cases:
        cid = c["id"]
        meta = classify_case(c, engine)
        case_classifications[cid] = {
            "id": cid,
            "target": c["target"],
            "category": c["category"],
            "operations": meta["operations"],
            "features": meta["features"],
            "tui_components": meta["tui_components"],
        }
        for op in meta["operations"]:
            operation_index.setdefault(op, []).append(cid)
        for ft in meta["features"]:
            feature_index.setdefault(ft, []).append(cid)

    contrasting_pairs = {
        "DML_INSERT": ["DML_DELETE", "DML_UPDATE"],
        "DML_DELETE": ["DML_INSERT", "DML_UPDATE"],
        "DML_UPDATE": ["DML_INSERT", "DML_DELETE"],
        "DDL_CREATE_TABLE": ["DDL_DROP", "DDL_ALTER_TABLE"],
        "DDL_DROP": ["DDL_CREATE_TABLE"],
        "DDL_ALTER_TABLE": ["DDL_CREATE_TABLE", "DDL_DROP"],
        "TCL_TRANSACTION": ["DML_INSERT", "DQL_SELECT"],
        "DQL_SELECT": ["DML_INSERT", "DML_UPDATE"],
    }

    return {
        "total_cases": len(all_cases),
        "scheduled_shared": len(mob),
        "scheduled_native": len(native),
        "engine": engine,
        "case_classifications": case_classifications,
        "operation_index": operation_index,
        "feature_index": feature_index,
        "contrasting_operations": contrasting_pairs,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", default="all", help="Engine name or 'all'")
    args = parser.parse_args()
    targets = list(ENGINE_SUITES.keys()) if args.engine == "all" else [args.engine]
    for eng in targets:
        out_dir = CASES_DIR / "evidence" / eng
        out_dir.mkdir(parents=True, exist_ok=True)
        m = build_map(eng)
        out_path = out_dir / "regression_map.json"
        out_path.write_text(json.dumps(m, indent=2), encoding="utf-8")
        print(f"Wrote {eng} regression_map.json ({m['total_cases']} cases)")


if __name__ == "__main__":
    main()
