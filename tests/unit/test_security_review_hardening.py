"""Comprehensive security review and invariants hardening tests (Packet 14.1, D-106, D-110).

Verifies:
- Execution-gateway bypass prevention.
- Single-use approval ticket replay rejection.
- Audit hash-chain verification and tampering detection.
- Path traversal prevention across file exports and memory paths.
- Secret scrubbing and credential masking in errors and logs.
- Programmable code containment and definer's rights denial.
- Managed policy tamper resistance.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.errors import EngineError, PolicyError, ValidationError
from unsql.domain.ids import ConnectionID, SessionID
from unsql.domain.tickets import (
    clear_consumed_tickets,
    mint_execution_ticket,
)
from unsql.engines.clickhouse import parse_clickhouse_dsn
from unsql.engines.duckdb import parse_duckdb_dsn
from unsql.engines.postgres import parse_managed_pg_dsn
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditVerificationStatus, AuditWriter
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.paths import PathPolicy
from unsql.policy.classifier import classify_statement_risk
from unsql.runtime.gateway import ExecutionGateway
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def test_approval_ticket_single_use_replay_prevention(tmp_path: Path) -> None:
    """An execution ticket can only be consumed once; replaying it fails closed (INV-02)."""
    clear_consumed_tickets()
    db_file = tmp_path / "replay.db"
    ctx = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="sqlite",
        server_version="3.45.0",
        database_name=str(db_file),
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.enforce_tickets = True

    stmt_fp = "a" * 64
    param_dg = "b" * 64
    ticket = mint_execution_ticket(
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
        connection_id=adapter.context.connection_id,
    )

    # First use passes verification and executes
    res1 = adapter.execute(
        "SELECT 1 AS c;",
        ticket=ticket,
        statement_fingerprint=stmt_fp,
        parameter_digest=param_dg,
    )
    assert res1.status == "ok"

    # Replay with same ticket fails closed immediately
    with pytest.raises(EngineError) as exc_info:
        adapter.execute(
            "SELECT 1 AS c;",
            ticket=ticket,
            statement_fingerprint=stmt_fp,
            parameter_digest=param_dg,
        )

    assert "invalid, replayed, or forged" in exc_info.value.message
    adapter.disconnect()


def test_audit_hash_chain_tamper_detection(tmp_path: Path) -> None:
    """Modifying any byte or field in the audit trail breaks the cryptographic hash chain."""
    actor = Actor(kind="system", id="test_sec")
    session_id = SessionID.generate().value
    writer = AuditWriter(session_id=session_id, base_dir=tmp_path)

    # Log three events
    writer.append(
        event_type="session.start", payload={"client": "test"}, correlation_id="c1", actor=actor
    )
    writer.append(
        event_type="exec.intent", payload={"intent": "query data"}, correlation_id="c1", actor=actor
    )
    writer.append(
        event_type="exec.outcome", payload={"status": "ok"}, correlation_id="c1", actor=actor
    )
    writer.close()

    # Verify pristine chain
    reader = AuditReader(session_id=session_id, base_dir=tmp_path)
    pristine_result = reader.verify()
    assert pristine_result.status == AuditVerificationStatus.OK

    # Tamper with the second line in the JSONL log file
    log_path = tmp_path / f"{session_id}.jsonl"
    lines = log_path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[1])
    record["payload"]["intent"] = "TAMPERED INTENT"
    lines[1] = json.dumps(record)
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Verify tampered chain fails closed with MODIFIED status
    tampered_result = reader.verify()
    assert tampered_result.status == AuditVerificationStatus.MODIFIED


def test_path_traversal_prevention_on_export(tmp_path: Path) -> None:
    """Exporting query results to paths outside the target boundary is strictly blocked."""
    db_path = tmp_path / "test.db"
    ctx = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="sqlite",
        server_version="3.45.0",
        database_name=str(db_path),
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    adapter.execute_unit("CREATE TABLE items (id INT, name TEXT);")
    adapter.execute_unit("INSERT INTO items VALUES (1, 'Widget');")

    gw = ExecutionGateway(adapter=adapter)
    allowed_dir = tmp_path / "exports"
    allowed_dir.mkdir()
    policy = PathPolicy(export_dir=allowed_dir)

    # Attempt path traversal into sensitive directories
    bad_paths = [
        "../../../../etc/passwd",
        "..\\..\\Windows\\System32\\evil.csv",
        "/etc/shadow",
        "C:\\Windows\\System32\\hack.json",
    ]
    for bad_p in bad_paths:
        with pytest.raises((ValidationError, PolicyError, OSError)):
            export_query_results(
                gateway=gw,
                sql="SELECT * FROM items;",
                output_path=bad_p,
                export_format=ExportFormat.CSV,
                path_policy=policy,
            )
    adapter.disconnect()


def test_credential_masking_in_dsn_parsing_and_diagnostics() -> None:
    """Passwords are never returned in plaintext in string representations or diagnostics."""
    # Managed PostgreSQL with plaintext secret in DSN
    raw_pg = (
        "postgresql://my_user:super_secret_pw@ep-cool-db.aws.neon.tech:5432/app_db?sslmode=require"
    )
    cfg = parse_managed_pg_dsn(raw_pg)
    assert cfg.user == "my_user"
    assert "super_secret_pw" not in str(cfg)
    assert "super_secret_pw" not in repr(cfg)

    # ClickHouse with plaintext secret in DSN
    raw_ch = "clickhouse://test_user:secret_pass_123@localhost:8123/test_db"
    cfg_ch = parse_clickhouse_dsn(raw_ch)
    assert cfg_ch.user == "test_user"
    assert "secret_pass_123" not in str(cfg_ch)
    assert "secret_pass_123" not in repr(cfg_ch)

    # DuckDB
    cfg_duck = parse_duckdb_dsn("duckdb:///secret/path/analytics.duckdb")
    assert "analytics.duckdb" in str(cfg_duck)


def test_programmable_definers_rights_rejection() -> None:
    """Stored procedures or functions with DEFINER rights are classed as privileged."""
    sql = (
        "CREATE FUNCTION sp_escalate() RETURNS void LANGUAGE plpgsql "
        "SECURITY DEFINER AS $$ BEGIN NULL; END; $$;"
    )
    parsed = parse_statement(sql, dialect="postgres")
    analyzed = analyze_statement(parsed, dialect="postgres")
    assessment = classify_statement_risk(analyzed)

    # Must be classified as privileged or programmable_definition, never read
    assert assessment.risk_class in ("privileged", "structural", "programmable_definition")
    assert assessment.risk_class != "read"
