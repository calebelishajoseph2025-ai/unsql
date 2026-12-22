"""MCP tool formatting, result bounds, and data sanitization helpers (D-87, D-144).

Enforces:
- 50 row maximum bounds
- 2,000 character cell limits
- Secret and credential redaction (D-32)
- Structured error and policy denial responses
"""

from __future__ import annotations

from typing import Any

from unsql.domain.errors import PolicyError
from unsql.domain.redaction import Redactor
from unsql.providers.context import ResultMinimizer
from unsql.runtime.gateway import ExecutionGatewayResponse

DEFAULT_MAX_ROWS = 50
DEFAULT_MAX_CELL_CHARS = 2000


def format_execution_result(
    resp: ExecutionGatewayResponse,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    max_cell_chars: int = DEFAULT_MAX_CELL_CHARS,
) -> dict[str, Any]:
    """Format and bound ExecutionGatewayResponse for external MCP consumption."""
    minimizer = ResultMinimizer(max_rows=max_rows, max_cell_chars=max_cell_chars)

    winning_rule = getattr(resp.decision, "winning_rule_id", None)
    reason = getattr(resp.decision, "reason", None)
    req_app = getattr(resp.decision, "required_approval_type", None)

    if resp.status == "ok":
        raw_rows = resp.rows or []
        total_rows = len(raw_rows)
        minimized_rows = minimizer.minimize(raw_rows)
        cols = resp.columns or (list(minimized_rows[0].keys()) if minimized_rows else [])
        return {
            "status": "ok",
            "columns": cols,
            "rows": minimized_rows,
            "row_count": len(minimized_rows),
            "total_rows": total_rows,
            "truncated": total_rows > max_rows,
            "rows_affected": resp.rows_affected,
            "error": None,
            "winning_rule_id": winning_rule,
            "reason": reason,
            "required_approval": req_app,
        }

    redactor = Redactor()
    err_msg = resp.error_message or "Execution failed"
    scrubbed_error = redactor.scrub_string(err_msg)
    return {
        "status": "error",
        "columns": [],
        "rows": [],
        "row_count": 0,
        "total_rows": 0,
        "truncated": False,
        "rows_affected": 0,
        "error": scrubbed_error,
        "winning_rule_id": winning_rule,
        "reason": reason,
        "required_approval": req_app,
    }


def format_denied_result(exc: PolicyError) -> dict[str, Any]:
    """Format structured response for policy denial or headless approval denial."""
    decision = exc.details.get("decision") if exc.details else None
    winning_rule = getattr(decision, "winning_rule_id", None)
    reason = getattr(decision, "reason", str(exc.message))
    req_app = getattr(decision, "required_approval_type", None)

    if not winning_rule and exc.details and "approval_id" in exc.details:
        winning_rule = "approval.headless_deny"
        reason = "Action requires interactive approval but headless mode defaults to deny"
        req_app = "approval_required"

    return {
        "status": "denied",
        "columns": [],
        "rows": [],
        "row_count": 0,
        "total_rows": 0,
        "truncated": False,
        "rows_affected": 0,
        "error": None,
        "winning_rule_id": winning_rule,
        "reason": reason,
        "required_approval": req_app,
    }
