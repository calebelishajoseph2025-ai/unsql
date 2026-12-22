"""Execution primitives, result limits, and outcome tracking.

Enforces D-13, D-74, INV-02, and INV-10.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DEFAULT_MAX_ROWS = 1000
HARD_MAX_ROWS = 100_000
DEFAULT_MAX_CELL_BYTES = 64 * 1024  # 64 KiB
HARD_MAX_CELL_BYTES = 1024 * 1024  # 1 MiB


@dataclass(frozen=True)
class ExecutionLimits:
    """Configurable boundaries on query results per D-74."""

    max_rows: int = DEFAULT_MAX_ROWS
    max_cell_bytes: int = DEFAULT_MAX_CELL_BYTES

    def __post_init__(self) -> None:
        if self.max_rows < 1:
            raise ValueError(f"max_rows must be >= 1, got {self.max_rows}")
        if self.max_rows > HARD_MAX_ROWS:
            msg = f"max_rows exceeds hard maximum of {HARD_MAX_ROWS}, got {self.max_rows}"
            raise ValueError(msg)
        if self.max_cell_bytes < 1:
            raise ValueError(f"max_cell_bytes must be >= 1, got {self.max_cell_bytes}")
        if self.max_cell_bytes > HARD_MAX_CELL_BYTES:
            msg = (
                f"max_cell_bytes exceeds hard maximum of {HARD_MAX_CELL_BYTES}, "
                f"got {self.max_cell_bytes}"
            )
            raise ValueError(msg)


DEFAULT_LIMITS = ExecutionLimits()


def unique_column_names(columns: list[str]) -> list[str]:
    """Give duplicate labels stable, distinct keys without shadowing real labels."""
    reserved = set(columns)
    seen: set[str] = set()
    names: list[str] = []
    for column in columns:
        name = column
        suffix = 2
        while name in seen or (name != column and name in reserved):
            name = f"{column}_{suffix}"
            suffix += 1
        names.append(name)
        seen.add(name)
    return names


def format_cell_value(val: Any, max_cell_bytes: int) -> tuple[Any, bool]:
    """Format single cell value and truncate if byte size exceeds limit."""
    if val is None:
        return None, False

    if isinstance(val, (int, float, bool)):
        return val, False

    if isinstance(val, bytes):
        if len(val) > max_cell_bytes:
            truncated = val[:max_cell_bytes]
            return truncated, True
        return val, False

    str_val = str(val)
    encoded = str_val.encode("utf-8")
    if len(encoded) > max_cell_bytes:
        # Truncate at UTF-8 byte boundary
        truncated_str = encoded[:max_cell_bytes].decode("utf-8", errors="ignore")
        return truncated_str + " [TRUNCATED]", True

    return str_val, False


def format_execution_rows(
    columns: list[str],
    raw_rows: list[Any],
    *,
    limits: ExecutionLimits | None = None,
) -> tuple[list[dict[str, Any]], bool, int]:
    """Format raw rows into bounded dicts and track truncation (D-74).

    Returns: (formatted_rows, truncated, rows_withheld)
    """
    lim = limits or DEFAULT_LIMITS
    formatted_rows: list[dict[str, Any]] = []
    truncated = False
    rows_withheld = 0

    total_rows = len(raw_rows)
    if total_rows > lim.max_rows:
        truncated = True
        rows_withheld = total_rows - lim.max_rows
        rows_to_process = raw_rows[: lim.max_rows]
    else:
        rows_to_process = raw_rows

    for r in rows_to_process:
        row_dict: dict[str, Any] = {}
        for index, col in enumerate(columns):
            if isinstance(r, Mapping):
                raw_val = r[col]
            else:
                raw_val = r[index] if hasattr(r, "__getitem__") else getattr(r, col, None)
            formatted_val, cell_truncated = format_cell_value(raw_val, lim.max_cell_bytes)
            if cell_truncated:
                truncated = True
            row_dict[col] = formatted_val
        formatted_rows.append(row_dict)

    return formatted_rows, truncated, rows_withheld
