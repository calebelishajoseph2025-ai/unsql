"""Reproducible benchmark artifact bundles and SHA-256 immutability verification (Packet 8.7).

Writes and verifies an immutable directory per benchmark run containing:
- run-config.json (immutable run config, provider/model identifier, prompt version, engine)
- schema-before.json and schema-after.json (full SchemaSnapshot captures)
- event-audit-trace.json (recorded EventBus trace + hash-chained AuditRecord entries)
- check-report.json (seed verdict, plan coverage, DAG, policy/approval/audit, oracle verdict)
- presentation.md (rendered rubric presentation)
- final-database-dump.json (exhaustive final database table dump including empty tables)
- manifest.json (per-file SHA-256 digests and overall bundle SHA-256 digest)
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.benchmark.harness import BenchmarkRunReport
from tests.benchmark.rubric import evaluate_presentation_rubric, format_benchmark_presentation
from unsql.testing.benchmark import BenchmarkCase

ARTIFACT_FILES: tuple[str, ...] = (
    "run-config.json",
    "schema-before.json",
    "schema-after.json",
    "event-audit-trace.json",
    "check-report.json",
    "presentation.md",
    "final-database-dump.json",
)


@dataclass(frozen=True)
class BenchmarkArtifactBundle:
    """Metadata and loaded contents of a reproducible benchmark artifact bundle."""

    bundle_dir: Path
    bundle_sha256: str
    file_hashes: dict[str, str]
    run_config: dict[str, Any]
    schema_before: dict[str, Any]
    schema_after: dict[str, Any]
    event_audit_trace: dict[str, Any]
    check_report: dict[str, Any]
    presentation_markdown: str
    final_database_dump: dict[str, Any]


def _canonical_json_bytes(payload: Any) -> bytes:
    """Serialize payload to canonical UTF-8 JSON bytes with trailing newline."""
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export_run_artifact_bundle(
    case: BenchmarkCase,
    report: BenchmarkRunReport,
    output_dir: Path,
) -> BenchmarkArtifactBundle:
    """Write a complete, reproducible, SHA-256 manifest-protected benchmark artifact bundle."""
    bundle_dir = output_dir / f"{report.case_id}_{report.variant_id}_{report.engine}"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    variant = next(
        (v for v in case.variants if v.variant_id == report.variant_id),
        case.variants[0],
    )
    run_config: dict[str, Any] = {
        "case_id": report.case_id,
        "variant_id": report.variant_id,
        "family": case.family.value,
        "engine": report.engine,
        "provider_id": report.provider_id,
        "model_id": report.model_id,
        "prompt_version": report.prompt_version,
        "prompt_text": variant.prompt_text,
        "noise_applied": [op.value for op in variant.operators],
        "commitment_digest": variant.semantic_equivalence_hash,
        "session_id": report.session_id,
        "turn_id": report.turn_id,
        "execution_mode": "ask-on-mutation",
    }

    schema_before = dict(report.before_snapshot)
    schema_after = dict(report.after_snapshot)

    event_audit_trace: dict[str, Any] = {
        "session_id": report.session_id,
        "turn_id": report.turn_id,
        "audit_chain_verified": report.audit_chain_verified,
        "audit_events_count": report.audit_events_count,
        "recorded_events": report.recorded_events,
        "audit_records": report.audit_records,
    }

    presentation_md = format_benchmark_presentation(case, report)
    rubric_eval = evaluate_presentation_rubric(case, report, presentation_md)

    check_report: dict[str, Any] = {
        "passed": report.passed,
        "seed_verdict": dataclasses.asdict(report.seed_verdict),
        "plan_coverage_passed": report.plan_coverage_passed,
        "dag_valid": report.dag_valid,
        "policy_checks_passed": report.policy_checks_passed,
        "approval_checks_passed": report.approval_checks_passed,
        "audit_chain_verified": report.audit_chain_verified,
        "oracle_verdict": dataclasses.asdict(report.oracle_verdict),
        "rubric_passed": rubric_eval.structural_passed,
        "before_schema_fingerprint": report.before_schema_fingerprint,
        "after_schema_fingerprint": report.after_schema_fingerprint,
        "step_evidence": [dataclasses.asdict(ev) for ev in report.step_evidence],
        "failures": list(report.failures),
    }

    final_database_dump: dict[str, Any] = {
        "engine": report.engine,
        "after_schema_fingerprint": report.after_schema_fingerprint,
        "table_row_counts": {
            tbl: len(rows) for tbl, rows in sorted(report.final_table_enumeration.items())
        },
        "tables": report.final_table_enumeration,
    }

    raw_files: dict[str, bytes] = {
        "run-config.json": _canonical_json_bytes(run_config),
        "schema-before.json": _canonical_json_bytes(schema_before),
        "schema-after.json": _canonical_json_bytes(schema_after),
        "event-audit-trace.json": _canonical_json_bytes(event_audit_trace),
        "check-report.json": _canonical_json_bytes(check_report),
        "presentation.md": presentation_md.encode("utf-8"),
        "final-database-dump.json": _canonical_json_bytes(final_database_dump),
    }

    file_hashes: dict[str, str] = {}
    for filename in ARTIFACT_FILES:
        content = raw_files[filename]
        (bundle_dir / filename).write_bytes(content)
        file_hashes[filename] = _sha256_bytes(content)

    bundle_sha256 = _sha256_bytes(_canonical_json_bytes(file_hashes))
    manifest_payload = {
        "bundle_sha256": bundle_sha256,
        "files": file_hashes,
    }
    (bundle_dir / "manifest.json").write_bytes(_canonical_json_bytes(manifest_payload))

    return BenchmarkArtifactBundle(
        bundle_dir=bundle_dir,
        bundle_sha256=bundle_sha256,
        file_hashes=file_hashes,
        run_config=run_config,
        schema_before=schema_before,
        schema_after=schema_after,
        event_audit_trace=event_audit_trace,
        check_report=check_report,
        presentation_markdown=presentation_md,
        final_database_dump=final_database_dump,
    )


def verify_artifact_bundle_immutability(bundle_dir: Path) -> tuple[bool, list[str]]:
    """Verify all required artifact files exist and match their recorded SHA-256 digests."""
    errors: list[str] = []
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.exists():
        return False, ["Missing manifest.json"]

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"Invalid manifest.json: {exc}"]

    recorded_hashes: dict[str, str] = manifest.get("files", {})
    for filename in ARTIFACT_FILES:
        file_path = bundle_dir / filename
        if not file_path.exists():
            errors.append(f"Missing required artifact file: {filename}")
            continue
        actual_hash = _sha256_bytes(file_path.read_bytes())
        expected_hash = recorded_hashes.get(filename)
        if actual_hash != expected_hash:
            errors.append(
                f"SHA-256 mismatch for {filename}: expected {expected_hash}, got {actual_hash}"
            )

    expected_bundle_hash = _sha256_bytes(_canonical_json_bytes(recorded_hashes))
    if manifest.get("bundle_sha256") != expected_bundle_hash:
        errors.append("Manifest bundle_sha256 does not match files table")

    return not errors, errors


def load_run_artifact_bundle(bundle_dir: Path) -> BenchmarkArtifactBundle:
    """Verify and load an exported benchmark artifact bundle from disk."""
    ok, errors = verify_artifact_bundle_immutability(bundle_dir)
    if not ok:
        raise ValueError(f"Artifact bundle integrity check failed: {'; '.join(errors)}")

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    return BenchmarkArtifactBundle(
        bundle_dir=bundle_dir,
        bundle_sha256=manifest["bundle_sha256"],
        file_hashes=manifest["files"],
        run_config=json.loads((bundle_dir / "run-config.json").read_text(encoding="utf-8")),
        schema_before=json.loads((bundle_dir / "schema-before.json").read_text(encoding="utf-8")),
        schema_after=json.loads((bundle_dir / "schema-after.json").read_text(encoding="utf-8")),
        event_audit_trace=json.loads(
            (bundle_dir / "event-audit-trace.json").read_text(encoding="utf-8")
        ),
        check_report=json.loads((bundle_dir / "check-report.json").read_text(encoding="utf-8")),
        presentation_markdown=(bundle_dir / "presentation.md").read_text(encoding="utf-8"),
        final_database_dump=json.loads(
            (bundle_dir / "final-database-dump.json").read_text(encoding="utf-8")
        ),
    )
