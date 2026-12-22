"""Unit tests for Packet 8.7: Reproducible benchmark artifact bundles."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.benchmark.artifacts import (
    ARTIFACT_FILES,
    export_run_artifact_bundle,
    load_run_artifact_bundle,
    verify_artifact_bundle_immutability,
)
from tests.benchmark.harness import BenchmarkEvaluationHarness
from tests.unit.test_sqlite_adapter import make_context
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.testing.benchmark import load_benchmark_corpus

CASES_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "cases"


@pytest.mark.invariant("INV-10", "positive")
def test_export_and_load_reproducible_artifact_bundle(tmp_path: Path) -> None:
    """Verify artifact bundle exports all 7 required files and verifies SHA-256 immutability."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    harness = BenchmarkEvaluationHarness(provider_id="fixture", model_id="unsql-deterministic-v1")

    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        report = harness.run_case(flagship, adapter, variant=flagship.variants[0])
        bundle = export_run_artifact_bundle(flagship, report, tmp_path)

        # Verify all files exist on disk
        assert (bundle.bundle_dir / "manifest.json").exists()
        for fname in ARTIFACT_FILES:
            assert (bundle.bundle_dir / fname).exists()

        # Verify immutability check passes and round-trip load succeeds
        ok, errors = verify_artifact_bundle_immutability(bundle.bundle_dir)
        assert ok is True
        assert errors == []

        loaded = load_run_artifact_bundle(bundle.bundle_dir)
        assert loaded.bundle_sha256 == bundle.bundle_sha256
        assert loaded.run_config["provider_id"] == "fixture"
        assert loaded.run_config["model_id"] == "unsql-deterministic-v1"
        assert loaded.run_config["prompt_version"] == "1.0.0"
        assert loaded.schema_before["schema_fingerprint"] == report.before_schema_fingerprint
        assert loaded.schema_after["schema_fingerprint"] == report.after_schema_fingerprint
        assert loaded.event_audit_trace["audit_chain_verified"] is True
        assert len(loaded.event_audit_trace["audit_records"]) == report.audit_events_count
        assert loaded.check_report["passed"] is True
        assert loaded.final_database_dump["table_row_counts"]["archived_orders"] == 0
        assert loaded.final_database_dump["table_row_counts"]["orders"] == 4
        assert "## 5. Exhaustive Final Table Enumeration" in loaded.presentation_markdown
        assert "## 6. Verification & Audit Summary" in loaded.presentation_markdown
    finally:
        adapter.disconnect()


@pytest.mark.invariant("INV-10", "negative")
def test_artifact_bundle_detects_tampering_or_missing_files(tmp_path: Path) -> None:
    """Verify modifying or deleting any file in the artifact bundle fails SHA-256 verification."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    harness = BenchmarkEvaluationHarness()

    adapter = SqliteEngineAdapter(make_context(":memory:"))
    adapter.connect()
    try:
        report = harness.run_case(flagship, adapter)
        bundle = export_run_artifact_bundle(flagship, report, tmp_path)

        # Tamper with final-database-dump.json
        dump_path = bundle.bundle_dir / "final-database-dump.json"
        original_bytes = dump_path.read_bytes()
        dump_path.write_text('{"tampered": true}\n', encoding="utf-8")

        ok, errors = verify_artifact_bundle_immutability(bundle.bundle_dir)
        assert ok is False
        assert any("SHA-256 mismatch for final-database-dump.json" in e for e in errors)
        with pytest.raises(ValueError, match="Artifact bundle integrity check failed"):
            load_run_artifact_bundle(bundle.bundle_dir)

        # Restore and delete schema-after.json
        dump_path.write_bytes(original_bytes)
        (bundle.bundle_dir / "schema-after.json").unlink()
        ok2, errors2 = verify_artifact_bundle_immutability(bundle.bundle_dir)
        assert ok2 is False
        assert any("Missing required artifact file: schema-after.json" in e for e in errors2)
    finally:
        adapter.disconnect()
