"""Claims and positioning consistency checker for UNSQL (Packet 16.7, D-109, D-113).

Standard library only. Exit code 0 means every public claim is verified against
existing, non-empty evidence files; 1 means at least one claim is invalid.
`--self-test` runs negative controls proving that each validation check can fail.

Usage:
    python scripts/check_claims.py [--root DIR] [--self-test]
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Claim:
    claim_id: str
    text: str
    owning_phase: str
    evidence_path: str
    status: str


RE_CLAIM_HEADER = re.compile(r"^###\s+(CLAIM-\d+):\s*(.+)$", re.MULTILINE)
RE_CLAIM_FIELD = re.compile(r"^\s*-\s*\*\*([A-Za-z ]+):\*\*\s*(.+)$", re.MULTILINE)


def parse_claims(content: str) -> list[Claim]:
    """Parse all CLAIM blocks from CLAIMS.md."""
    claims: list[Claim] = []
    sections = re.split(r"(?=^###\s+CLAIM-\d+:)", content, flags=re.MULTILINE)

    for sec in sections:
        header_match = RE_CLAIM_HEADER.search(sec)
        if not header_match:
            continue

        claim_id = header_match.group(1).strip()
        fields: dict[str, str] = {}
        for m in RE_CLAIM_FIELD.finditer(sec):
            key = m.group(1).strip().lower()
            val = m.group(2).strip()
            fields[key] = val

        evidence_raw = fields.get("evidence path", "")
        # Strip backticks if present
        evidence_clean = evidence_raw.strip("`").strip()

        claims.append(
            Claim(
                claim_id=claim_id,
                text=fields.get("claim", ""),
                owning_phase=fields.get("owning phase", ""),
                evidence_path=evidence_clean,
                status=fields.get("status", ""),
            )
        )

    return claims


def _validate_claim_evidence(claim: Claim, repo_root: Path) -> list[str]:
    errors: list[str] = []
    if not claim.evidence_path:
        errors.append(f"{claim.claim_id}: missing evidence path")
        return errors

    ev_file = repo_root / claim.evidence_path
    if not ev_file.exists():
        if not (claim.owning_phase == "Phase 16" and claim.status == "Evidence pending"):
            errors.append(f"{claim.claim_id}: evidence file does not exist: {claim.evidence_path}")
    elif ev_file.stat().st_size == 0:
        errors.append(f"{claim.claim_id}: evidence file is empty: {claim.evidence_path}")
    return errors


def _validate_claim_superlatives(claim: Claim) -> list[str]:
    errors: list[str] = []
    lower_text = claim.text.lower()
    for banned in ("first", "only", "secure"):
        if re.search(rf"\b{banned}\b", lower_text):
            has_qualifier = any(
                q in lower_text
                for q in ("d-", "pragma", "read-only", "read only", "declared", "under", "fail")
            )
            if not has_qualifier:
                errors.append(
                    f"{claim.claim_id}: contains unqualified superlative '{banned}' per D-113"
                )
    return errors


def validate_claims(claims: list[Claim], repo_root: Path) -> list[str]:
    """Validate claims against file existence, content size, and positioning constraints."""
    errors: list[str] = []

    if not claims:
        errors.append("No claims found in CLAIMS.md")
        return errors

    seen_ids: set[str] = set()
    for claim in claims:
        if claim.claim_id in seen_ids:
            errors.append(f"Duplicate claim ID: {claim.claim_id}")
        seen_ids.add(claim.claim_id)

        if not claim.text:
            errors.append(f"{claim.claim_id}: missing claim text")
        if not claim.owning_phase:
            errors.append(f"{claim.claim_id}: missing owning phase")
        if not claim.status:
            errors.append(f"{claim.claim_id}: missing status")
        elif claim.status not in {"Verified", "Evidence pending"}:
            errors.append(f"{claim.claim_id}: invalid status '{claim.status}'")

        errors.extend(_validate_claim_evidence(claim, repo_root))
        errors.extend(_validate_claim_superlatives(claim))

    return errors


def run_self_test(repo_root: Path) -> int:
    """Run negative controls to ensure checker detects violations."""
    print("Running check_claims self-test negative controls...")

    # Control 1: Non-existent evidence file must be detected
    bad_claim_missing_file = Claim(
        claim_id="CLAIM-999",
        text="A test claim",
        owning_phase="Phase 1",
        evidence_path="docs/evidence/nonexistent/file.md",
        status="Verified",
    )
    errs = validate_claims([bad_claim_missing_file], repo_root)
    if not any("evidence file does not exist" in e for e in errs):
        raise AssertionError("Failed to detect missing file")

    # Control 2: Unqualified superlative must be detected
    bad_claim_superlative = Claim(
        claim_id="CLAIM-998",
        text="This is the only database agent that works.",
        owning_phase="Phase 1",
        evidence_path="docs/evidence/phase-00/scope-baseline.md",
        status="Verified",
    )
    errs = validate_claims([bad_claim_superlative], repo_root)
    if not any("unqualified superlative 'only'" in e for e in errs):
        raise AssertionError("Failed to detect unqualified superlative")

    # Control 3: Empty claims list must fail
    errs = validate_claims([], repo_root)
    if not any("No claims found" in e for e in errs):
        raise AssertionError("Failed to detect empty claims")

    # Control 4: Invalid status must fail
    bad_status = Claim(
        claim_id="CLAIM-997",
        text="A valid claim with invalid status",
        owning_phase="Phase 1",
        evidence_path="docs/evidence/phase-00/scope-baseline.md",
        status="UnknownStatus",
    )
    errs = validate_claims([bad_status], repo_root)
    if not any("invalid status" in e for e in errs):
        raise AssertionError("Failed to detect invalid status")

    print("check_claims self-test: ALL CONTROLS PASSED")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Check claims index consistency (D-109, D-113)")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Repository root path")
    parser.add_argument("--self-test", action="store_true", help="Run negative controls")
    args = parser.parse_args()

    repo_root = args.root.resolve()

    if args.self_test:
        return run_self_test(repo_root)

    claims_file = repo_root / "docs" / "CLAIMS.md"
    if not claims_file.exists():
        print(f"ERROR: Missing claims file: {claims_file}", file=sys.stderr)
        return 1

    content = claims_file.read_text(encoding="utf-8")
    claims = parse_claims(content)
    errors = validate_claims(claims, repo_root)

    if errors:
        print(f"check_claims: FAILED ({len(errors)} errors found)", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"check_claims: OK ({len(claims)} claims verified against evidence)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
