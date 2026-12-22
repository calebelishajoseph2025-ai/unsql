"""Unit and integration tests for Packet 9.6 — Post-Import Verification (D-98, INV-11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.test_io_import_executor import _make_gateway, _make_sqlite_context
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import Actor
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.io.import_executor import execute_import_plan
from unsql.io.import_planner import RowErrorPolicy, build_import_plan
from unsql.io.inspector import InspectionLimits, inspect_tabular_file
from unsql.io.paths import PathPolicy, compute_file_sha256
from unsql.io.schema_proposal import apply_schema_overrides, propose_table_schema
from unsql.io.verifier import ImportVerificationReport, verify_imported_table


class TestPostImportVerification:
    """Tests for live row count, rejected row accounting, schema, NULL behavior, and sample rows."""

    def test_verify_imported_table_on_sqlite_passes_and_observes_nulls_and_samples(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "customers.csv"
        csv_path.write_text(
            "cust_id,name,notes,score\n"
            "1,Alice,VIP,95.5\n"
            "2,Bob,,82.0\n"
            "bad_id,Charlie,SkipMe,50.0\n"
            "3,Diana,New,88.25\n",
            encoding="utf-8",
        )
        rep = inspect_tabular_file(csv_path, limits=InspectionLimits(sample_rows=2))
        prop = apply_schema_overrides(propose_table_schema(rep, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "ver.db")))
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            bundle = build_import_plan(
                report=rep,
                proposal=prop,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=sha,
                on_row_error=RowErrorPolicy.REJECT,
            )
            exec_report = execute_import_plan(
                gateway=gw,
                bundle=bundle,
                path_policy=PathPolicy(export_dir=tmp_path / "exports"),
                actor=Actor(id="user:alice", kind="operator"),
            )

            ver = verify_imported_table(
                gateway=gw,
                proposal=prop,
                execution_report=exec_report,
            )
            assert isinstance(ver, ImportVerificationReport)
            assert ver.passed is True
            assert ver.failures == []
            assert ver.expected_row_count == 3
            assert ver.observed_row_count == 3
            assert ver.rows_read == 4
            assert ver.rows_inserted == 3
            assert ver.rows_rejected == 1
            assert ver.inferred_schema_verified is True
            assert ver.null_behavior_verified is True
            assert ver.null_counts_by_column["cust_id"] == 0
            assert ver.null_counts_by_column["notes"] == 1
            assert len(ver.representative_rows) == 3
        finally:
            adapter.disconnect()

    def test_verify_imported_table_detects_row_count_mismatch_or_missing_table(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "items.csv"
        csv_path.write_text("id,name\n1,A\n2,B\n", encoding="utf-8")
        rep = inspect_tabular_file(csv_path)
        prop = apply_schema_overrides(propose_table_schema(rep, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "ver_fail.db")))
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            bundle = build_import_plan(
                report=rep,
                proposal=prop,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=sha,
            )
            exec_report = execute_import_plan(
                gateway=gw,
                bundle=bundle,
                path_policy=PathPolicy(export_dir=tmp_path / "exports"),
                actor=Actor(id="user:alice", kind="operator"),
            )

            # Mutate the table behind the scenes (delete 1 row) so live state mismatches
            gw.execute('DELETE FROM "items" WHERE "id" = 1;')

            ver = verify_imported_table(
                gateway=gw,
                proposal=prop,
                execution_report=exec_report,
            )
            assert ver.passed is False
            assert any("row count mismatch" in f.lower() for f in ver.failures)
        finally:
            adapter.disconnect()

    @pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
    def test_verify_imported_table_on_postgres(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "pg_ver_table.csv"
        csv_path.write_text(
            "id,label,amount\n10,Alpha,12.50\n20,,99.00\n",
            encoding="utf-8",
        )
        rep = inspect_tabular_file(csv_path)
        prop = apply_schema_overrides(propose_table_schema(rep, engine="postgres"))
        sha = compute_file_sha256(csv_path)

        adapter = PostgresEngineAdapter(create_postgres_context())
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            if "pg_ver_table" in {t.name for t in adapter.introspect().tables}:
                gw.execute('DROP TABLE "pg_ver_table" CASCADE;')

            bundle = build_import_plan(
                report=rep,
                proposal=prop,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=sha,
            )
            exec_report = execute_import_plan(
                gateway=gw,
                bundle=bundle,
                path_policy=PathPolicy(export_dir=tmp_path / "exports"),
                actor=Actor(id="user:alice", kind="operator"),
            )
            ver = verify_imported_table(
                gateway=gw,
                proposal=prop,
                execution_report=exec_report,
            )
            assert ver.passed is True
            assert ver.observed_row_count == 2
            assert ver.null_counts_by_column["label"] == 1
            assert len(ver.representative_rows) == 2

            gw.execute('DROP TABLE "pg_ver_table" CASCADE;')
        finally:
            adapter.disconnect()
