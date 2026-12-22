"""Unit and property tests for Packet 9.2 — CSV/XLSX Inspection (D-42, D-97, INV-04)."""

from __future__ import annotations

import datetime
from pathlib import Path

import openpyxl  # type: ignore[import-untyped]
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.domain.errors import ValidationError
from unsql.io.inspector import (
    FileFormat,
    InspectionLimits,
    InspectionReport,
    inspect_tabular_file,
    normalize_identifier,
)


class TestIdentifierNormalization:
    """Tests for D-97 identifier normalization rules."""

    def test_normalize_identifier_rules(self) -> None:
        assert normalize_identifier("Customer Name!") == "customer_name"
        assert normalize_identifier("2026 Revenue ($)") == "c_2026_revenue"
        assert normalize_identifier("  Order__ID  ") == "order_id"
        assert normalize_identifier("ﬁnancial_status") == "financial_status"  # NFKC ligature
        assert normalize_identifier("", fallback_index=1) == "column_1"
        assert normalize_identifier("___", fallback_index=3) == "column_3"

    @given(raw=st.text(min_size=0, max_size=60))
    @settings(max_examples=40)
    def test_property_normalized_identifier_is_safe_ascii(self, raw: str) -> None:
        norm = normalize_identifier(raw, fallback_index=1)
        assert len(norm) >= 1
        assert not norm[0].isdigit()
        assert all(ch.islower() or ch.isdigit() or ch == "_" for ch in norm)


