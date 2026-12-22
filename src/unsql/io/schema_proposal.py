"""Deterministic column type inference, schema proposals, and override contracts (Packet 9.3).

Implements D-97, INV-04 (fail closed on invalid overrides), and INV-06 (deterministic inference).
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from unsql.domain.errors import ErrorCode, ValidationError
from unsql.io.inspector import InspectionReport, normalize_identifier

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_REAL_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_ISO_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ISO_TS_PREFIX_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}")

_BOOL_TRUE_SET = frozenset({"true", "yes", "1"})
_BOOL_FALSE_SET = frozenset({"false", "no", "0"})
_BOOL_ALL_SET = _BOOL_TRUE_SET | _BOOL_FALSE_SET
_MIN_LEADING_ZERO_LEN = 2


class LogicalColumnType(StrEnum):
    """Canonical logical column types inferred by UNSQL (D-97)."""

    INTEGER = "INTEGER"
    REAL = "REAL"
    BOOLEAN = "BOOLEAN"
    DATE = "DATE"
    TIMESTAMP = "TIMESTAMP"
    TEXT = "TEXT"


@dataclass(frozen=True)
class InferredColumnSpec:
    """Inferred or overridden schema specification for a single column."""

    name: str
    source_header: str
    logical_type: LogicalColumnType
    sql_type: str
    nullable: bool
    confidence: float
    non_null_count: int
    null_count: int
    sample_values: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ColumnOverride:
    """User override specification for a single column in a SchemaProposal."""

    new_name: str | None = None
    logical_type: LogicalColumnType | None = None
    nullable: bool | None = None


@dataclass(frozen=True)
class SchemaProposal:
    """Deterministic table schema proposal for an inspected tabular file."""

    table_name: str
    engine: str
    columns: list[InferredColumnSpec]
    sample_row_count: int
    confirmed: bool = False
    warnings: list[str] = field(default_factory=list)


def sql_type_for_engine(logical_type: LogicalColumnType, engine: str) -> str:  # noqa: PLR0911, PLR0912
    """Map a LogicalColumnType to the engine-specific SQL type string per D-97.

    On PostgreSQL, `REAL` maps to `NUMERIC` (exact decimal).
    On Oracle, `TEXT` maps to `VARCHAR2(4000)` and `REAL` maps to `NUMBER`.
    """
    eng = engine.strip().lower()
    if eng in ("postgres", "postgresql"):
        if logical_type == LogicalColumnType.REAL:
            return "NUMERIC"
    elif eng == "oracle":
        if logical_type == LogicalColumnType.TEXT:
            return "VARCHAR2(4000)"
        if logical_type == LogicalColumnType.REAL:
            return "NUMBER"
    elif eng in ("mssql", "sqlserver", "tsql"):
        if logical_type == LogicalColumnType.BOOLEAN:
            return "BIT"
        if logical_type == LogicalColumnType.TIMESTAMP:
            return "DATETIME2"
        if logical_type == LogicalColumnType.TEXT:
            return "NVARCHAR(4000)"
        if logical_type == LogicalColumnType.REAL:
            return "FLOAT"
    elif eng == "db2":
        if logical_type == LogicalColumnType.TEXT:
            return "VARCHAR(4000)"
        if logical_type == LogicalColumnType.REAL:
            return "DECIMAL(18, 6)"
        if logical_type == LogicalColumnType.BOOLEAN:
            return "BOOLEAN"
    elif eng in ("clickhouse", "ch"):
        if logical_type == LogicalColumnType.INTEGER:
            return "Int64"
        if logical_type == LogicalColumnType.REAL:
            return "Float64"
        if logical_type == LogicalColumnType.TEXT:
            return "String"
        if logical_type == LogicalColumnType.BOOLEAN:
            return "Bool"
        if logical_type == LogicalColumnType.DATE:
            return "Date32"
        if logical_type == LogicalColumnType.TIMESTAMP:
            return "DateTime64(3)"
    elif eng == "duckdb":
        if logical_type == LogicalColumnType.REAL:
            return "DOUBLE"
        if logical_type == LogicalColumnType.TEXT:
            return "VARCHAR"
    return logical_type.value


def _has_leading_zero(val: str) -> bool:
    """Return True if `val` is numeric with a leading zero before another digit (e.g. '02138')."""
    s = val.strip()
    if not s or not (_INT_RE.fullmatch(s) or _REAL_RE.fullmatch(s)):
        return False
    rest = s[1:] if s[0] in "+-" else s
    return len(rest) >= _MIN_LEADING_ZERO_LEN and rest[0] == "0" and rest[1].isdigit()


def _is_strict_integer(val: str) -> bool:
    s = val.strip()
    if _has_leading_zero(s):
        return False
    return bool(_INT_RE.fullmatch(s))


def _is_strict_real(val: str) -> bool:
    s = val.strip()
    if _has_leading_zero(s):
        return False
    if not _REAL_RE.fullmatch(s):
        return False
    try:
        dec = Decimal(s)
        return dec.is_finite()
    except InvalidOperation:
        return False


def _is_strict_boolean(val: str) -> bool:
    return val.strip().lower() in _BOOL_ALL_SET


def _is_iso_date(val: str) -> bool:
    s = val.strip()
    if not _ISO_DATE_RE.fullmatch(s):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _is_iso_timestamp(val: str) -> bool:
    s = val.strip()
    if _ISO_DATE_RE.fullmatch(s):
        return _is_iso_date(s)
    if not _ISO_TS_PREFIX_RE.match(s):
        return False
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        datetime.datetime.fromisoformat(norm)
        return True
    except ValueError:
        return False


def _infer_single_column(  # noqa: PLR0911
    col_name: str,
    source_header: str,
    values: list[str | None],
    *,
    engine: str,
) -> InferredColumnSpec:
    """Infer logical and SQL type for a single column from its sampled values (D-97)."""
    non_null = [v.strip() for v in values if v is not None and v.strip() != ""]
    null_count = len(values) - len(non_null)
    nullable = null_count > 0
    reps = non_null[:5]
    warnings: list[str] = []

    if not non_null:
        warnings.append(
            f"Column '{col_name}' has only NULL/empty values in sample; defaulted to TEXT."
        )
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=LogicalColumnType.TEXT,
            sql_type=sql_type_for_engine(LogicalColumnType.TEXT, engine),
            nullable=True,
            confidence=0.0,
            non_null_count=0,
            null_count=null_count,
            sample_values=[],
            warnings=warnings,
        )

    # Leading-zero check (D-97: "Values with leading zeros stay TEXT")
    leading_zero_vals = [v for v in non_null if _has_leading_zero(v)]
    if leading_zero_vals:
        warnings.append(
            f"Column '{col_name}' contains value(s) with leading zeros "
            f"(e.g. {leading_zero_vals[0]!r}); kept as TEXT (D-97)."
        )
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=LogicalColumnType.TEXT,
            sql_type=sql_type_for_engine(LogicalColumnType.TEXT, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    # Order per D-97: INTEGER, REAL, BOOLEAN, DATE, TIMESTAMP, otherwise TEXT
    if all(_is_strict_integer(v) for v in non_null):
        ltype = LogicalColumnType.INTEGER
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=ltype,
            sql_type=sql_type_for_engine(ltype, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    if all(_is_strict_real(v) for v in non_null):
        ltype = LogicalColumnType.REAL
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=ltype,
            sql_type=sql_type_for_engine(ltype, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    if all(_is_strict_boolean(v) for v in non_null):
        ltype = LogicalColumnType.BOOLEAN
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=ltype,
            sql_type=sql_type_for_engine(ltype, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    if all(_is_iso_date(v) for v in non_null):
        ltype = LogicalColumnType.DATE
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=ltype,
            sql_type=sql_type_for_engine(ltype, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    if all(_is_iso_timestamp(v) for v in non_null):
        ltype = LogicalColumnType.TIMESTAMP
        return InferredColumnSpec(
            name=col_name,
            source_header=source_header,
            logical_type=ltype,
            sql_type=sql_type_for_engine(ltype, engine),
            nullable=nullable,
            confidence=1.0,
            non_null_count=len(non_null),
            null_count=null_count,
            sample_values=reps,
            warnings=warnings,
        )

    # Check if majority of values matched a structured type and some failed (D-97 warning)
    total = len(non_null)
    candidates = [
        (LogicalColumnType.INTEGER, _is_strict_integer),
        (LogicalColumnType.REAL, _is_strict_real),
        (LogicalColumnType.BOOLEAN, _is_strict_boolean),
        (LogicalColumnType.DATE, _is_iso_date),
        (LogicalColumnType.TIMESTAMP, _is_iso_timestamp),
    ]
    for cand_type, pred in candidates:
        failed = [v for v in non_null if not pred(v)]
        passed_count = total - len(failed)
        if 0 < len(failed) < total and passed_count >= total / 2:
            warnings.append(
                f"Column '{col_name}' fell back to TEXT because {len(failed)} of {total} "
                f"non-null sample value(s) failed to parse as {cand_type.value} "
                f"(e.g. {failed[0]!r}) (D-97)."
            )
            break

    return InferredColumnSpec(
        name=col_name,
        source_header=source_header,
        logical_type=LogicalColumnType.TEXT,
        sql_type=sql_type_for_engine(LogicalColumnType.TEXT, engine),
        nullable=nullable,
        confidence=1.0 if not warnings else 0.5,
        non_null_count=len(non_null),
        null_count=null_count,
        sample_values=reps,
        warnings=warnings,
    )


def propose_table_schema(
    report: InspectionReport,
    *,
    engine: str = "sqlite",
    table_name: str | None = None,
) -> SchemaProposal:
    """Propose a deterministic table schema from an InspectionReport (D-97)."""
    resolved_table = (
        normalize_identifier(table_name, fallback_prefix="imported_table", fallback_index=1)
        if table_name is not None
        else report.table_name
    )

    columns: list[InferredColumnSpec] = []
    all_warnings: list[str] = list(report.warnings)

    for col_idx, norm_name in enumerate(report.normalized_columns):
        raw_hdr = report.raw_headers[col_idx] if col_idx < len(report.raw_headers) else norm_name
        col_values = [row[col_idx] if col_idx < len(row) else None for row in report.sampled_rows]
        spec = _infer_single_column(
            norm_name,
            raw_hdr,
            col_values,
            engine=engine,
        )
        columns.append(spec)
        all_warnings.extend(spec.warnings)

    return SchemaProposal(
        table_name=resolved_table,
        engine=engine.strip().lower(),
        columns=columns,
        sample_row_count=len(report.sampled_rows),
        confirmed=False,
        warnings=all_warnings,
    )


def apply_schema_overrides(
    proposal: SchemaProposal,
    *,
    table_name: str | None = None,
    column_overrides: Mapping[str, ColumnOverride] | None = None,
    confirmed: bool = True,
) -> SchemaProposal:
    """Apply user overrides for table name, column names, types, or nullability and confirm."""
    new_table_name = (
        normalize_identifier(table_name, fallback_prefix="imported_table", fallback_index=1)
        if table_name is not None
        else proposal.table_name
    )

    overrides = column_overrides or {}
    existing_names = {c.name for c in proposal.columns}
    unknown = set(overrides.keys()) - existing_names
    if unknown:
        raise ValidationError(
            message=f"Cannot override unknown column(s): {sorted(unknown)}.",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    updated_cols: list[InferredColumnSpec] = []
    seen_names: set[str] = set()

    for idx, col in enumerate(proposal.columns, start=1):
        ov = overrides.get(col.name)
        if ov is None:
            final_name = col.name
            final_ltype = col.logical_type
            final_nullable = col.nullable
        else:
            if ov.new_name is not None:
                final_name = normalize_identifier(
                    ov.new_name, fallback_prefix="column", fallback_index=idx
                )
            else:
                final_name = col.name
            final_ltype = ov.logical_type if ov.logical_type is not None else col.logical_type
            final_nullable = ov.nullable if ov.nullable is not None else col.nullable

        if final_name in seen_names:
            raise ValidationError(
                message=f"Column override produces duplicate column name '{final_name}'.",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
        seen_names.add(final_name)

        updated_cols.append(
            InferredColumnSpec(
                name=final_name,
                source_header=col.source_header,
                logical_type=final_ltype,
                sql_type=sql_type_for_engine(final_ltype, proposal.engine),
                nullable=final_nullable,
                confidence=1.0 if ov is not None else col.confidence,
                non_null_count=col.non_null_count,
                null_count=col.null_count,
                sample_values=list(col.sample_values),
                warnings=list(col.warnings),
            )
        )

    return SchemaProposal(
        table_name=new_table_name,
        engine=proposal.engine,
        columns=updated_cols,
        sample_row_count=proposal.sample_row_count,
        confirmed=confirmed,
        warnings=list(proposal.warnings),
    )


def coerce_cell_value(  # noqa: PLR0911, PLR0912
    raw_val: str | None,
    logical_type: LogicalColumnType,
) -> int | Decimal | bool | str | None:
    """Coerce a raw string cell value into a typed Python parameter value for SQL binding."""
    if raw_val is None:
        return None
    s = raw_val.strip()
    if s == "":
        return None

    if logical_type == LogicalColumnType.TEXT:
        return raw_val

    if logical_type == LogicalColumnType.INTEGER:
        if not _is_strict_integer(s):
            raise ValidationError(
                message=f"Value {raw_val!r} cannot be parsed as INTEGER.",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        return int(s)

    if logical_type == LogicalColumnType.REAL:
        if not _is_strict_real(s):
            raise ValidationError(
                message=f"Value {raw_val!r} cannot be parsed as REAL/NUMERIC.",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        return Decimal(s)

    if logical_type == LogicalColumnType.BOOLEAN:
        low = s.lower()
        if low in _BOOL_TRUE_SET:
            return True
        if low in _BOOL_FALSE_SET:
            return False
        raise ValidationError(
            message=f"Value {raw_val!r} is not a valid BOOLEAN token (D-97).",
            error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
        )

    if logical_type == LogicalColumnType.DATE:
        if not _is_iso_date(s):
            raise ValidationError(
                message=f"Value {raw_val!r} is not a valid ISO 8601 DATE (YYYY-MM-DD).",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        return s

    if logical_type == LogicalColumnType.TIMESTAMP:
        if not _is_iso_timestamp(s):
            raise ValidationError(
                message=f"Value {raw_val!r} is not a valid ISO 8601 TIMESTAMP.",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        return s

    return raw_val
