"""Bounded CSV and XLSX file inspection, dialect/encoding handling, and normalization (Packet 9.2).

Implements D-42, D-97, and INV-04 (fail closed on oversized, corrupt, or legacy .xls files).
"""

from __future__ import annotations

import csv
import datetime
import re
import unicodedata
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from unsql.domain.errors import ErrorCode, ValidationError

ALLOWED_DELIMITERS = (",", ";", "\t", "|")
SUGGESTED_ENCODINGS = ("utf-8", "latin-1", "cp1252", "utf-16")


class FileFormat(StrEnum):
    """Supported tabular import file formats."""

    CSV = "csv"
    XLSX = "xlsx"


@dataclass(frozen=True)
class InspectionLimits:
    """Resource and safety limits for tabular inspection and import (D-97)."""

    max_csv_bytes: int = 100 * 1024 * 1024  # 100 MB
    max_xlsx_bytes: int = 25 * 1024 * 1024  # 25 MB
    max_csv_rows: int = 1_000_000
    max_xlsx_rows: int = 200_000
    max_columns: int = 500
    max_cell_bytes: int = 64 * 1024  # 64 KiB
    sample_rows: int = 1_000


@dataclass(frozen=True)
class SheetInfo:
    """Metadata about a worksheet in an XLSX workbook."""

    name: str
    visible: bool


@dataclass(frozen=True)
class MalformedRowRecord:
    """Record of a malformed or rejected row encountered during inspection."""

    row_number: int
    reason: str
    raw_preview: str


