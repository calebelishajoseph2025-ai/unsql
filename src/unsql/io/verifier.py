"""Deterministic post-import verification of live database state (Packet 9.6).

Implements D-84, D-98, and INV-11 (verification from observed live database state).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from unsql.domain.contracts import Actor
from unsql.io.import_executor import ImportExecutionReport
from unsql.io.schema_proposal import SchemaProposal
from unsql.runtime.gateway import ExecutionGateway


@dataclass(frozen=True)
class ImportVerificationReport:
    """Observed live verification outcome for a completed file import (ROADMAP 9.6, INV-11)."""

    passed: bool
    table_name: str
    expected_row_count: int
    observed_row_count: int
    rows_read: int
    rows_inserted: int
    rows_rejected: int
    inferred_schema_verified: bool
    null_behavior_verified: bool
    null_counts_by_column: dict[str, int] = field(default_factory=dict)
    representative_rows: list[dict[str, Any]] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def verify_imported_table(  # noqa: PLR0913
    *,
    gateway: ExecutionGateway,
    proposal: SchemaProposal,
    execution_report: ImportExecutionReport,
    pre_existing_row_count: int = 0,
    sample_limit: int = 5,
    actor: Actor | None = None,
) -> ImportVerificationReport:
    """Verify imported table existence, row counts, schema, NULLs, and sample rows (INV-11)."""
    eff_actor = actor or Actor(id="user:operator", kind="operator")
    failures: list[str] = []
    table_name = proposal.table_name
    expected_rows = pre_existing_row_count + execution_report.rows_inserted

    if execution_report.status != "committed":
        failures.append(
            f"Import execution status is '{execution_report.status}', expected 'committed'."
        )

    if (
        execution_report.rows_read
        != execution_report.rows_inserted + execution_report.rows_rejected
    ):
        failures.append(
            f"Row accounting mismatch: rows_read ({execution_report.rows_read}) != "
            f"rows_inserted ({execution_report.rows_inserted}) + "
            f"rows_rejected ({execution_report.rows_rejected})."
        )

    snapshot = gateway.adapter.introspect()
    live_table = next(
        (t for t in snapshot.tables if t.name.lower() == table_name.lower()),
        None,
    )
    if live_table is None:
        failures.append(f"Target table '{table_name}' does not exist in live schema.")
        return ImportVerificationReport(
            passed=False,
            table_name=table_name,
            expected_row_count=expected_rows,
            observed_row_count=0,
            rows_read=execution_report.rows_read,
            rows_inserted=execution_report.rows_inserted,
            rows_rejected=execution_report.rows_rejected,
            inferred_schema_verified=False,
            null_behavior_verified=False,
            null_counts_by_column={},
            representative_rows=[],
            failures=failures,
        )

    # 1. Verify inferred schema columns exist in live table
    live_cols = {c.name.lower(): c for c in live_table.columns}
    schema_ok = True
    for col in proposal.columns:
        live_col = live_cols.get(col.name.lower())
        if live_col is None:
            schema_ok = False
            failures.append(f"Expected column '{col.name}' missing from live table '{table_name}'.")

    # 2. Verify live row count
    count_sql = f'SELECT COUNT(*) AS total_rows FROM "{table_name}";'  # noqa: S608
    count_resp = gateway.execute(
        count_sql,
        purpose=f"Verify imported row count in '{table_name}'",
        actor=eff_actor,
        read_only=True,
    )
    row_0 = count_resp.rows[0] if count_resp.rows else {}
    count_val = row_0.get("total_rows") if "total_rows" in row_0 else row_0.get("TOTAL_ROWS")
    observed_rows = int(count_val) if count_val is not None else 0
    if observed_rows != expected_rows:
        failures.append(
            f"Row count mismatch in '{table_name}': expected {expected_rows}, "
            f"observed {observed_rows}."
        )

    # 3. Verify NULL counts per column and non-nullable constraints
    null_counts: dict[str, int] = {}
    null_ok = True
    for col in proposal.columns:
        if col.name.lower() not in live_cols:
            continue
        null_sql = (
            f'SELECT COUNT(*) - COUNT("{col.name}") AS null_cnt '  # noqa: S608
            f'FROM "{table_name}";'
        )
        null_resp = gateway.execute(
            null_sql,
            purpose=f"Verify NULL count for '{table_name}.{col.name}'",
            actor=eff_actor,
            read_only=True,
        )
        null_row = null_resp.rows[0] if null_resp.rows else {}
        null_val = null_row.get("null_cnt") if "null_cnt" in null_row else null_row.get("NULL_CNT")
        ncnt = int(null_val) if null_val is not None else 0
        null_counts[col.name] = ncnt
        if not col.nullable and ncnt > 0:
            null_ok = False
            failures.append(f"Non-nullable column '{col.name}' contains {ncnt} NULL value(s).")

    # 4. Capture representative values from live table
    col_projection = ", ".join(
        f'"{c.name}"' for c in proposal.columns if c.name.lower() in live_cols
    )
    rep_rows: list[dict[str, Any]] = []
    if col_projection:
        sample_sql = (
            f'SELECT {col_projection} FROM "{table_name}" '  # noqa: S608
            f"LIMIT {max(1, int(sample_limit))};"
        )
        sample_resp = gateway.execute(
            sample_sql,
            purpose=f"Capture representative sample rows from '{table_name}'",
            actor=eff_actor,
            read_only=True,
        )
        rep_rows = list(sample_resp.rows)

    passed = len(failures) == 0 and schema_ok and null_ok
    return ImportVerificationReport(
        passed=passed,
        table_name=table_name,
        expected_row_count=expected_rows,
        observed_row_count=observed_rows,
        rows_read=execution_report.rows_read,
        rows_inserted=execution_report.rows_inserted,
        rows_rejected=execution_report.rows_rejected,
        inferred_schema_verified=schema_ok,
        null_behavior_verified=null_ok,
        null_counts_by_column=null_counts,
        representative_rows=rep_rows,
        failures=failures,
    )
