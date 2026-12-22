"""Scan all artifacts, docs, evidence, and logs for real API keys and canary strings (Section P)."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def load_env_val(key_name: str) -> str | None:
    for env_file in (".env", ".env.test"):
        p = Path(env_file)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith(f"{key_name}="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    return os.environ.get(key_name)


def main() -> None:
    real_key = load_env_val("UNSQL_TEST_NVIDIA_API_KEY")
    canary = "operator-canary-text-234"

    if not real_key or len(real_key) < 10:
        print("[WARN] Real NVIDIA key not found in .env / environment; checking canary only.")
        real_key = None

    roots = [
        Path("docs/engines/access"),
        Path("docs/engines/postgres"),
        Path("docs/engines/SHARED_IMPACT_MAP.md"),
        Path("scripts"),
        Path("tests"),
    ]

    scanned_count = 0
    key_hits: list[str] = []
    canary_hits: list[str] = []

    for root in roots:
        if root.is_file():
            files = [root]
        else:
            files = [p for p in root.rglob("*") if p.is_file() and p.suffix in (".md", ".json", ".jsonl", ".csv", ".log", ".head")]

        for f in files:
            # Skip scan_artifacts.py itself to avoid self-hits on definition
            if f.name == "scan_artifacts.py":
                continue
            scanned_count += 1
            content = f.read_bytes()
            if real_key and real_key.encode("utf-8") in content:
                key_hits.append(str(f))
            if canary.encode("utf-8") in content:
                canary_hits.append(str(f))

    print(f"Artifact security scan completed: {scanned_count} files scanned.")
    print(f"  Real API key hits: {len(key_hits)}")
    print(f"  Canary hits:        {len(canary_hits)}")

    if key_hits:
        print(f"[FAIL] Real key leaked in files: {key_hits}")
    if canary_hits:
        print(f"[FAIL] Canary string found in files: {canary_hits}")

    if key_hits or canary_hits:
        sys.exit(1)

    print("[PASS] Security scan passed: 0 real key hits, 0 canary hits.")


if __name__ == "__main__":
    main()
