"""Import planning: DDL and parameterized INSERT batch generation through Phase 3 (Packet 9.4).

Implements D-98, INV-01, INV-02, INV-03, and INV-07.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from unsql.domain.contracts import (
    AnalyzedStatement,
    IntendedResource,
    Plan,
    PlanStep,
    PlanTarget,
    Postcondition,
    SchemaSnapshot,
    StatementProposal,
    TableColumn,
    TableMetadata,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.domain.ids import generate_id
from unsql.io.inspector import (
    InspectionLimits,
    InspectionReport,
    MalformedRowRecord,
    iter_tabular_rows,
)
from unsql.io.schema_proposal import SchemaProposal, coerce_cell_value
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement

MAX_IMPORT_BATCH_ROWS = 500


class ExistingTableMode(StrEnum):
    """Behavior when the target table already exists in the database (D-98)."""

    FAIL = "fail"
    APPEND = "append"
    REPLACE = "replace"


class RowErrorPolicy(StrEnum):
    """Behavior when a data row fails column count or type coercion during import."""

    ABORT = "abort"
    REJECT = "reject"


@dataclass(frozen=True)
class RejectedImportRow:
    """Record of a row rejected during import planning or execution (D-98)."""

    row_number: int
    reason: str
    raw_values: list[str | None]


@dataclass(frozen=True)
class ImportPlanBundle:
    """Complete planned import bundle containing Plan, StatementProposals, and analyses."""

    plan: Plan
    proposals: list[StatementProposal]
    analyzed_statements: list[AnalyzedStatement]
    proposal_schema: SchemaProposal
    source_file_sha256: str
    on_existing: ExistingTableMode
    rows_read: int
    rows_planned: int
    rejected_rows: list[RejectedImportRow] = field(default_factory=list)


def _find_existing_table(
    table_name: str,
    snapshot: SchemaSnapshot,
) -> TableMetadata | None:
    low = table_name.lower()
    for t in snapshot.tables:
        if t.name.lower() == low:
            return t
    return None


def _verify_append_compatibility(
    existing: TableMetadata,
    proposal: SchemaProposal,
) -> None:
    """Verify that `proposal` is compatible for appending into `existing` table (D-98)."""
    existing_cols = {c.name.lower(): c for c in existing.columns}
    proposed_names = {c.name.lower() for c in proposal.columns}

    missing_in_target = [c.name for c in proposal.columns if c.name.lower() not in existing_cols]
    if missing_in_target:
        raise ValidationError(
            message=(
                f"Cannot append to existing table '{existing.name}' (incompatible schema): "
                f"column(s) {missing_in_target} do not exist in target table (D-98)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    # Check if any required non-nullable column in target is omitted
    omitted_required = [
        c.name for c in existing.columns if not c.nullable and c.name.lower() not in proposed_names
    ]
    if omitted_required:
        raise ValidationError(
            message=(
                f"Cannot append to existing table '{existing.name}' (incompatible schema): "
                f"non-nullable target column(s) {omitted_required} are missing from import (D-98)."
            ),
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )


def _project_snapshot_with_table(
    base_snapshot: SchemaSnapshot,
    proposal: SchemaProposal,
) -> SchemaSnapshot:
    """Return a projected SchemaSnapshot containing the proposed table for static analysis."""
    new_table = TableMetadata(
        name=proposal.table_name,
        columns=[
            TableColumn(
                name=c.name,
                data_type=c.sql_type,
                nullable=c.nullable,
                sensitive=False,
            )
            for c in proposal.columns
        ],
        constraints=[],
        indexes=[],
        object_fingerprint="0" * 64,
        row_level_security=False,
    )
    remaining = [t for t in base_snapshot.tables if t.name.lower() != proposal.table_name.lower()]
    return base_snapshot.model_copy(update={"tables": [*remaining, new_table]})


def _build_create_table_sql(proposal: SchemaProposal) -> str:
    col_defs: list[str] = []
    for col in proposal.columns:
        null_clause = "" if col.nullable else " NOT NULL"
        col_defs.append(f'"{col.name}" {col.sql_type}{null_clause}')
    cols_joined = ", ".join(col_defs)
    return f'CREATE TABLE "{proposal.table_name}" ({cols_joined});'


def _build_insert_batch_sql_and_params(
    proposal: SchemaProposal,
    batch_rows: list[list[Any]],
    *,
    source_file_sha256: str,
) -> tuple[str, dict[str, Any]]:
    col_list = ", ".join(f'"{c.name}"' for c in proposal.columns)
    value_tuples: list[str] = []
    params: dict[str, Any] = {"_source_file_sha256": source_file_sha256}

    for r_idx, row_vals in enumerate(batch_rows):
        placeholders: list[str] = []
        for c_idx, val in enumerate(row_vals):
            pname = f"p_r{r_idx}_c{c_idx}"
            placeholders.append(f":{pname}")
            params[pname] = val
        value_tuples.append(f"({', '.join(placeholders)})")

    sql = (
        f'INSERT INTO "{proposal.table_name}" ({col_list}) '  # noqa: S608
        f"VALUES {', '.join(value_tuples)};"
    )
    return sql, params


def build_import_plan(  # noqa: PLR0912, PLR0913, PLR0915
    *,
    report: InspectionReport,
    proposal: SchemaProposal,
    schema_snapshot: SchemaSnapshot,
    source_file_sha256: str,
    on_existing: ExistingTableMode = ExistingTableMode.FAIL,
    on_row_error: RowErrorPolicy = RowErrorPolicy.REJECT,
    batch_size: int = MAX_IMPORT_BATCH_ROWS,
    limits: InspectionLimits | None = None,
) -> ImportPlanBundle:
    """Build a multi-step Plan and StatementProposals for importing a tabular file (D-98)."""
    if batch_size < 1 or batch_size > MAX_IMPORT_BATCH_ROWS:
        raise ValidationError(
            message=f"Import batch_size must be between 1 and {MAX_IMPORT_BATCH_ROWS} (D-98).",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )
    if not source_file_sha256 or len(source_file_sha256) != 64:  # noqa: PLR2004
        raise ValidationError(
            message="Import planning requires a valid 64-char hex source_file_sha256 (D-98).",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    existing_table = _find_existing_table(proposal.table_name, schema_snapshot)
    if existing_table is not None:
        if on_existing == ExistingTableMode.FAIL:
            raise ValidationError(
                message=(
                    f"Target table '{proposal.table_name}' already exists and "
                    "on_existing='fail' (D-98)."
                ),
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
        if on_existing == ExistingTableMode.APPEND:
            _verify_append_compatibility(existing_table, proposal)

    plan_steps: list[PlanStep] = []
    proposals: list[StatementProposal] = []
    analyzed_list: list[AnalyzedStatement] = []
    prev_step_id: str | None = None
    group_id = generate_id("grp_")

    # Step A: Optional DROP TABLE when on_existing == REPLACE and table exists (D-98)
    if existing_table is not None and on_existing == ExistingTableMode.REPLACE:
        drop_step_id = generate_id("stp_")
        drop_sql = f'DROP TABLE "{proposal.table_name}";'
        drop_params: dict[str, Any] = {"_source_file_sha256": source_file_sha256}
        parsed_drop = parse_statement(drop_sql, dialect=proposal.engine)
        analyzed_drop = analyze_statement(
            parsed_drop,
            parameters=drop_params,
            step_id=drop_step_id,
            schema_snapshot=schema_snapshot,
            dialect=proposal.engine,
        )
        plan_steps.append(
            PlanStep(
                step_id=drop_step_id,
                category="destructive_structural",
                purpose=f"Drop existing table '{proposal.table_name}' for replace import (D-98)",
                targets=[PlanTarget(name=proposal.table_name, kind="table")],
                preconditions=[f"Table '{proposal.table_name}' exists"],
                postconditions=[
                    Postcondition(
                        type="table_absent",
                        parameters={"table": proposal.table_name},
                    )
                ],
                dependencies=[],
                consumes_prior_results=False,
            )
        )
        proposals.append(
            StatementProposal(
                step_id=drop_step_id,
                sql=drop_sql,
                parameters=drop_params,
                expected_kind="ddl",
                intended_resources=[IntendedResource(name=proposal.table_name, kind="table")],
                explanation=f"Drop existing table '{proposal.table_name}' before recreating",
            )
        )
        analyzed_list.append(analyzed_drop)
        prev_step_id = drop_step_id

    # Step B: CREATE TABLE when creating new or replacing
    if existing_table is None or on_existing == ExistingTableMode.REPLACE:
        create_step_id = generate_id("stp_")
        create_sql = _build_create_table_sql(proposal)
        create_params: dict[str, Any] = {"_source_file_sha256": source_file_sha256}
        parsed_create = parse_statement(create_sql, dialect=proposal.engine)
        analyzed_create = analyze_statement(
            parsed_create,
            parameters=create_params,
            step_id=create_step_id,
            schema_snapshot=schema_snapshot,
            dialect=proposal.engine,
        )
        plan_steps.append(
            PlanStep(
                step_id=create_step_id,
                category="structural",
                purpose=f"Create target table '{proposal.table_name}' for file import",
                targets=[PlanTarget(name=proposal.table_name, kind="table")],
                preconditions=[],
                postconditions=[
                    Postcondition(
                        type="table_exists",
                        parameters={"table": proposal.table_name},
                    )
                ],
                dependencies=[prev_step_id] if prev_step_id else [],
                consumes_prior_results=False,
            )
        )
        proposals.append(
            StatementProposal(
                step_id=create_step_id,
                sql=create_sql,
                parameters=create_params,
                expected_kind="ddl",
                intended_resources=[IntendedResource(name=proposal.table_name, kind="table")],
                explanation=f"Create table '{proposal.table_name}' with inferred schema",
            )
        )
        analyzed_list.append(analyzed_create)
        prev_step_id = create_step_id

    projected_snapshot = _project_snapshot_with_table(schema_snapshot, proposal)

    # Stream and coerce rows into batches of up to `batch_size` (<= 500)
    rows_read = 0
    rows_planned = 0
    rejected_rows: list[RejectedImportRow] = []
    current_batch: list[list[Any]] = []
    batch_index = 0

    def _flush_batch(batch: list[list[Any]], b_idx: int, dep_id: str | None) -> str:
        ins_step_id = generate_id("stp_")
        ins_sql, ins_params = _build_insert_batch_sql_and_params(
            proposal,
            batch,
            source_file_sha256=source_file_sha256,
        )
        parsed_ins = parse_statement(ins_sql, dialect=proposal.engine)
        analyzed_ins = analyze_statement(
            parsed_ins,
            parameters=ins_params,
            step_id=ins_step_id,
            schema_snapshot=projected_snapshot,
            dialect=proposal.engine,
        )
        plan_steps.append(
            PlanStep(
                step_id=ins_step_id,
                category="bounded_write",
                purpose=(
                    f"Insert import batch {b_idx} ({len(batch)} rows) into '{proposal.table_name}'"
                ),
                targets=[PlanTarget(name=proposal.table_name, kind="table")],
                preconditions=[f"Table '{proposal.table_name}' exists"],
                postconditions=[],
                dependencies=[dep_id] if dep_id else [],
                consumes_prior_results=False,
                group_id=group_id,
                group_label=f"Import batches into {proposal.table_name}",
            )
        )
        proposals.append(
            StatementProposal(
                step_id=ins_step_id,
                sql=ins_sql,
                parameters=ins_params,
                expected_kind="insert",
                intended_resources=[IntendedResource(name=proposal.table_name, kind="table")],
                explanation=f"Parameterized insert batch {b_idx} ({len(batch)} rows)",
            )
        )
        analyzed_list.append(analyzed_ins)
        return ins_step_id

    for line_num, item in iter_tabular_rows(report, limits=limits):
        rows_read += 1
        if isinstance(item, MalformedRowRecord):
            if on_row_error == RowErrorPolicy.ABORT:
                raise ValidationError(
                    message=f"Malformed row at line {line_num}: {item.reason}",
                    error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
                )
            rejected_rows.append(
                RejectedImportRow(
                    row_number=line_num,
                    reason=item.reason,
                    raw_values=[item.raw_preview],
                )
            )
            continue

        coerced_row: list[Any] = []
        row_failed_reason: str | None = None
        for col_spec, cell_str in zip(proposal.columns, item, strict=True):
            if (cell_str is None or cell_str.strip() == "") and not col_spec.nullable:
                row_failed_reason = f"NULL value in non-nullable column '{col_spec.name}'"
                break
            try:
                coerced_val = coerce_cell_value(cell_str, col_spec.logical_type)
                coerced_row.append(coerced_val)
            except ValidationError as exc:
                row_failed_reason = f"Column '{col_spec.name}': {exc.message}"
                break

        if row_failed_reason is not None:
            if on_row_error == RowErrorPolicy.ABORT:
                raise ValidationError(
                    message=f"Row coercion failed at line {line_num}: {row_failed_reason}",
                    error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
                )
            rejected_rows.append(
                RejectedImportRow(
                    row_number=line_num,
                    reason=row_failed_reason,
                    raw_values=list(item),
                )
            )
            continue

        current_batch.append(coerced_row)
        rows_planned += 1
        if len(current_batch) >= batch_size:
            batch_index += 1
            prev_step_id = _flush_batch(current_batch, batch_index, prev_step_id)
            current_batch = []

    if current_batch:
        batch_index += 1
        prev_step_id = _flush_batch(current_batch, batch_index, prev_step_id)

    if not plan_steps:
        raise ValidationError(
            message="Import plan produced zero executable steps (no DDL and no valid rows).",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    plan = Plan(
        plan_id=generate_id("pln_"),
        schema_fingerprint=schema_snapshot.schema_fingerprint,
        assumptions=[
            f"Source file SHA-256: {source_file_sha256}",
            f"Target table: {proposal.table_name} (on_existing={on_existing.value})",
        ],
        atomicity="all_or_nothing",
        failure_policy="stop_on_first_error",
        steps=plan_steps,
    )

    return ImportPlanBundle(
        plan=plan,
        proposals=proposals,
        analyzed_statements=analyzed_list,
        proposal_schema=proposal,
        source_file_sha256=source_file_sha256,
        on_existing=on_existing,
        rows_read=rows_read,
        rows_planned=rows_planned,
        rejected_rows=rejected_rows,
    )
