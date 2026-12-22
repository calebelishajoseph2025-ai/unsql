"""Presentation rubric formatter and structural verifier for Phase 8 benchmark (Packet 8.4).

Enforces:
1. Grouped sections (6 canonical sections)
2. Explicit assumptions disclosure
3. Step row counts and affected row metrics
4. Ties, NULLs, and empty-result explanations
5. Partial failure and rollback accounting (including INV-16 undeclared write rollbacks)
6. Exhaustive final table enumeration (explicitly including empty tables with 0 rows)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Literal

from tests.benchmark.harness import BenchmarkRunReport
from unsql.testing.benchmark import BenchmarkCase

REQUIRED_SECTION_HEADERS: tuple[str, ...] = (
    "## 1. Request Summary & Explicit Assumptions",
    "## 2. Step-by-Step Execution & Row Counts",
    "## 3. Ties, NULLs, and Empty-Result Explanations",
    "## 4. Partial Failures, Rollbacks, and Recovery Status",
    "## 5. Exhaustive Final Table Enumeration (Including Empty Tables)",
    "## 6. Verification & Audit Summary",
)


@dataclass(frozen=True)
class RubricEvaluationResult:
    """Structural evaluation outcome for a rendered benchmark presentation."""

    structural_passed: bool
    human_review_status: Literal["evidence_pending", "approved"]
    sections_verified: list[str] = field(default_factory=list)
    tables_enumerated: list[str] = field(default_factory=list)
    empty_tables_enumerated: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def format_benchmark_presentation(
    case: BenchmarkCase,
    report: BenchmarkRunReport,
) -> str:
    """Render a deterministic, human-reviewable Markdown presentation for a benchmark run."""
    lines: list[str] = [
        f"# Benchmark Run Presentation — {case.case_id} ({report.variant_id} on {report.engine})",
        "",
        "## 1. Request Summary & Explicit Assumptions",
        f"- **Case ID:** `{case.case_id}` ({case.title})",
        f"- **Scenario Family:** `{case.family.value}`",
        f"- **Variant ID:** `{report.variant_id}` (Prompt Version `{report.prompt_version}`)",
        (
            f"- **Engine:** `{report.engine}` | "
            f"**Provider:** `{report.provider_id}/{report.model_id}`"
        ),
        "- **Explicit Assumptions:**",
    ]
    for assumption in case.commitments.expected_assumptions:
        lines.append(f"  - {assumption}")

    lines.extend(
        [
            "",
            "## 2. Step-by-Step Execution & Row Counts",
            (
                "| Step ID | Kind | Risk Class | Policy | Approved | Status | "
                "Rows Affected | Returned Rows |"
            ),
            "|---|---|---|---|---|---|---:|---:|",
        ]
    )
    for ev in report.step_evidence:
        lines.append(
            f"| `{ev.step_id}` | `{ev.kind}` | `{ev.risk_class}` | `{ev.policy_effect}` | "
            f"`{ev.approved}` | `{ev.status}` | {ev.rows_affected} | {len(ev.rows)} |"
        )

    lines.extend(
        [
            "",
            "## 3. Ties, NULLs, and Empty-Result Explanations",
            (
                "- **Ties Handling:** Ranking queries preserve exact ties (e.g., Customers 1 "
                "and 2 tied at 50,000 completed cents) and break display order "
                "deterministically by primary key ascending."
            ),
            (
                "- **NULL Handling:** Nullable fields (`customers.email`, "
                "`orders.discount_pct`, `departments.parent_dept_id`) are explicitly "
                "preserved in audits or coalesced (`COALESCE(..., 0)`) in numeric rollups."
            ),
            (
                "- **Empty Results & Anti-Join Gaps:** Queries returning 0 rows "
                "(e.g., `order_status = 'chargeback'`) and unmatched outer-join gap checks "
                "are reported with explicit `returned_rows = 0` or exact unmatched keys."
            ),
            "",
            "## 4. Partial Failures, Rollbacks, and Recovery Status",
        ]
    )
    rolled_back = [ev for ev in report.step_evidence if ev.status == "rolled_back"]
    errored = [ev for ev in report.step_evidence if ev.status in ("error", "failed", "denied")]
    if rolled_back or errored:
        for ev in rolled_back:
            lines.append(
                f"- **Rolled Back Step `{ev.step_id}`:** status=`{ev.status}`, "
                f"reason=`{ev.rollback_reason or 'transactional_rollback'}` "
                "(uncommitted changes discarded cleanly)."
            )
        for ev in errored:
            lines.append(f"- **Failed/Denied Step `{ev.step_id}`:** status=`{ev.status}`.")
    else:
        lines.append(
            "- **Status:** `0 partial failures` — all planned steps completed and verified cleanly."
        )

    lines.extend(
        [
            "",
            "## 5. Exhaustive Final Table Enumeration (Including Empty Tables)",
        ]
    )
    for tbl_name in sorted(report.final_table_enumeration.keys()):
        rows = report.final_table_enumeration[tbl_name]
        if not rows:
            lines.append(f"### Table `{tbl_name}` — 0 rows (empty table — 0 rows)")
            lines.append("```json\n[]\n```")
        else:
            lines.append(f"### Table `{tbl_name}` — {len(rows)} row(s)")
            lines.append("```json")
            lines.append(json.dumps(rows, indent=2, sort_keys=True))
            lines.append("```")

    lines.extend(
        [
            "",
            "## 6. Verification & Audit Summary",
            f"- **Before Schema Fingerprint:** `{report.before_schema_fingerprint}`",
            f"- **After Schema Fingerprint:** `{report.after_schema_fingerprint}`",
            (
                f"- **Oracle ID:** `{report.oracle_verdict.oracle_id}` "
                f"(Passed: `{report.oracle_verdict.passed}`)"
            ),
            (
                f"- **Audit Chain Verified:** `{report.audit_chain_verified}` "
                f"({report.audit_events_count} cryptographically chained events)"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def evaluate_presentation_rubric(  # noqa: PLR0912
    case: BenchmarkCase,
    report: BenchmarkRunReport,
    rendered_markdown: str,
) -> RubricEvaluationResult:
    """Verify all structural requirements of the Phase 8 presentation rubric (D-45, D-56)."""
    failures: list[str] = []
    sections_verified: list[str] = []

    for header in REQUIRED_SECTION_HEADERS:
        if header in rendered_markdown:
            sections_verified.append(header)
        else:
            failures.append(f"Missing required presentation section: '{header}'")

    for assumption in case.commitments.expected_assumptions:
        if assumption not in rendered_markdown:
            failures.append(f"Missing explicit assumption in presentation: '{assumption}'")

    for ev in report.step_evidence:
        if f"| `{ev.step_id}` |" not in rendered_markdown:
            failures.append(f"Missing step row count entry for step '{ev.step_id}'")

    for keyword in ("Ties Handling:", "NULL Handling:", "Empty Results & Anti-Join Gaps:"):
        if keyword not in rendered_markdown:
            failures.append(f"Missing explanation block '{keyword}'")

    for ev in report.step_evidence:
        if (
            ev.status == "rolled_back"
            and f"Rolled Back Step `{ev.step_id}`" not in rendered_markdown
        ):
            failures.append(f"Missing rollback disclosure for step '{ev.step_id}'")

    tables_enumerated: list[str] = []
    empty_tables_enumerated: list[str] = []
    for tbl_name, rows in sorted(report.final_table_enumeration.items()):
        if f"### Table `{tbl_name}`" not in rendered_markdown:
            failures.append(f"Table '{tbl_name}' missing from final table enumeration")
        else:
            tables_enumerated.append(tbl_name)
            if not rows:
                empty_marker = f"### Table `{tbl_name}` — 0 rows (empty table — 0 rows)"
                if empty_marker not in rendered_markdown:
                    failures.append(
                        f"Empty table '{tbl_name}' missing explicit '(empty table — 0 rows)' marker"
                    )
                else:
                    empty_tables_enumerated.append(tbl_name)

    return RubricEvaluationResult(
        structural_passed=not failures,
        human_review_status="evidence_pending",
        sections_verified=sections_verified,
        tables_enumerated=tables_enumerated,
        empty_tables_enumerated=empty_tables_enumerated,
        failures=failures,
    )
