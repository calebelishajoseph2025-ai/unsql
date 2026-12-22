"""Unit and integration tests for Packet 9.5 — Atomicity and Recovery (D-98, INV-02, INV-04)."""

from __future__ import annotations

import datetime
from pathlib import Path

import openpyxl  # type: ignore[import-untyped]
import pytest

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import Actor, ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ValidationError
from unsql.domain.ids import generate_id
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.io.import_executor import (
    ImportExecutionReport,
    assess_import_atomicity,
    execute_import_plan,
)
from unsql.io.import_planner import (
    ExistingTableMode,
    RowErrorPolicy,
    build_import_plan,
)
from unsql.io.inspector import InspectionLimits, inspect_tabular_file
from unsql.io.paths import PathPolicy, compute_file_sha256
from unsql.io.schema_proposal import apply_schema_overrides, propose_table_schema
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.runtime.gateway import ExecutionGateway


def _make_sqlite_context(db_path: str, *, transactional_ddl: bool = True) -> ConnectionContext:
    return ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=transactional_ddl,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


def _make_gateway(
    adapter: SqliteEngineAdapter | PostgresEngineAdapter,
    audit_writer: AuditWriter | None = None,
) -> ExecutionGateway:
    approver = InjectableApprovalBroker(default_decision=True)
    return ExecutionGateway(
        adapter,
        mode="ask-on-mutation",
        approval_broker=ApprovalBroker(provider=approver),
        audit_writer=audit_writer,
        session_id=audit_writer.session_id if audit_writer else generate_id("ses_"),
    )


