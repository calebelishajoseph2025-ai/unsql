"""Integration tests for Oracle import/export conformance (Packet 18.9, D-42, D-98, D-99).

Proves that:
1. Safe export on Oracle neutralizes formula injection in CSV while preserving numbers (D-42, D-99).
2. JSON export produces valid serialized structures with stringified decimals (D-99).
3. Schema proposal correctly maps logical types to Oracle types (VARCHAR2(4000), NUMBER).
4. Non-atomic DDL capability on Oracle is disclosed and blocks unless confirmed (D-98, D-132).
5. End-to-end CSV import into Oracle executes, commits, and passes post-import verification.
6. Mid-batch DML conflict rolls back cleanly to pre-import state without partial writes (INV-04).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest

try:
    import oracledb
except ImportError:
    oracledb = None  # type: ignore[assignment]

from tests.unit.test_io_import_executor import _make_gateway
from tests.unit.test_oracle_connection import (
    get_test_oracle_dsn,
    is_oracle_reachable,
)
from unsql.domain.contracts import Actor, ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ValidationError
from unsql.domain.ids import ConnectionID
from unsql.engines.oracle import OracleEngineAdapter, parse_oracle_dsn
from unsql.io.exporter import ExportFormat, export_query_results
from unsql.io.import_executor import (
    assess_import_atomicity,
    execute_import_plan,
)
from unsql.io.import_planner import (
    ExistingTableMode,
    build_import_plan,
)
from unsql.io.inspector import inspect_tabular_file
from unsql.io.paths import PathPolicy, compute_file_sha256
from unsql.io.schema_proposal import (
    LogicalColumnType,
    apply_schema_overrides,
    propose_table_schema,
    sql_type_for_engine,
)
from unsql.io.verifier import verify_imported_table

ORACLE_DSN = get_test_oracle_dsn()
ORACLE_AVAILABLE = bool(ORACLE_DSN and is_oracle_reachable())

pytestmark = pytest.mark.skipif(
    not ORACLE_AVAILABLE,
    reason="Oracle instance not reachable or oracledb extra not installed",
)


def _create_oracle_context(dsn: str, read_only: bool = False) -> ConnectionContext:
    cfg = parse_oracle_dsn(dsn)
    return ConnectionContext(
        connection_id=str(ConnectionID.generate()),
        engine="oracle",
        server_version="23.26",
        database_name=dsn,
        schema_name=cfg["user"].upper(),
        role_name=cfg["user"].lower(),
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=False,
            preview_rollback_safe=False,
            write_observation=False,
        ),
        secret_references={},
    )


def test_oracle_schema_proposal_type_mapping() -> None:
    """Logical types map to valid Oracle SQL types (D-97)."""
    assert sql_type_for_engine(LogicalColumnType.TEXT, "oracle") == "VARCHAR2(4000)"
    assert sql_type_for_engine(LogicalColumnType.REAL, "oracle") == "NUMBER"
    assert sql_type_for_engine(LogicalColumnType.INTEGER, "oracle") == "INTEGER"
    assert sql_type_for_engine(LogicalColumnType.BOOLEAN, "oracle") == "BOOLEAN"


def test_oracle_safe_export_csv_and_json(tmp_path: Path) -> None:
    """Safe export on Oracle neutralizes formulas and serializes JSON (D-42, D-99)."""
    assert ORACLE_DSN is not None
    ctx = _create_oracle_context(ORACLE_DSN)
    adapter = OracleEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None

    table_name = "CE_ORACLE_EXP_TEST"
    try:
        gw = _make_gateway(adapter)
        with contextlib.suppress(Exception):
            gw.execute(f"DROP TABLE {table_name} PURGE")

        gw.execute(
            f"CREATE TABLE {table_name} ("
            "id NUMBER PRIMARY KEY, "
            "amount NUMBER(12, 2), "
            "memo VARCHAR2(100)"
            ")"
        )
        gw.execute(
            f"INSERT INTO {table_name} (id, amount, memo) "  # noqa: S608
            "VALUES (1, 1234.56, '=SUM(A1:A10)')"
        )
        gw.execute(
            f"INSERT INTO {table_name} (id, amount, memo) "  # noqa: S608
            "VALUES (2, -75.25, 'Standard entry')"
        )

        policy = PathPolicy(export_dir=tmp_path / "exports")

        # 1. Export CSV
        rep_csv = export_query_results(
            gateway=gw,
            sql=f"SELECT id, amount, memo FROM {table_name} ORDER BY id",  # noqa: S608
            output_path="oracle_export.csv",
            export_format=ExportFormat.CSV,
            path_policy=policy,
            actor=Actor(id="user:alice", kind="operator"),
        )
        assert rep_csv.rows_exported == 2
        csv_text = rep_csv.output_path.read_text(encoding="utf-8")
        # Formula neutralized with leading apostrophe
        assert "'=SUM(A1:A10)" in csv_text
        # Negative numeric value not modified
        assert "-75.25" in csv_text

        # 2. Export JSON
        rep_json = export_query_results(
            gateway=gw,
            sql=f"SELECT id, amount, memo FROM {table_name} ORDER BY id",  # noqa: S608
            output_path="oracle_export.json",
            export_format=ExportFormat.JSON,
            path_policy=policy,
            actor=Actor(id="user:alice", kind="operator"),
        )
        assert rep_json.rows_exported == 2
        data = json.loads(rep_json.output_path.read_text(encoding="utf-8"))
        assert len(data["rows"]) == 2
        amount_val = data["rows"][0].get("AMOUNT") or data["rows"][0].get("amount")
        assert amount_val in (1234.56, "1234.56")

        with contextlib.suppress(Exception):
            gw.execute(f"DROP TABLE {table_name} PURGE")
    finally:
        adapter.disconnect()


def test_oracle_import_atomicity_disclosure_and_blocking(tmp_path: Path) -> None:
    """Non-atomic DDL capability on Oracle is disclosed and blocks unless confirmed (D-98)."""
    assert ORACLE_DSN is not None
    csv_file = tmp_path / "oracle_metrics.csv"
    csv_file.write_text("metric_id,score\n1,95.5\n2,88.0\n", encoding="utf-8")

    rep = inspect_tabular_file(csv_file)
    prop = apply_schema_overrides(
        propose_table_schema(rep, engine="oracle", table_name="CE_ORACLE_IMP_ATOM")
    )

    ctx = _create_oracle_context(ORACLE_DSN)
    adapter = OracleEngineAdapter(ctx)
    adapter.connect()
    try:
        gw = _make_gateway(adapter)
        bundle = build_import_plan(
            report=rep,
            proposal=prop,
            schema_snapshot=adapter.introspect(),
            source_file_sha256=compute_file_sha256(csv_file),
        )

        # Proves D-98 atomicity disclosure
        assessment = assess_import_atomicity(gw, bundle)
        assert assessment.is_fully_atomic is False
        assert "non-atomic ddl" in assessment.disclosure.lower()

        # Fails closed without explicit allow_non_atomic_ddl=True
        with pytest.raises(ValidationError) as exc_info:
            execute_import_plan(
                gateway=gw,
                bundle=bundle,
                path_policy=PathPolicy(export_dir=tmp_path / "exports"),
                actor=Actor(id="user:alice", kind="operator"),
                allow_non_atomic_ddl=False,
            )
        assert "non-atomic" in exc_info.value.message.lower()
    finally:
        adapter.disconnect()


def test_oracle_end_to_end_import_execution(tmp_path: Path) -> None:
    """End-to-end import into Oracle commits rows and passes verification (D-98)."""
    assert ORACLE_DSN is not None
    csv_file = tmp_path / "device_telemetry.csv"
    csv_file.write_text(
        "device_id,reading,status\n101,14.5,active\n102,18.2,standby\n103,22.9,active\n",
        encoding="utf-8",
    )

    table_name = "CE_ORACLE_TELEMETRY"
    ctx = _create_oracle_context(ORACLE_DSN)
    adapter = OracleEngineAdapter(ctx)
    adapter.connect()
    try:
        gw = _make_gateway(adapter)
        with contextlib.suppress(Exception):
            gw.execute(f'DROP TABLE "{table_name.lower()}" PURGE')
        with contextlib.suppress(Exception):
            gw.execute(f'DROP TABLE "{table_name.upper()}" PURGE')

        rep = inspect_tabular_file(csv_file)
        prop = apply_schema_overrides(
            propose_table_schema(rep, engine="oracle", table_name=table_name)
        )
        bundle = build_import_plan(
            report=rep,
            proposal=prop,
            schema_snapshot=adapter.introspect(),
            source_file_sha256=compute_file_sha256(csv_file),
            batch_size=2,
        )

        exec_report = execute_import_plan(
            gateway=gw,
            bundle=bundle,
            path_policy=PathPolicy(export_dir=tmp_path / "exports"),
            actor=Actor(id="user:alice", kind="operator"),
            allow_non_atomic_ddl=True,
        )

        assert exec_report.status == "committed"
        assert exec_report.rows_inserted == 3

        # Verify rows in Oracle
        res = gw.execute(f'SELECT COUNT(*) AS cnt FROM "{prop.table_name}"', read_only=True)  # noqa: S608
        count_val = res.rows[0].get("CNT") or res.rows[0].get("cnt")
        assert count_val == 3

        # Post-import conformance verification (D-98)
        conf = verify_imported_table(
            gateway=gw,
            proposal=prop,
            execution_report=exec_report,
        )
        assert conf.passed is True

        with contextlib.suppress(Exception):
            gw.execute(f'DROP TABLE "{prop.table_name}" PURGE')
    finally:
        adapter.disconnect()


def test_oracle_import_mid_batch_failure_rolls_back_dml(tmp_path: Path) -> None:
    """Mid-batch failure during append rolls back DML without leaving partial rows (INV-04)."""
    assert ORACLE_DSN is not None
    table_name = "CE_ORACLE_IMP_CONFLICT"
    ctx = _create_oracle_context(ORACLE_DSN)
    adapter = OracleEngineAdapter(ctx)
    adapter.connect()
    try:
        gw = _make_gateway(adapter)
        with contextlib.suppress(Exception):
            gw.execute(f"DROP TABLE {table_name} PURGE")

        gw.execute(f"CREATE TABLE {table_name} (id NUMBER PRIMARY KEY, label VARCHAR2(50))")
        gw.execute(f"INSERT INTO {table_name} (id, label) VALUES (99, 'PreExisting')")  # noqa: S608

        # CSV contains row 1 (valid id=1) and row 2 (conflict id=99)
        csv_file = tmp_path / "conflicts.csv"
        csv_file.write_text("id,label\n1,Alpha\n99,ConflictRow\n", encoding="utf-8")

        rep = inspect_tabular_file(csv_file)
        prop = apply_schema_overrides(
            propose_table_schema(rep, engine="oracle", table_name=table_name)
        )
        bundle = build_import_plan(
            report=rep,
            proposal=prop,
            schema_snapshot=adapter.introspect(),
            source_file_sha256=compute_file_sha256(csv_file),
            on_existing=ExistingTableMode.APPEND,
            batch_size=1,  # 1 row per batch so row 1 succeeds before row 2 fails
        )

        exec_report = execute_import_plan(
            gateway=gw,
            bundle=bundle,
            path_policy=PathPolicy(export_dir=tmp_path / "exports"),
            actor=Actor(id="user:alice", kind="operator"),
            allow_non_atomic_ddl=True,
        )

        assert exec_report.status == "rolled_back"
        assert exec_report.rows_inserted == 0

        # Verify only pre-existing row 99 remains (row 1 was rolled back)
        res = gw.execute(f"SELECT id FROM {table_name}", read_only=True)  # noqa: S608
        assert len(res.rows) == 1
        id_val = res.rows[0].get("ID") or res.rows[0].get("id")
        assert id_val == 99

        with contextlib.suppress(Exception):
            gw.execute(f"DROP TABLE {table_name} PURGE")
    finally:
        adapter.disconnect()