class TestCsvInspection:
    """Tests for CSV encoding, delimiter sniffing, header normalization, and malformed rows."""

    def test_utf8_and_utf8_bom_csv_inspection(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "Sales Report 2026.csv"
        content = (
            "Order ID,Customer Name,Amount,Customer Name,\n"
            "101,Alice,45.50,VIP,extra_val\n"
            "102,Bob,19.99,Standard,ok\n"
        )
        # Write with UTF-8 BOM
        csv_path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))

        report = inspect_tabular_file(csv_path)
        assert isinstance(report, InspectionReport)
        assert report.file_format == FileFormat.CSV
        assert report.encoding == "utf-8-sig"
        assert report.delimiter == ","
        assert report.table_name == "sales_report_2026"
        assert report.normalized_columns == [
            "order_id",
            "customer_name",
            "amount",
            "customer_name_2",
            "column_5",
        ]
        assert report.total_rows == 2
        assert len(report.sampled_rows) == 2
        assert any("duplicate" in w.lower() for w in report.warnings)
        assert any("blank" in w.lower() for w in report.warnings)

    def test_non_utf8_csv_raises_actionable_encoding_choice_error_until_specified(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "latin1.csv"
        csv_path.write_bytes("id,city\n1,München\n2,Zürich\n".encode("latin-1"))

        with pytest.raises(ValidationError) as exc_info:
            inspect_tabular_file(csv_path)
        assert "encoding" in exc_info.value.message.lower()
        assert "latin-1" in str(exc_info.value.details.get("suggested_encodings", []))

        # Succeeds when user explicitly selects latin-1
        report = inspect_tabular_file(csv_path, encoding="latin-1")
        assert report.encoding == "latin-1"
        assert report.sampled_rows[0] == ["1", "München"]

    def test_delimiter_sniffing_semicolon_pipe_and_tab(self, tmp_path: Path) -> None:
        for delim, name in [(";", "semi.csv"), ("|", "pipe.csv"), ("\t", "tab.tsv")]:
            p = tmp_path / name
            p.write_text(
                f"a{delim}b{delim}c\n1{delim}2{delim}3\n4{delim}5{delim}6\n", encoding="utf-8"
            )
            rep = inspect_tabular_file(p)
            assert rep.delimiter == delim
            assert rep.normalized_columns == ["a", "b", "c"]
            assert rep.total_rows == 2

    def test_malformed_csv_rows_recorded_and_bounded_sampling_enforced(
        self, tmp_path: Path
    ) -> None:
        csv_path = tmp_path / "malformed.csv"
        lines = ["id,name,score"]
        for i in range(15):
            if i == 3:
                lines.append("4,TooFewCols")
            elif i == 7:
                lines.append("8,Too,Many,Cols,Here")
            else:
                lines.append(f"{i + 1},User{i + 1},{i * 10}")
        csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        limits = InspectionLimits(sample_rows=5)
        rep = inspect_tabular_file(csv_path, limits=limits)
        assert rep.total_rows == 15
        assert len(rep.sampled_rows) == 5
        assert len(rep.malformed_rows) == 2
        assert rep.malformed_rows[0].row_number == 5  # 1-based line after header
        assert rep.malformed_rows[1].row_number == 9

    def test_csv_size_column_row_and_cell_limits_enforced(self, tmp_path: Path) -> None:
        # Oversized file
        big_csv = tmp_path / "big.csv"
        big_csv.write_text("a,b\n1,2\n", encoding="utf-8")
        with pytest.raises(ValidationError) as exc_size:
            inspect_tabular_file(
                big_csv,
                limits=InspectionLimits(max_csv_bytes=5),
            )
        assert "size" in exc_size.value.message.lower()

        # Too many columns
        wide_csv = tmp_path / "wide.csv"
        wide_csv.write_text("c1,c2,c3,c4\n1,2,3,4\n", encoding="utf-8")
        with pytest.raises(ValidationError) as exc_cols:
            inspect_tabular_file(
                wide_csv,
                limits=InspectionLimits(max_columns=3),
            )
        assert "column" in exc_cols.value.message.lower()

        # Too many rows
        tall_csv = tmp_path / "tall.csv"
        tall_csv.write_text("a\n1\n2\n3\n4\n", encoding="utf-8")
        with pytest.raises(ValidationError) as exc_rows:
            inspect_tabular_file(
                tall_csv,
                limits=InspectionLimits(max_csv_rows=3),
            )
        assert "row" in exc_rows.value.message.lower()

        # Oversized cell (>64 KiB)
        cell_csv = tmp_path / "cell.csv"
        cell_csv.write_text(f"a,b\n1,{'x' * 200}\n", encoding="utf-8")
        rep = inspect_tabular_file(
            cell_csv,
            limits=InspectionLimits(max_cell_bytes=100),
        )
        assert len(rep.malformed_rows) == 1
        assert "cell" in rep.malformed_rows[0].reason.lower()

    def test_legacy_xls_explicitly_rejected(self, tmp_path: Path) -> None:
        xls_path = tmp_path / "legacy.xls"
        xls_path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
        with pytest.raises(ValidationError) as exc_info:
            inspect_tabular_file(xls_path)
        assert ".xls" in exc_info.value.message.lower()


class TestXlsxInspection:
    """Tests for XLSX sheet visibility, merged cells, formulas, and ISO dates (D-42, D-97)."""

    def test_xlsx_first_visible_sheet_dates_merged_cells_and_formulas(self, tmp_path: Path) -> None:
        xlsx_path = tmp_path / "Financials.xlsx"
        wb = openpyxl.Workbook()

        # Hidden first sheet
        ws_hidden = wb.active
        assert ws_hidden is not None
        ws_hidden.title = "HiddenDraft"
        ws_hidden.sheet_state = "hidden"
        ws_hidden.append(["secret_col"])
        ws_hidden.append(["hidden_val"])

        # First visible sheet
        ws_main = wb.create_sheet("Q1 Ledger")
        ws_main.append(["Txn ID", "Booking Date", "Amount", "Computed Tax"])
        ws_main.append([1, datetime.date(2026, 3, 15), 250.75, "=C2*0.2"])
        ws_main.append([2, datetime.datetime(2026, 3, 16, 14, 30, 0), 100.00, 20.0])
        ws_main.merge_cells("A4:B4")
        ws_main["A4"] = "MergedNote"

        # Second visible sheet
        ws_other = wb.create_sheet("Summary")
        ws_other.append(["Metric", "Value"])
        ws_other.append(["Total", 350.75])

        wb.save(xlsx_path)
        wb.close()

        # Default inspection selects first visible sheet ("Q1 Ledger") and ignores hidden sheet
        rep = inspect_tabular_file(xlsx_path)
        assert rep.file_format == FileFormat.XLSX
        assert rep.selected_sheet == "Q1 Ledger"
        assert [s.name for s in rep.available_sheets if s.visible] == [
            "Q1 Ledger",
            "Summary",
        ]
        assert rep.normalized_columns == [
            "txn_id",
            "booking_date",
            "amount",
            "computed_tax",
        ]
        assert rep.sampled_rows[0][1] == "2026-03-15"
        assert rep.sampled_rows[1][1] == "2026-03-16T14:30:00"
        assert any("merged" in w.lower() for w in rep.warnings)
        assert any("formula" in w.lower() for w in rep.warnings)

        # Explicit selection of hidden sheet works when named (D-97)
        rep_hidden = inspect_tabular_file(xlsx_path, sheet_name="HiddenDraft")
        assert rep_hidden.selected_sheet == "HiddenDraft"
        assert rep_hidden.normalized_columns == ["secret_col"]
