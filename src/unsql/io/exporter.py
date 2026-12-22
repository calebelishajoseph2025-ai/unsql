"""Safe CSV and JSON result export with formula neutralization, redaction, and audit (Packet 9.7).

Implements D-42, D-99, INV-02, INV-04, INV-10, and INV-15.
"""

from __future__ import annotations

import base64
import csv
import datetime
import json
import os
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError, ValidationError
from unsql.domain.ids import generate_id
from unsql.engines.execution import HARD_MAX_ROWS, ExecutionLimits
from unsql.events.audit import RedactorProtocol
from unsql.io.paths import PathPolicy, compute_file_sha256, resolve_export_path
from unsql.runtime.gateway import ExecutionGateway
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement

MAX_EXPORT_ROWS = 1_000_000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class ExportFormat(StrEnum):
    """Supported safe export output formats (D-99)."""

    CSV = "csv"
    JSON = "json"


@dataclass(frozen=True)
class ExportReport:
    """Completed export report with path, counts, truncation, and SHA-256 digest."""

    output_path: Path
    export_format: ExportFormat
    columns: list[str]
    rows_exported: int
    truncated: bool
    neutralized_cells_count: int
    redacted_columns: list[str]
    file_sha256: str


def neutralize_csv_cell(val: Any) -> tuple[Any, bool]:
    """Neutralize spreadsheet formula injection in a CSV cell per D-42 and D-99.

    Rules:
    - Numeric typed cells (`int`, `float`, `Decimal`, excluding `bool`) are NOT prefixed.
    - `None` becomes `""`.
    - `bytes`/`bytearray`/`memoryview` become base64 strings.
    - Text strings starting with `=`, `+`, `-`, `@`, `\\t`, or `\\r` are prefixed with `'`.
    Returns `(formatted_value, was_neutralized)`.
    """
    if val is None:
        return "", False
    if isinstance(val, bool):
        return ("true" if val else "false"), False
    if isinstance(val, (int, float, Decimal)):
        return val, False
    if isinstance(val, (bytes, bytearray, memoryview)):
        b64 = base64.b64encode(bytes(val)).decode("ascii")
        return b64, False

    text = str(val)
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}", True
    return text, False


def _serialize_json_value(val: Any) -> Any:
    """Serialize a cell value for JSON export per D-99 (Decimals as strings, bytes as base64)."""
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(val)).decode("ascii")
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.isoformat()
    return str(val)


def _apply_cell_redaction(
    val: Any,
    *,
    is_redacted_column: bool,
    redactor: RedactorProtocol | None,
) -> Any:
    """Apply column-level and pattern-level redaction before export (INV-15)."""
    if is_redacted_column:
        return "[REDACTED]"
    if redactor is not None and isinstance(val, str):
        wrapped = redactor.redact({"v": val})
        return wrapped.get("v", val)
    return val


