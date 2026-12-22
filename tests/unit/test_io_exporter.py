"""Unit, property, and integration tests for Packet 9.7 — Safe Export (D-42, D-99, INV-15)."""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.unit.test_io_import_executor import _make_gateway, _make_sqlite_context
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import generate_id
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditWriter
from unsql.io.exporter import (
    ExportFormat,
    ExportReport,
    export_query_results,
    neutralize_csv_cell,
)
from unsql.io.paths import PathPolicy


class TestFormulaInjectionNeutralization:
    """Tests for D-42 / D-99 spreadsheet formula-injection neutralization."""

    def test_neutralize_csv_cell_prefixes_dangerous_text_but_preserves_numbers(
        self,
    ) -> None:
        # Dangerous leading characters on text strings get leading "'"
        for prefix in ("=", "+", "-", "@", "\t", "\r"):
            val, changed = neutralize_csv_cell(f"{prefix}SUM(A1:A10)")
            assert changed is True
            assert val == f"'{prefix}SUM(A1:A10)"

        # Numeric typed values (int, float, Decimal) are NOT prefixed even if negative (D-99)
        assert neutralize_csv_cell(-42) == (-42, False)
        assert neutralize_csv_cell(-3.14) == (-3.14, False)
        assert neutralize_csv_cell(Decimal("-99.95")) == (Decimal("-99.95"), False)

        # Safe text and None unchanged
        assert neutralize_csv_cell("Normal text") == ("Normal text", False)
        assert neutralize_csv_cell(None) == ("", False)

    @given(
        trigger=st.sampled_from(["=", "+", "-", "@", "\t", "\r"]),
        payload=st.text(min_size=1, max_size=40),
    )
    @settings(max_examples=30)
    def test_property_all_formula_prefixed_strings_are_neutralized(
        self, trigger: str, payload: str
    ) -> None:
        raw = trigger + payload
        neutralized, changed = neutralize_csv_cell(raw)
        assert changed is True
        assert isinstance(neutralized, str)
        assert neutralized.startswith("'")
        assert neutralized[1:] == raw