@dataclass(frozen=True)
class InspectionReport:
    """Result of bounded CSV or XLSX file inspection."""

    file_path: Path
    file_format: FileFormat
    table_name: str
    raw_headers: list[str]
    normalized_columns: list[str]
    total_rows: int
    sampled_rows: list[list[str | None]]
    encoding: str | None = None
    delimiter: str | None = None
    delimiter_needs_confirmation: bool = False
    selected_sheet: str | None = None
    available_sheets: list[SheetInfo] = field(default_factory=list)
    malformed_rows: list[MalformedRowRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def normalize_identifier(
    raw: str,
    *,
    fallback_prefix: str = "column",
    fallback_index: int = 1,
) -> str:
    """Normalize a column or table identifier per D-97.

    Rules:
    - Unicode NFKC normalization
    - Lowercase
    - Non-alphanumeric characters replaced with `_`
    - `c_` prefix if starting with a digit
    - Fallback name if empty
    """
    nfkc = unicodedata.normalize("NFKC", raw).strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", nfkc).strip("_")
    if not cleaned:
        return f"{fallback_prefix}_{fallback_index}"
    if cleaned[0].isdigit():
        return f"c_{cleaned}"
    return cleaned


def normalize_header_columns(raw_headers: list[str]) -> tuple[list[str], list[str]]:
    """Normalize header names, handling blanks and deduplicating with `_2`, `_3` suffixes (D-97)."""
    normalized: list[str] = []
    seen_counts: dict[str, int] = {}
    warnings: list[str] = []
    had_blank = False
    had_duplicate = False

    for idx, raw in enumerate(raw_headers, start=1):
        stripped = raw.strip()
        if not stripped:
            had_blank = True
        base = normalize_identifier(stripped, fallback_prefix="column", fallback_index=idx)
        count = seen_counts.get(base, 0) + 1
        seen_counts[base] = count
        if count == 1:
            candidate = base
        else:
            had_duplicate = True
            candidate = f"{base}_{count}"
            while candidate in seen_counts:
                count += 1
                seen_counts[base] = count
                candidate = f"{base}_{count}"
            seen_counts[candidate] = 1
        normalized.append(candidate)

    if had_blank:
        warnings.append("Blank column header(s) were replaced with generated names (column_N).")
    if had_duplicate:
        warnings.append("Duplicate column header(s) were renamed with numeric suffixes (_2, _3).")
    return normalized, warnings


def _detect_csv_encoding(path: Path, explicit_encoding: str | None) -> str:
    """Determine CSV encoding following D-97 order: UTF-8 with BOM, UTF-8, or explicit choice."""
    if explicit_encoding is not None:
        return explicit_encoding

    with path.open("rb") as f:
        head = f.read(4)
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    return "utf-8"


def _sniff_csv_delimiter(
    sample_text: str,
    *,
    file_suffix: str,
    explicit_delimiter: str | None,
) -> tuple[str, bool, list[str]]:
    """Sniff CSV delimiter among `,`, `;`, `\\t`, and `|` (D-97)."""
    warnings: list[str] = []
    if explicit_delimiter is not None:
        if explicit_delimiter not in ALLOWED_DELIMITERS:
            raise ValidationError(
                message=(
                    f"Unsupported CSV delimiter {explicit_delimiter!r}; "
                    f"allowed delimiters are {ALLOWED_DELIMITERS}."
                ),
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
        return explicit_delimiter, False, warnings

    default_delim = "\t" if file_suffix == ".tsv" else ","
    sniffer = csv.Sniffer()
    try:
        dialect = sniffer.sniff(sample_text, delimiters="".join(ALLOWED_DELIMITERS))
        delim = str(dialect.delimiter)
        if delim not in ALLOWED_DELIMITERS:
            warnings.append(
                f"csv.Sniffer chose unsupported delimiter {delim!r}; "
                f"falling back to {default_delim!r}."
            )
            return default_delim, True, warnings
        return delim, False, warnings
    except csv.Error:
        warnings.append(
            f"Delimiter detection was ambiguous; defaulted to {default_delim!r} "
            "(confirmation needed)."
        )
        return default_delim, True, warnings


def _inspect_csv(
    path: Path,
    *,
    encoding: str | None,
    delimiter: str | None,
    limits: InspectionLimits,
) -> InspectionReport:
    """Inspect a CSV or TSV file under D-97 bounds."""
    size_bytes = path.stat().st_size
    if size_bytes > limits.max_csv_bytes:
        raise ValidationError(
            message=(
                f"CSV file size ({size_bytes} bytes) exceeds maximum limit "
                f"of {limits.max_csv_bytes} bytes (D-97)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    chosen_encoding = _detect_csv_encoding(path, encoding)
    try:
        with path.open("r", encoding=chosen_encoding, newline="") as f:
            sample_chunk = f.read(65536)
    except UnicodeDecodeError as exc:
        raise ValidationError(
            message=(
                f"CSV file '{path.name}' is not valid {chosen_encoding}. "
                f"Please specify an explicit encoding from {SUGGESTED_ENCODINGS} (D-97)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            details={"suggested_encodings": list(SUGGESTED_ENCODINGS)},
        ) from exc

    chosen_delim, needs_confirm, warnings = _sniff_csv_delimiter(
        sample_chunk,
        file_suffix=path.suffix.lower(),
        explicit_delimiter=delimiter,
    )

    raw_headers: list[str] = []
    sampled_rows: list[list[str | None]] = []
    malformed_rows: list[MalformedRowRecord] = []
    total_rows = 0

    try:
        with path.open("r", encoding=chosen_encoding, newline="") as f:
            reader = csv.reader(f, delimiter=chosen_delim)
            try:
                first_row = next(reader)
            except StopIteration as exc:
                raise ValidationError(
                    message=f"CSV file '{path.name}' is empty.",
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                ) from exc

            if len(first_row) > limits.max_columns:
                raise ValidationError(
                    message=(
                        f"CSV column count ({len(first_row)}) exceeds maximum limit "
                        f"of {limits.max_columns} columns (D-97)."
                    ),
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                )
            raw_headers = [str(col) for col in first_row]
            expected_cols = len(raw_headers)

            for line_idx, row in enumerate(reader, start=2):
                total_rows += 1
                if total_rows > limits.max_csv_rows:
                    raise ValidationError(
                        message=(
                            f"CSV row count exceeds maximum limit of "
                            f"{limits.max_csv_rows} rows (D-97)."
                        ),
                        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                    )

                if len(row) != expected_cols:
                    preview = ",".join(row)[:120]
                    malformed_rows.append(
                        MalformedRowRecord(
                            row_number=line_idx,
                            reason=f"Expected {expected_cols} columns, got {len(row)}",
                            raw_preview=preview,
                        )
                    )
                    continue

                oversized_cell = next(
                    (
                        c
                        for c in row
                        if len(c.encode("utf-8", errors="replace")) > limits.max_cell_bytes
                    ),
                    None,
                )
                if oversized_cell is not None:
                    malformed_rows.append(
                        MalformedRowRecord(
                            row_number=line_idx,
                            reason=f"Cell exceeds maximum size of {limits.max_cell_bytes} bytes",
                            raw_preview=oversized_cell[:80],
                        )
                    )
                    continue

                if len(sampled_rows) < limits.sample_rows:
                    normalized_row: list[str | None] = [
                        None if cell == "" else cell for cell in row
                    ]
                    sampled_rows.append(normalized_row)
    except UnicodeDecodeError as exc:
        raise ValidationError(
            message=(
                f"CSV file '{path.name}' failed decoding with {chosen_encoding} mid-stream. "
                f"Please specify an explicit encoding from {SUGGESTED_ENCODINGS} (D-97)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            details={"suggested_encodings": list(SUGGESTED_ENCODINGS)},
        ) from exc
    except csv.Error as exc:
        raise ValidationError(
            message=f"Malformed CSV syntax in '{path.name}': {exc}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        ) from exc

    norm_cols, header_warnings = normalize_header_columns(raw_headers)
    warnings.extend(header_warnings)
    if malformed_rows:
        warnings.append(
            f"Encountered {len(malformed_rows)} malformed row(s) during CSV inspection."
        )

    table_name = normalize_identifier(path.stem, fallback_prefix="imported_table", fallback_index=1)

    return InspectionReport(
        file_path=path.resolve(),
        file_format=FileFormat.CSV,
        table_name=table_name,
        raw_headers=raw_headers,
        normalized_columns=norm_cols,
        total_rows=total_rows,
        sampled_rows=sampled_rows,
        encoding=chosen_encoding,
        delimiter=chosen_delim,
        delimiter_needs_confirmation=needs_confirm,
        selected_sheet=None,
        available_sheets=[],
        malformed_rows=malformed_rows,
        warnings=warnings,
    )


def _scan_xlsx_xml_warnings(path: Path, sheet_index_1based: int) -> list[str]:
    """Scan worksheet XML inside the XLSX archive for merged cells and uncached formulas (D-97)."""
    warnings: list[str] = []
    sheet_xml_name = f"xl/worksheets/sheet{sheet_index_1based}.xml"
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if sheet_xml_name not in names:
                return warnings
            xml_bytes = zf.read(sheet_xml_name)
            xml_text = xml_bytes.decode("utf-8", errors="ignore")
            if "<mergeCell" in xml_text:
                warnings.append(
                    "Worksheet contains merged cells; non-origin cells in merged "
                    "ranges read as NULL (D-97)."
                )
            # Check for formula tags `<f>` or `<f ...>`
            if "<f>" in xml_text or "<f " in xml_text:
                warnings.append(
                    "Worksheet contains formulas; uncached formulas evaluate to "
                    "NULL in data_only mode (D-97)."
                )
    except Exception:
        return warnings
    return warnings


def _format_xlsx_cell(val: Any) -> str | None:
    """Convert an openpyxl cell value into a string or None, with ISO 8601 dates (D-97)."""
    if val is None:
        return None
    if isinstance(val, datetime.datetime):
        if val.time() == datetime.time(0, 0, 0) and val.tzinfo is None:
            return val.date().isoformat()
        return val.isoformat()
    if isinstance(val, datetime.date):
        return val.isoformat()
    if isinstance(val, bool):
        return "true" if val else "false"
    text = str(val)
    return None if text == "" else text


def _inspect_xlsx(  # noqa: PLR0912, PLR0915
    path: Path,
    *,
    sheet_name: str | None,
    limits: InspectionLimits,
) -> InspectionReport:
    """Inspect an XLSX workbook in read_only, data_only, keep_links=False mode (D-42, D-97)."""
    size_bytes = path.stat().st_size
    if size_bytes > limits.max_xlsx_bytes:
        raise ValidationError(
            message=(
                f"XLSX file size ({size_bytes} bytes) exceeds maximum limit "
                f"of {limits.max_xlsx_bytes} bytes (D-97)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    try:
        import openpyxl  # type: ignore[import-untyped]  # noqa: PLC0415
    except ImportError as exc:
        raise ValidationError(
            message=(
                "The 'openpyxl' extra is required for XLSX import. "
                "Install with `uv sync --extra xlsx`."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        ) from exc

    try:
        wb = openpyxl.load_workbook(
            filename=path,
            read_only=True,
            data_only=True,
            keep_links=False,
        )
    except Exception as exc:
        raise ValidationError(
            message=f"Failed to open XLSX workbook '{path.name}': {exc}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        ) from exc

    try:
        available_sheets: list[SheetInfo] = []
        sheet_map: dict[str, tuple[int, Any]] = {}
        first_visible_name: str | None = None

        for idx, ws in enumerate(wb.worksheets, start=1):
            is_visible = getattr(ws, "sheet_state", "visible") == "visible"
            available_sheets.append(SheetInfo(name=ws.title, visible=is_visible))
            sheet_map[ws.title] = (idx, ws)
            if is_visible and first_visible_name is None:
                first_visible_name = ws.title

        if sheet_name is not None:
            if sheet_name not in sheet_map:
                raise ValidationError(
                    message=f"Worksheet '{sheet_name}' not found in '{path.name}'.",
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                )
            chosen_sheet_name = sheet_name
        else:
            if first_visible_name is None:
                raise ValidationError(
                    message=f"XLSX workbook '{path.name}' has no visible worksheets (D-97).",
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                )
            chosen_sheet_name = first_visible_name

        sheet_idx, ws = sheet_map[chosen_sheet_name]
        warnings = _scan_xlsx_xml_warnings(path, sheet_idx)

        row_iter = ws.iter_rows(values_only=True)
        try:
            first_row = next(row_iter)
        except StopIteration as exc:
            raise ValidationError(
                message=f"Worksheet '{chosen_sheet_name}' in '{path.name}' is empty.",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            ) from exc

        if len(first_row) > limits.max_columns:
            raise ValidationError(
                message=(
                    f"XLSX column count ({len(first_row)}) exceeds maximum limit "
                    f"of {limits.max_columns} columns (D-97)."
                ),
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )

        raw_headers = ["" if c is None else str(c) for c in first_row]
        expected_cols = len(raw_headers)
        sampled_rows: list[list[str | None]] = []
        malformed_rows: list[MalformedRowRecord] = []
        total_rows = 0

        for line_idx, row in enumerate(row_iter, start=2):
            total_rows += 1
            if total_rows > limits.max_xlsx_rows:
                raise ValidationError(
                    message=(
                        f"XLSX row count exceeds maximum limit of "
                        f"{limits.max_xlsx_rows} rows (D-97)."
                    ),
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                )

            formatted_cells = [_format_xlsx_cell(c) for c in row]
            if len(formatted_cells) < expected_cols:
                formatted_cells.extend([None] * (expected_cols - len(formatted_cells)))
            elif len(formatted_cells) > expected_cols:
                formatted_cells = formatted_cells[:expected_cols]

            oversized = next(
                (
                    c
                    for c in formatted_cells
                    if c is not None
                    and len(c.encode("utf-8", errors="replace")) > limits.max_cell_bytes
                ),
                None,
            )
            if oversized is not None:
                malformed_rows.append(
                    MalformedRowRecord(
                        row_number=line_idx,
                        reason=f"Cell exceeds maximum size of {limits.max_cell_bytes} bytes",
                        raw_preview=oversized[:80],
                    )
                )
                continue

            if len(sampled_rows) < limits.sample_rows:
                sampled_rows.append(formatted_cells)

        norm_cols, header_warnings = normalize_header_columns(raw_headers)
        warnings.extend(header_warnings)
        table_name = normalize_identifier(
            f"{path.stem}_{chosen_sheet_name}" if sheet_name else path.stem,
            fallback_prefix="imported_table",
            fallback_index=1,
        )

        return InspectionReport(
            file_path=path.resolve(),
            file_format=FileFormat.XLSX,
            table_name=table_name,
            raw_headers=raw_headers,
            normalized_columns=norm_cols,
            total_rows=total_rows,
            sampled_rows=sampled_rows,
            encoding=None,
            delimiter=None,
            delimiter_needs_confirmation=False,
            selected_sheet=chosen_sheet_name,
            available_sheets=available_sheets,
            malformed_rows=malformed_rows,
            warnings=warnings,
        )
    finally:
        wb.close()


def inspect_tabular_file(
    path: str | Path,
    *,
    encoding: str | None = None,
    delimiter: str | None = None,
    sheet_name: str | None = None,
    limits: InspectionLimits | None = None,
) -> InspectionReport:
    """Inspect a CSV, TSV, or XLSX file with bounded sampling and safety limits (D-42, D-97)."""
    active_limits = limits or InspectionLimits()
    file_path = Path(path)
    if not file_path.exists() or not file_path.is_file():
        raise ValidationError(
            message=f"Tabular file '{file_path}' does not exist.",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    suffix = file_path.suffix.lower()
    if suffix == ".xls":
        raise ValidationError(
            message=(
                "Legacy '.xls' BIFF spreadsheets are not supported (D-42). "
                "Please convert the file to '.xlsx' or '.csv'."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )
    if suffix in (".csv", ".tsv"):
        return _inspect_csv(
            file_path,
            encoding=encoding,
            delimiter=delimiter,
            limits=active_limits,
        )
    if suffix == ".xlsx":
        return _inspect_xlsx(
            file_path,
            sheet_name=sheet_name,
            limits=active_limits,
        )

    raise ValidationError(
        message=f"Unsupported tabular file extension '{suffix}'; expected .csv, .tsv, or .xlsx.",
        error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
    )


def iter_tabular_rows(
    report: InspectionReport,
    *,
    limits: InspectionLimits | None = None,
) -> Iterator[tuple[int, list[str | None] | MalformedRowRecord]]:
    """Stream all data rows `(1_based_line_number, cells_or_malformed)` from an inspected file."""
    active_limits = limits or InspectionLimits()
    expected_cols = len(report.normalized_columns)

    if report.file_format == FileFormat.CSV:
        enc = report.encoding or "utf-8"
        delim = report.delimiter or ","
        with report.file_path.open("r", encoding=enc, newline="") as f:
            reader = csv.reader(f, delimiter=delim)
            next(reader, None)  # skip header
            for line_idx, row in enumerate(reader, start=2):
                if len(row) != expected_cols:
                    yield (
                        line_idx,
                        MalformedRowRecord(
                            row_number=line_idx,
                            reason=f"Expected {expected_cols} columns, got {len(row)}",
                            raw_preview=",".join(row)[:120],
                        ),
                    )
                    continue
                oversized = next(
                    (
                        c
                        for c in row
                        if len(c.encode("utf-8", errors="replace")) > active_limits.max_cell_bytes
                    ),
                    None,
                )
                if oversized is not None:
                    msg = f"Cell exceeds maximum size of {active_limits.max_cell_bytes} bytes"
                    yield (
                        line_idx,
                        MalformedRowRecord(
                            row_number=line_idx,
                            reason=msg,
                            raw_preview=oversized[:80],
                        ),
                    )
                    continue
                yield line_idx, [None if cell == "" else cell for cell in row]
        return

    # XLSX streaming
    import openpyxl  # noqa: PLC0415

    wb = openpyxl.load_workbook(
        filename=report.file_path,
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    try:
        sheet_title = report.selected_sheet or wb.sheetnames[0]
        ws = wb[sheet_title]
        row_iter = ws.iter_rows(values_only=True)
        next(row_iter, None)  # skip header
        for line_idx, row in enumerate(row_iter, start=2):
            formatted = [_format_xlsx_cell(c) for c in row]
            if len(formatted) < expected_cols:
                formatted.extend([None] * (expected_cols - len(formatted)))
            elif len(formatted) > expected_cols:
                formatted = formatted[:expected_cols]
            oversized = next(
                (
                    c
                    for c in formatted
                    if c is not None
                    and len(c.encode("utf-8", errors="replace")) > active_limits.max_cell_bytes
                ),
                None,
            )
            if oversized is not None:
                msg = f"Cell exceeds maximum size of {active_limits.max_cell_bytes} bytes"
                yield (
                    line_idx,
                    MalformedRowRecord(
                        row_number=line_idx,
                        reason=msg,
                        raw_preview=oversized[:80],
                    ),
                )
                continue
            yield line_idx, formatted
    finally:
        wb.close()
