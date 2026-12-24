"""Tests for diagnostics, audit retention, and telemetry invariants (D-107, Packets 14.6 & 14.7)."""

from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path
from unittest.mock import patch

from unsql.audit.purge import purge_audit_session
from unsql.cli import run_cli
from unsql.config.loader import load_config
from unsql.diagnostics.doctor import collect_doctor_report, format_doctor_report
from unsql.domain.contracts import Actor


def test_doctor_diagnostics_collection(tmp_path: Path) -> None:
    """Doctor report accurately reflects directories and installed drivers without error."""
    report = collect_doctor_report(base_data_dir=tmp_path)
    assert report.unsql_version == "0.1.0"
    assert report.ready is True

    # Check driver entries
    engine_names = {d.engine for d in report.drivers}
    sqlite = next(d for d in report.drivers if d.engine == "sqlite")
    assert sqlite.version == sqlite3.sqlite_version
    assert "postgres" in engine_names
    assert "duckdb" in engine_names
    assert "clickhouse" in engine_names
    assert "oracle" in engine_names
    assert "mssql" in engine_names
    assert "db2" in engine_names

    # Check directories
    dir_names = {d.name for d in report.directories}
    assert "user_data" in dir_names
    assert "audit" in dir_names
    assert "exports" in dir_names

    # Check metrics
    assert "recorded_audit_sessions_count" in report.metrics
    assert report.metrics["telemetry_enabled"] is False


def test_doctor_cli_text_and_json(tmp_path: Path) -> None:
    """'unsql doctor' CLI supports both text and json outputs."""
    with patch("unsql.cli.get_default_user_data_dir", return_value=tmp_path):
        code, out, err = run_cli(["doctor"])
        assert code == 0
        assert "UNSQL Doctor — System Readiness & Health" in out
        assert "Database Engine Drivers:" in out
        assert "sqlite" in out
        assert err == ""

        code_json, out_json, err_json = run_cli(["doctor", "--format", "json"])
        assert code_json == 0
        parsed = json.loads(out_json)
        assert parsed["unsql_version"] == "0.1.0"
        assert parsed["ready"] is True
        assert len(parsed["drivers"]) >= 9
        assert err_json == ""


def test_doctor_zero_secrets_leakage(monkeypatch, tmp_path: Path) -> None:
    """Doctor report never leaks passwords, auth tokens, or secret keys from env or config."""
    canary_secret = "super_secret_password_12345"  # noqa: S105
    monkeypatch.setenv("UNSQL_TEST_PG_DSN", f"postgresql://user:{canary_secret}@localhost/db")
    monkeypatch.setenv("UNSQL_TEST_ORACLE_PASSWORD", canary_secret)

    with patch("unsql.cli.get_default_user_data_dir", return_value=tmp_path):
        code, out, _ = run_cli(["doctor"])
        assert code == 0
        assert canary_secret not in out

        code_j, out_j, _ = run_cli(["doctor", "--format", "json"])
        assert code_j == 0
        assert canary_secret not in out_j


def test_audit_purge_session_lifecycle(tmp_path: Path) -> None:
    """Purging an audit session deletes files and records a verifiable tombstone."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True)
    sess_id = "ses_01HZXTESTPURGESESSION0001"
    log_file = audit_dir / f"{sess_id}.jsonl"
    head_file = audit_dir / f"{sess_id}.head"

    log_file.write_text('{"event_type": "session.start"}\n', encoding="utf-8")
    head_file.write_text("0123456789abcdef", encoding="utf-8")

    actor = Actor(kind="operator", id="tester")
    result = purge_audit_session(
        session_id=sess_id,
        audit_dir=audit_dir,
        reason="GDPR right to erasure compliance test",
        actor=actor,
        timestamp="2026-11-09T12:00:00Z",
    )

    assert result.deleted is True
    assert not log_file.exists()
    assert not head_file.exists()
    assert result.tombstone_hash is not None

    # Verify tombstone appended to _deleted.jsonl
    tombstone_log = audit_dir / "_deleted.jsonl"
    assert tombstone_log.exists()
    lines = tombstone_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    tombstone_entry = json.loads(lines[0])
    assert tombstone_entry["session_id"] == sess_id
    assert tombstone_entry["reason"] == "GDPR right to erasure compliance test"
    assert tombstone_entry["record_type"] == "audit.session_purged"
    assert tombstone_entry["tombstone_hash"] == result.tombstone_hash


def test_audit_purge_cli(tmp_path: Path) -> None:
    """'unsql audit purge' command functions via CLI runner."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True)
    sess_id = "ses_01HZXTESTPURGESESSION0002"
    log_file = audit_dir / f"{sess_id}.jsonl"
    log_file.write_text('{"event_type": "session.start"}\n', encoding="utf-8")

    with patch("unsql.cli.get_default_user_data_dir", return_value=tmp_path):
        code, out, _err = run_cli(["audit", "purge", sess_id, "--reason", "Test CLI purge"])
        assert code == 0
        assert "OK: Successfully purged session" in out
        assert not log_file.exists()

        # Re-purging should cleanly fail because file does not exist
        code2, _out2, err2 = run_cli(["audit", "purge", sess_id])
        assert code2 == 1
        assert "Purge failed" in err2


def test_telemetry_configuration_and_zero_network_calls() -> None:
    """telemetry.enabled is accepted in config (D-107) and makes zero external network calls."""
    # Verify loader accepts telemetry block without schema error
    cfg = load_config(overrides={"telemetry": {"enabled": True}})
    assert cfg.get("telemetry.enabled") is True

    # Intercept socket.create_connection and socket.socket.connect to prove zero network activity
    network_calls: list[str] = []

    orig_connect = socket.socket.connect

    def mock_connect(self, address):
        network_calls.append(str(address))
        return orig_connect(self, address)

    with patch.object(socket.socket, "connect", side_effect=mock_connect):
        report = collect_doctor_report()
        text = format_doctor_report(report)
        assert len(text) > 0
        assert len(network_calls) == 0, f"Unexpected outbound network calls: {network_calls}"