class TestSafeExporter:
    """Tests for CSV/JSON export, redaction, gateway read enforcement, overwrite, and audit."""

    def test_csv_export_neutralizes_formulas_redacts_columns_and_uses_lf_newlines(
        self, tmp_path: Path
    ) -> None:
        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "exp.db")))
        adapter.connect()
        try:
            audit_dir = tmp_path / "audit"
            sid = generate_id("ses_")
            with AuditWriter(sid, audit_dir) as writer:
                gw = _make_gateway(adapter, writer)
                gw.execute(
                    'CREATE TABLE "payees" ('
                    '"id" INTEGER PRIMARY KEY, '
                    '"name" TEXT, '
                    '"formula_note" TEXT, '
                    '"balance" REAL, '
                    '"ssn" TEXT'
                    ");"
                )
                gw.execute(
                    'INSERT INTO "payees" VALUES '
                    "(1, 'Alice', '=HYPERLINK(\"http://evil.example\")', -125.50, '123-45-6789'), "
                    "(2, '+Bob', '@cmd|''/c calc''!A0', 250.00, '987-65-4321');"
                )

                policy = PathPolicy(export_dir=tmp_path / "exports")
                query = (
                    'SELECT "id", "name", "formula_note", "balance", "ssn" '
                    'FROM "payees" ORDER BY "id";'
                )
                report = export_query_results(
                    gateway=gw,
                    sql=query,
                    output_path="payees_out.csv",
                    export_format=ExportFormat.CSV,
                    path_policy=policy,
                    actor=Actor(id="user:alice", kind="operator"),
                    redacted_columns={"ssn"},
                )

            assert isinstance(report, ExportReport)
            assert report.rows_exported == 2
            assert report.truncated is False
            assert report.neutralized_cells_count == 3  # '=HYPERLINK...', '+Bob', '@cmd...'
            assert report.output_path.exists()

            raw_bytes = report.output_path.read_bytes()
            # Must use UTF-8 with \n line endings (no \r\n) per D-99
            assert b"\r\n" not in raw_bytes
            text = raw_bytes.decode("utf-8")
            lines = text.strip().split("\n")
            assert lines[0] == "id,name,formula_note,balance,ssn"
            assert "'=HYPERLINK" in lines[1]
            # Negative numeric balance -125.5 is NOT prefixed with "'"
            assert ",-125.5,[REDACTED]" in lines[1]
            assert "'+Bob,'@cmd" in lines[2]
            assert "123-45-6789" not in text

            events = AuditReader(sid, audit_dir).read_all()
            event_types = [e.event_type for e in events]
            assert "io.export_started" in event_types
            assert "io.export_completed" in event_types
        finally:
            adapter.disconnect()

    def test_json_export_formats_decimals_and_bytes_and_reports_truncation(
        self, tmp_path: Path
    ) -> None:
        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "exp_json.db")))
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            gw.execute(
                'CREATE TABLE "blobs" ("id" INTEGER PRIMARY KEY, "payload" BLOB, "label" TEXT);'
            )
            gw.execute(
                'INSERT INTO "blobs" VALUES '
                "(1, :b1, 'first'), (2, :b2, 'second'), (3, :b3, 'third');",
                {"b1": b"\x00\x01\x02", "b2": b"hello", "b3": b"world"},
            )

            policy = PathPolicy(export_dir=tmp_path / "exports")
            report = export_query_results(
                gateway=gw,
                sql='SELECT "id", "payload", "label" FROM "blobs" ORDER BY "id";',
                output_path="blobs.json",
                export_format=ExportFormat.JSON,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
                max_rows=2,
            )

            assert report.rows_exported == 2
            assert report.truncated is True
            payload = json.loads(report.output_path.read_text(encoding="utf-8"))
            assert payload["columns"] == ["id", "payload", "label"]
            assert payload["truncated"] is True
            assert len(payload["rows"]) == 2
            assert payload["rows"][0]["payload"] == base64.b64encode(b"\x00\x01\x02").decode(
                "ascii"
            )
        finally:
            adapter.disconnect()

    def test_export_rejects_non_read_queries_and_enforces_overwrite_policy(
        self, tmp_path: Path
    ) -> None:
        adapter = SqliteEngineAdapter(_make_sqlite_context(str(tmp_path / "exp_sec.db")))
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            gw.execute('CREATE TABLE "t" ("id" INTEGER PRIMARY KEY, "v" TEXT);')
            gw.execute("INSERT INTO \"t\" VALUES (1, 'ok');")

            policy = PathPolicy(export_dir=tmp_path / "exports")

            # 1. Non-read query rejected before execution (D-99)
            with pytest.raises(PolicyError) as exc_mut:
                export_query_results(
                    gateway=gw,
                    sql='DELETE FROM "t" WHERE "id" = 1;',
                    output_path="bad.csv",
                    export_format=ExportFormat.CSV,
                    path_policy=policy,
                    actor=Actor(id="user:alice", kind="operator"),
                )
            assert exc_mut.value.error_code == ErrorCode.POLICY_DENIED

            # 2. First export succeeds with exclusive creation
            rep1 = export_query_results(
                gateway=gw,
                sql='SELECT "id", "v" FROM "t";',
                output_path="t.csv",
                export_format=ExportFormat.CSV,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            assert rep1.output_path.exists()

            # 3. Overwrite without approval fails closed
            with pytest.raises(PolicyError) as exc_ov:
                export_query_results(
                    gateway=gw,
                    sql='SELECT "id", "v" FROM "t";',
                    output_path="t.csv",
                    export_format=ExportFormat.CSV,
                    path_policy=policy,
                    actor=Actor(id="user:alice", kind="operator"),
                    overwrite_approved=False,
                )
            assert exc_ov.value.error_code == ErrorCode.POLICY_APPROVAL_REQUIRED

            # 4. Overwrite by headless caller is always denied (D-99)
            with pytest.raises(PolicyError) as exc_hl:
                export_query_results(
                    gateway=gw,
                    sql='SELECT "id", "v" FROM "t";',
                    output_path="t.csv",
                    export_format=ExportFormat.CSV,
                    path_policy=policy,
                    actor=Actor(id="headless:batch", kind="system"),
                    overwrite_approved=True,
                )
            assert exc_hl.value.error_code == ErrorCode.POLICY_DENIED

            # 5. Interactive operator with overwrite_approved=True succeeds
            rep2 = export_query_results(
                gateway=gw,
                sql='SELECT "id", "v" FROM "t";',
                output_path="t.csv",
                export_format=ExportFormat.CSV,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
                overwrite_approved=True,
            )
            assert rep2.rows_exported == 1
        finally:
            adapter.disconnect()

    @pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
    def test_export_csv_and_json_from_postgres_with_decimals(self, tmp_path: Path) -> None:
        adapter = PostgresEngineAdapter(create_postgres_context())
        adapter.connect()
        try:
            gw = _make_gateway(adapter)
            if "pg_exp_ledger" in {t.name for t in adapter.introspect().tables}:
                gw.execute('DROP TABLE "pg_exp_ledger" CASCADE;')
            gw.execute(
                'CREATE TABLE "pg_exp_ledger" ('
                '"id" INTEGER PRIMARY KEY, '
                '"amount" NUMERIC(12, 2), '
                '"memo" TEXT'
                ");"
            )
            gw.execute(
                "INSERT INTO \"pg_exp_ledger\" VALUES (1, 1234.56, '=1+1'), (2, -50.25, 'Normal');"
            )

            policy = PathPolicy(export_dir=tmp_path / "exports")
            rep_json = export_query_results(
                gateway=gw,
                sql='SELECT "id", "amount", "memo" FROM "pg_exp_ledger" ORDER BY "id";',
                output_path="ledger.json",
                export_format=ExportFormat.JSON,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            data = json.loads(rep_json.output_path.read_text(encoding="utf-8"))
            # Decimals serialized as strings in JSON (D-99)
            assert data["rows"][0]["amount"] == "1234.56"
            assert data["rows"][1]["amount"] == "-50.25"

            rep_csv = export_query_results(
                gateway=gw,
                sql='SELECT "id", "amount", "memo" FROM "pg_exp_ledger" ORDER BY "id";',
                output_path="ledger.csv",
                export_format=ExportFormat.CSV,
                path_policy=policy,
                actor=Actor(id="user:alice", kind="operator"),
            )
            csv_text = rep_csv.output_path.read_text(encoding="utf-8")
            assert "'=1+1" in csv_text
            assert "2,-50.25,Normal" in csv_text

            gw.execute('DROP TABLE "pg_exp_ledger" CASCADE;')
        finally:
            adapter.disconnect()