class TestImportExecutorAtomicityAndRecovery:
    """Tests for end-to-end CSV/XLSX imports, atomic rollback, and non-atomic disclosure."""

    def test_mixed_type_csv_and_xlsx_import_into_sqlite_with_rejected_rows_file(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "metrics.csv"
        csv_path.write_text(
            "metric_id,score,active,recorded_on\n"
            "1,98.5,true,2026-03-01\n"
            "2,87.0,false,2026-03-02\n"
            "bad_int,50.0,true,2026-03-03\n"
            "3,91.25,yes,2026-03-04\n",
            encoding="utf-8",
        )
        # First 2 rows sampled -> metric_id inferred as INTEGER; row 3 has 'bad_int'
        rep = inspect_tabular_file(csv_path, limits=InspectionLimits(sample_rows=2))
        prop = apply_schema_overrides(propose_table_schema(rep, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "imp.db")))
        adapter.connect()
        try:
            export_dir = tmp_path / "exports"
            policy = PathPolicy(export_dir=export_dir)
            audit_dir = tmp_path / "audit"
            sid = generate_id("ses_")

            with AuditWriter(sid, audit_dir) as writer:
                gw = _make_gateway(adapter, writer)
                bundle = build_import_plan(
                    report=rep,
                    proposal=prop,
                    schema_snapshot=adapter.introspect(),
                    source_file_sha256=sha,
                    on_row_error=RowErrorPolicy.REJECT,
                    batch_size=2,
                )
                exec_report = execute_import_plan(
                    gateway=gw,
                    bundle=bundle,
                    path_policy=policy,
                    actor=Actor(id="user:alice", kind="operator"),
                )

            assert isinstance(exec_report, ImportExecutionReport)
            assert exec_report.status == "committed"
            assert exec_report.rows_read == 4
            assert exec_report.rows_inserted == 3
            assert exec_report.rows_rejected == 1
            assert exec_report.rejected_rows_file is not None
            assert exec_report.rejected_rows_file.exists()
            assert exec_report.rejected_rows_file.is_relative_to(export_dir.resolve())

            # Also import an XLSX file into the same SQLite database
            xlsx_path = tmp_path / "xlsx_orders.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            assert ws is not None
            ws.title = "Orders"
            ws.append(["order_id", "customer", "order_date", "total"])
            ws.append([10, "Acme", datetime.date(2026, 4, 1), 150.25])
            ws.append([20, "Globex", datetime.date(2026, 4, 2), 300.00])
            wb.save(xlsx_path)
            wb.close()

            rep_x = inspect_tabular_file(xlsx_path)
            prop_x = apply_schema_overrides(propose_table_schema(rep_x, engine="sqlite"))
            sha_x = compute_file_sha256(xlsx_path)
            gw2 = _make_gateway(adapter)
            bundle_x = build_import_plan(
                report=rep_x,
                proposal=prop_x,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=sha_x,
            )
            res_x = execute_import_plan(
                gateway=gw2,
                bundle=bundle_x,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            assert res_x.status == "committed"
            assert res_x.rows_inserted == 2

            # Verify audit log integrity
            v_res = AuditReader(sid, audit_dir).verify()
            assert v_res.verified_events_count > 0
        finally:
            adapter.disconnect()

    @pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
    def test_mixed_type_csv_and_xlsx_import_into_postgres(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "pg_imp_items.csv"
        csv_path.write_text(
            "item_id,name,price,in_stock\n1,Widget,19.99,true\n2,Gadget,49.50,false\n",
            encoding="utf-8",
        )
        xlsx_path = tmp_path / "pg_imp_events.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.append(["event_id", "title", "event_date"])
        ws.append([100, "Launch", datetime.date(2026, 5, 1)])
        ws.append([200, "Review", datetime.date(2026, 5, 2)])
        wb.save(xlsx_path)
        wb.close()

        adapter = PostgresEngineAdapter(create_postgres_context())
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            existing_names = {t.name for t in adapter.introspect().tables}
            for tbl in ("pg_imp_items", "pg_imp_events"):
                if tbl in existing_names:
                    gw.execute(f'DROP TABLE "{tbl}" CASCADE;')

            policy = PathPolicy(export_dir=tmp_path / "exports")

            # 1. CSV -> Postgres
            rep_csv = inspect_tabular_file(csv_path)
            prop_csv = apply_schema_overrides(propose_table_schema(rep_csv, engine="postgres"))
            bundle_csv = build_import_plan(
                report=rep_csv,
                proposal=prop_csv,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=compute_file_sha256(csv_path),
            )
            res_csv = execute_import_plan(
                gateway=gw,
                bundle=bundle_csv,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            assert res_csv.status == "committed"
            assert res_csv.rows_inserted == 2

            # 2. XLSX -> Postgres
            rep_xlsx = inspect_tabular_file(xlsx_path)
            prop_xlsx = apply_schema_overrides(propose_table_schema(rep_xlsx, engine="postgres"))
            bundle_xlsx = build_import_plan(
                report=rep_xlsx,
                proposal=prop_xlsx,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=compute_file_sha256(xlsx_path),
            )
            res_xlsx = execute_import_plan(
                gateway=gw,
                bundle=bundle_xlsx,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            assert res_xlsx.status == "committed"
            assert res_xlsx.rows_inserted == 2

            # Cleanup
            after_names = {t.name for t in adapter.introspect().tables}
            for tbl in ("pg_imp_items", "pg_imp_events"):
                if tbl in after_names:
                    gw.execute(f'DROP TABLE "{tbl}" CASCADE;')
        finally:
            adapter.disconnect()

    def test_mid_import_failure_rolls_back_atomically_with_zero_partial_rows(
        self, tmp_path: Path
    ) -> None:
        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "rollback.db")))
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            # Pre-create table with PRIMARY KEY on id and 1 existing row (id=10)
            gw.execute('CREATE TABLE "accounts" ("id" INTEGER PRIMARY KEY, "owner" TEXT NOT NULL);')
            gw.execute('INSERT INTO "accounts" ("id", "owner") VALUES (10, \'Existing\');')

            # CSV has batch 1 (id=1, 2 -> valid) and batch 2 (id=10 -> duplicate PK conflict!)
            csv_path = tmp_path / "accounts.csv"
            csv_path.write_text(
                "id,owner\n1,Alice\n2,Bob\n10,ConflictOwner\n",
                encoding="utf-8",
            )
            rep = inspect_tabular_file(csv_path)
            prop = apply_schema_overrides(propose_table_schema(rep, engine="sqlite"))
            bundle = build_import_plan(
                report=rep,
                proposal=prop,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=compute_file_sha256(csv_path),
                on_existing=ExistingTableMode.APPEND,
                batch_size=2,
            )

            exec_report = execute_import_plan(
                gateway=gw,
                bundle=bundle,
                path_policy=PathPolicy(export_dir=tmp_path / "exports"),
                actor=Actor(id="user:alice", kind="operator"),
            )

            # Must report rolled_back with 0 rows inserted and no false success!
            assert exec_report.status == "rolled_back"
            assert exec_report.rows_inserted == 0
            assert exec_report.error_message is not None

            # Verify batch 1 (id=1, 2) was rolled back and only id=10 remains
            check = gw.execute('SELECT COUNT(*) AS cnt FROM "accounts";', read_only=True)
            assert check.rows[0]["cnt"] == 1
        finally:
            adapter.disconnect()

    def test_non_atomic_ddl_capability_disclosed_and_blocked_unless_acknowledged(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "non_atomic.csv"
        csv_path.write_text("id,val\n1,a\n", encoding="utf-8")
        rep = inspect_tabular_file(csv_path)
        prop = apply_schema_overrides(propose_table_schema(rep, engine="sqlite"))

        non_atomic_ctx = _make_sqlite_context(
            str(tmp_path / "na.db"),
            transactional_ddl=False,
        )
        adapter = SqliteEngineAdapter(non_atomic_ctx)
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            bundle = build_import_plan(
                report=rep,
                proposal=prop,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=compute_file_sha256(csv_path),
            )
            assessment = assess_import_atomicity(gw, bundle)
            assert assessment.is_fully_atomic is False
            assert "non-atomic ddl" in assessment.disclosure.lower()

            # Fails closed before execution unless allow_non_atomic_ddl=True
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