def _open_export_writer(target_path: Path, *, overwrite_existing: bool) -> tuple[Any, Path]:
    """Open an exclusive file handle (`"x"`) for writing export output (D-99)."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite_existing:
        f = target_path.open("x", encoding="utf-8", newline="")
        return f, target_path

    # Write to a sibling exclusive temp file then atomically replace target
    short_id = generate_id("tmp_")[4:14].lower()
    tmp_path = target_path.parent / f".{target_path.name}.{short_id}.tmp"
    f = tmp_path.open("x", encoding="utf-8", newline="")
    return f, tmp_path


def export_query_results(  # noqa: PLR0912, PLR0913, PLR0915
    *,
    gateway: ExecutionGateway,
    sql: str,
    output_path: str | Path,
    export_format: ExportFormat,
    path_policy: PathPolicy,
    actor: Actor | None = None,
    parameters: dict[str, Any] | None = None,
    max_rows: int = MAX_EXPORT_ROWS,
    overwrite_approved: bool = False,
    redacted_columns: set[str] | None = None,
    redact_sensitive_columns: bool = True,
    redactor: RedactorProtocol | None = None,
) -> ExportReport:
    """Execute a read query through `ExecutionGateway` and stream safe CSV/JSON output (D-99)."""
    eff_actor = actor or Actor(id="user:operator", kind="operator")
    if max_rows < 1 or max_rows > MAX_EXPORT_ROWS:
        raise ValidationError(
            message=f"Export max_rows must be between 1 and {MAX_EXPORT_ROWS} (D-99).",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    # 1. Verify path confinement, symlink absence, and overwrite authorization first (D-99)
    resolved_path = resolve_export_path(
        output_path,
        policy=path_policy,
        actor=eff_actor,
        overwrite_approved=overwrite_approved,
        audit_writer=gateway.audit_writer,
    )
    canonical_target = resolved_path.canonical_path

    # 2. Parse and analyze query to enforce read-only export rule (D-99)
    snapshot = gateway.adapter.introspect()
    parsed = parse_statement(sql, dialect=gateway.context.engine)
    analyzed = analyze_statement(
        parsed,
        parameters=parameters,
        schema_snapshot=snapshot,
        dialect=gateway.context.engine,
    )
    if analyzed.risk_class != "read":
        if gateway.audit_writer is not None:
            gateway.audit_writer.append(
                event_type="io.export_denied",
                payload={
                    "canonical_path": str(canonical_target),
                    "risk_class": analyzed.risk_class,
                    "reason": "Export source query must be a read query (D-99)",
                },
                correlation_id=generate_id("cor_"),
                actor=eff_actor,
            )
        raise PolicyError(
            message=(
                f"Export source query must be a read statement, got risk_class="
                f"'{analyzed.risk_class}' (D-99)."
            ),
            error_code=ErrorCode.POLICY_DENIED,
        )

    # Determine sensitive columns from referenced tables + explicit redacted_columns
    effective_redacted: set[str] = {c.lower() for c in (redacted_columns or set())}
    if redact_sensitive_columns:
        ref_tables = {r.lower() for r in analyzed.read_resources}
        for tbl in snapshot.tables:
            if tbl.name.lower() in ref_tables:
                for col in tbl.columns:
                    if col.sensitive:
                        effective_redacted.add(col.name.lower())

    corr_id = generate_id("cor_")
    if gateway.audit_writer is not None:
        gateway.audit_writer.append(
            event_type="io.export_started",
            payload={
                "canonical_path": str(canonical_target),
                "export_format": export_format.value,
                "max_rows": max_rows,
                "redacted_columns": sorted(effective_redacted),
            },
            correlation_id=corr_id,
            actor=eff_actor,
        )

    # 3. Execute read query through ExecutionGateway with bounded row limit
    resp = gateway.execute(
        sql,
        parameters,
        purpose=f"Export query results to {canonical_target.name}",
        actor=eff_actor,
        read_only=True,
        limits=ExecutionLimits(max_rows=min(max_rows, HARD_MAX_ROWS)),
    )

    columns = list(resp.columns)
    neutralized_count = 0
    rows_written = 0

    f_handle, write_path = _open_export_writer(
        canonical_target,
        overwrite_existing=resolved_path.overwrite_existing,
    )
    try:
        if export_format == ExportFormat.CSV:
            writer = csv.writer(f_handle, lineterminator="\n")
            writer.writerow(columns)
            for row_dict in resp.rows:
                out_row: list[Any] = []
                for col_name in columns:
                    raw_val = row_dict.get(col_name)
                    red_val = _apply_cell_redaction(
                        raw_val,
                        is_redacted_column=(col_name.lower() in effective_redacted),
                        redactor=redactor,
                    )
                    cell_val, was_neut = neutralize_csv_cell(red_val)
                    if was_neut:
                        neutralized_count += 1
                    out_row.append(cell_val)
                writer.writerow(out_row)
                rows_written += 1
        else:
            # Stream JSON structure {"columns": [...], "rows": [...], "truncated": bool}
            f_handle.write('{\n  "columns": ')
            f_handle.write(json.dumps(columns, ensure_ascii=False))
            f_handle.write(',\n  "rows": [')
            for idx, row_dict in enumerate(resp.rows):
                prefix = "\n    " if idx == 0 else ",\n    "
                serialized_row: dict[str, Any] = {}
                for col_name in columns:
                    raw_val = row_dict.get(col_name)
                    red_val = _apply_cell_redaction(
                        raw_val,
                        is_redacted_column=(col_name.lower() in effective_redacted),
                        redactor=redactor,
                    )
                    serialized_row[col_name] = _serialize_json_value(red_val)
                f_handle.write(prefix + json.dumps(serialized_row, ensure_ascii=False))
                rows_written += 1
            f_handle.write(
                f'\n  ],\n  "truncated": {"true" if resp.result.truncated else "false"}\n}}\n'
            )

        f_handle.flush()
        os.fsync(f_handle.fileno())
    finally:
        f_handle.close()

    if write_path != canonical_target:
        os.replace(write_path, canonical_target)

    file_sha = compute_file_sha256(canonical_target)
    if gateway.audit_writer is not None:
        gateway.audit_writer.append(
            event_type="io.export_completed",
            payload={
                "canonical_path": str(canonical_target),
                "export_format": export_format.value,
                "rows_exported": rows_written,
                "truncated": resp.result.truncated,
                "neutralized_cells_count": neutralized_count,
                "redacted_columns": sorted(effective_redacted),
                "file_sha256": file_sha,
            },
            correlation_id=corr_id,
            actor=eff_actor,
        )

    return ExportReport(
        output_path=canonical_target,
        export_format=export_format,
        columns=columns,
        rows_exported=rows_written,
        truncated=resp.result.truncated,
        neutralized_cells_count=neutralized_count,
        redacted_columns=sorted(effective_redacted),
        file_sha256=file_sha,
    )
