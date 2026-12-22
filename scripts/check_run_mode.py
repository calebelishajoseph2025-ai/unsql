"""Search contract documents for stale stop-and-wait wording (Packet 0.9, D-162)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

TARGET_FILES = [
    Path("docs/DECISIONS.md"),
    Path("README.md"),
    Path("ROADMAP.md"),
    Path("AGENT-PROMPT.md"),
]

SUSPECT_PATTERNS = [
    re.compile(r"wait\s+for\s+[\"']?continue[\"']?", re.IGNORECASE),
    re.compile(r"wait\s+for\s+(?:the\s+)?owner", re.IGNORECASE),
    re.compile(r"stop\s+and\s+wait", re.IGNORECASE),
    re.compile(r"stops?\s+at\s+a\s+phase\s+end", re.IGNORECASE),
    re.compile(r"end\s+(?:its|your)\s+turn\s+between\s+phases", re.IGNORECASE),
]


def scan_file(path: Path) -> list[tuple[int, str, str, bool]]:
    """Scan file for suspect phrases and classify as legitimate or stale."""
    findings = []
    content = path.read_text(encoding="utf-8")
    lines = content.splitlines()

    for i, line in enumerate(lines, start=1):
        for pat in SUSPECT_PATTERNS:
            match = pat.search(line)
            if match:
                # Look at a window of 12 lines before and after for context
                context_start = max(0, i - 12)
                context_end = min(len(lines), i + 4)
                context = " ".join(lines[context_start:context_end]).lower()

                # Check for negation or historical context / explanation in local context
                is_negated = any(
                    neg in context
                    for neg in [
                        "do not",
                        "does not",
                        "never",
                        "supersedes",
                        "no longer",
                        "stop only",
                        "without waiting",
                        "confirm that",
                        "older wording",
                    ]
                )
                is_owner_cmd = "`continue`" in line and "resume" in context
                is_stale = not (is_negated or is_owner_cmd)
                findings.append((i, match.group(0), line.strip(), is_stale))
    return findings


def main() -> int:
    stale_found = False
    print("Scanning contract files for stop-and-wait wording (D-162 / Packet 0.9)...")
    for path in TARGET_FILES:
        print(f"\n--- {path} ---")
        findings = scan_file(path)
        if not findings:
            print("  No suspect patterns found.")
            continue
        for lineno, matched, line, is_stale in findings:
            status = "STALE INSTRUCTION" if is_stale else "OK (continuous rule / description)"
            print(f"  Line {lineno} [{matched}]: {status}\n    {line}")
            if is_stale:
                stale_found = True

    if stale_found:
        print("\nERROR: Stale stop-and-wait wording found that contradicts D-162.")
        return 1

    print("\nSUCCESS: All contract documents confirmed compliant with continuous run mode (D-162).")
    print("No stale wording tells the agent to stop and wait for 'continue' at a phase end.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
