"""Traceability matrix and invariant coverage checker (D-61, D-146).

Scans PROMPT.md for the 17 non-negotiable invariants and searches tests/
for @pytest.mark.invariant("INV-XX", "negative"|"positive") annotations.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path
from typing import NamedTuple

PROMPT_FILE = Path("PROMPT.md")
TESTS_DIR = Path("tests")
MATRIX_FILE = Path("docs/phase0/traceability-matrix.md")


class Invariant(NamedTuple):
    id: str
    num: int
    title: str
    owning_phase: int


class TestMarker(NamedTuple):
    inv_id: str
    kind: str  # "negative" or "positive"
    file_path: str
    func_name: str


def parse_invariants_from_prompt() -> list[Invariant]:
    if not PROMPT_FILE.exists():
        raise FileNotFoundError(f"Missing {PROMPT_FILE}")

    text = PROMPT_FILE.read_text(encoding="utf-8")
    sec2_match = re.search(r"## 2\. Non-negotiable invariants(.*?)(?=## 3\.)", text, re.DOTALL)
    if not sec2_match:
        raise ValueError("Could not find Section 2 in PROMPT.md")

    sec2_text = sec2_match.group(1)
    pattern = re.compile(r"^\s*(\d+)\.\s+\*\*([^*]+)\*\*", re.MULTILINE)
    invariants: list[Invariant] = []

    # Read owning phases from matrix file if it exists, else default to 0
    phase_map: dict[str, int] = {}
    if MATRIX_FILE.exists():
        m_text = MATRIX_FILE.read_text(encoding="utf-8")
        for match in re.finditer(r"\|\s*`(INV-\d{2})`\s*\|\s*[^|]+\|\s*(\d+)\s*\|", m_text):
            phase_map[match.group(1)] = int(match.group(2))

    for m in pattern.finditer(sec2_text):
        num = int(m.group(1))
        title = m.group(2).strip()
        inv_id = f"INV-{num:02d}"
        phase = phase_map.get(inv_id, 0)
        invariants.append(Invariant(id=inv_id, num=num, title=title, owning_phase=phase))

    return invariants


def scan_tests_for_markers(tests_path: Path) -> list[TestMarker]:
    markers: list[TestMarker] = []
    if not tests_path.exists():
        return markers

    for py_file in tests_path.rglob("*.py"):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (SyntaxError, UnicodeDecodeError):
            continue

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    # Look for @pytest.mark.invariant("INV-XX", "kind")
                    inv_id = None
                    kind = None
                    if (
                        isinstance(decorator, ast.Call)
                        and isinstance(decorator.func, ast.Attribute)
                        and decorator.func.attr == "invariant"
                        and len(decorator.args) >= 2
                    ):
                        if isinstance(decorator.args[0], ast.Constant):
                            inv_id = str(decorator.args[0].value)
                        if isinstance(decorator.args[1], ast.Constant):
                            kind = str(decorator.args[1].value)
                    if inv_id and kind:
                        markers.append(
                            TestMarker(
                                inv_id=inv_id,
                                kind=kind,
                                file_path=str(py_file),
                                func_name=node.name,
                            )
                        )
    return markers


def generate_report(invariants: list[Invariant], markers: list[TestMarker]) -> tuple[str, bool]:
    lines: list[str] = []
    lines.append("# Invariant Coverage Report\n")
    lines.append("| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |")
    lines.append("|---|---|---:|---:|---:|---|")

    all_have_negative = True
    marker_map: dict[str, dict[str, int]] = {}
    for m in markers:
        counts = marker_map.setdefault(m.inv_id, {"negative": 0, "positive": 0})
        if m.kind in counts:
            counts[m.kind] += 1

    for inv in sorted(invariants, key=lambda x: x.num):
        counts = marker_map.get(inv.id, {"negative": 0, "positive": 0})
        neg = counts["negative"]
        pos = counts["positive"]
        has_neg = neg > 0
        if not has_neg:
            all_have_negative = False
        status = "Covered" if has_neg else "Pending"
        lines.append(
            f"| `{inv.id}` | {inv.title} | {inv.owning_phase} | {neg} | {pos} | {status} |"
        )

    covered_neg = sum(1 for inv in invariants if marker_map.get(inv.id, {}).get("negative", 0) > 0)
    summary = (
        f"\nTotal Invariants: {len(invariants)}, "
        f"Total Test Markers: {len(markers)}, "
        f"Invariants with Negative Tests: {covered_neg}/{len(invariants)}"
    )
    lines.append(summary)
    return "\n".join(lines), all_have_negative


def run_self_test() -> bool:
    print("Running traceability self-test...")
    invariants = parse_invariants_from_prompt()
    if len(invariants) != 17:
        print(f"FAILED: Expected 17 invariants from PROMPT.md, found {len(invariants)}")
        return False

    # Negative control: parse dummy test code
    dummy_code = """
import pytest

@pytest.mark.invariant("INV-01", "negative")
def test_dummy_negative():
    pass

@pytest.mark.invariant("INV-01", "positive")
def test_dummy_positive():
    pass
"""
    tree = ast.parse(dummy_code)
    test_markers: list[TestMarker] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.decorator_list:
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "invariant"
                    and len(dec.args) >= 2
                ):
                    test_markers.append(
                        TestMarker(
                            inv_id=str(dec.args[0].value),  # type: ignore[attr-defined]
                            kind=str(dec.args[1].value),  # type: ignore[attr-defined]
                            file_path="dummy.py",
                            func_name=node.name,
                        )
                    )

    if len(test_markers) != 2:
        print(f"FAILED: Expected 2 dummy markers, found {len(test_markers)}")
        return False

    report, _ = generate_report(invariants, test_markers)
    if "INV-01" not in report or "Covered" not in report:
        print("FAILED: Report generation did not reflect dummy markers")
        return False

    print("Traceability self-test PASSED (17 invariants parsed, AST marker detection verified).")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Invariant traceability checker.")
    parser.add_argument("--self-test", action="store_true", help="Run self-test negative controls")
    args = parser.parse_args(argv)

    if args.self_test and not run_self_test():
        return 1

    invariants = parse_invariants_from_prompt()
    markers = scan_tests_for_markers(TESTS_DIR)
    report, _ = generate_report(invariants, markers)
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
