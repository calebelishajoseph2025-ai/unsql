"""Model Context Protocol (MCP) server implementation for UNSQL (D-44, D-101, D-117, D-144).

Exposes the safety-enforced SQL runtime over stdio transport to external agentic clients
without introducing a secondary execution path.
"""

from __future__ import annotations

import asyncio
from typing import Any

from mcp.server.mcpserver import MCPServer

from unsql.domain.contracts import Actor
from unsql.domain.errors import PolicyError
from unsql.domain.redaction import Redactor
from unsql.events.bus import Event
from unsql.mcp.rate_limiter import RateLimiter
from unsql.mcp.tools import format_denied_result, format_execution_result
from unsql.workflow.app_service import AppService


def create_mcp_server(  # noqa: PLR0915
    app_service: AppService,
    *,
    client_name: str = "default",
    rate_limiter: RateLimiter | None = None,
) -> MCPServer:
    """Create and configure an MCPServer instance over AppService (Rank 7)."""
    server = MCPServer(name="unsql", version="1.0.0")
    actor = Actor(kind="mcp", id=f"mcp:{client_name}")
    limiter = rate_limiter or RateLimiter(max_requests=60, window_seconds=60.0)
    serial_lock = asyncio.Lock()
    redactor = Redactor()

    def _emit_audit(
        tool_name: str,
        params: dict[str, Any],
        outcome: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Publish MCP tool invocation audit event onto central EventBus (D-62, D-144)."""
        bus = app_service.gateway.event_bus
        if bus is not None:
            adapter = app_service.gateway.adapter
            ctx = getattr(adapter, "context", None)
            db_name = getattr(ctx, "database_name", getattr(ctx, "database", "database"))
            sid = getattr(
                app_service.gateway,
                "session_id",
                "ses_01HZX000000000000000000001",
            )
            bus.publish(
                Event(
                    event_type="mcp.tool_called",
                    payload={
                        "tool": tool_name,
                        "parameters": redactor.redact(params),
                        "outcome": outcome,
                        "database": db_name,
                        "connection_id": app_service.gateway.connection_id,
                        "details": redactor.redact(details or {}),
                    },
                    correlation_id=sid,
                    session_id=sid,
                    actor=actor,
                )
            )

    @server.tool(
        description=(
            "Inspect database schema information including tables, "
            "columns, primary keys, and foreign keys."
        )
    )
    async def inspect_schema(table_name: str | None = None) -> dict[str, Any]:
        async with serial_lock:
            try:
                limiter.check_and_record(client_name)
                data = app_service.inspect_schema(table_name=table_name)
                _emit_audit("inspect_schema", {"table_name": table_name}, "ok")
                return data
            except Exception as exc:
                scrubbed = redactor.scrub_string(str(exc))
                _emit_audit(
                    "inspect_schema",
                    {"table_name": table_name},
                    "error",
                    {"error": scrubbed},
                )
                return {"status": "error", "error": scrubbed, "tables": []}

    @server.tool(
        description=(
            "Analyze a prompt or proposed SQL statement, classifying risk "
            "and generating a multi-step execution plan without executing writes."
        )
    )
    async def plan_query(prompt: str) -> dict[str, Any]:
        async with serial_lock:
            try:
                limiter.check_and_record(client_name)
                plan_data = app_service.plan_query(prompt)
                _emit_audit("plan_query", {"prompt": prompt}, "ok")
                return plan_data
            except Exception as exc:
                scrubbed = redactor.scrub_string(str(exc))
                _emit_audit("plan_query", {"prompt": prompt}, "error", {"error": scrubbed})
                return {"status": "error", "error": scrubbed, "steps": []}

    @server.tool(
        description=(
            "Retrieve query execution plan from the database engine "
            "without executing mutations (D-95)."
        )
    )
    async def explain_query(sql: str) -> str:
        async with serial_lock:
            try:
                limiter.check_and_record(client_name)
                plan_text = app_service.explain_query(sql, actor=actor)
                _emit_audit("explain_query", {"sql": sql}, "ok")
                return plan_text
            except Exception as exc:
                scrubbed = redactor.scrub_string(str(exc))
                _emit_audit("explain_query", {"sql": sql}, "error", {"error": scrubbed})
                return f"Error explaining query: {scrubbed}"

    @server.tool(
        description=(
            "Execute a single validated SQL statement through the "
            "policy-enforced Execution Gateway."
        )
    )
    async def execute_statement(
        sql: str,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with serial_lock:
            try:
                limiter.check_and_record(client_name)
                resp = app_service.run_statement(
                    raw_sql=sql,
                    parameters=parameters,
                    actor=actor,
                )
                formatted = format_execution_result(resp)
                _emit_audit(
                    "execute_statement",
                    {"sql": sql, "parameters": parameters or {}},
                    formatted["status"],
                    {
                        "row_count": formatted["row_count"],
                        "total_rows": formatted["total_rows"],
                        "rows_affected": formatted["rows_affected"],
                        "winning_rule_id": formatted["winning_rule_id"],
                        "reason": formatted["reason"],
                    },
                )
                return formatted
            except PolicyError as exc:
                denied_result = format_denied_result(exc)
                _emit_audit(
                    "execute_statement",
                    {"sql": sql, "parameters": parameters or {}},
                    "denied",
                    {
                        "winning_rule_id": denied_result["winning_rule_id"],
                        "reason": denied_result["reason"],
                    },
                )
                return denied_result
            except Exception as exc:
                scrubbed = redactor.scrub_string(str(exc))
                _emit_audit(
                    "execute_statement",
                    {"sql": sql, "parameters": parameters or {}},
                    "error",
                    {"error": scrubbed},
                )
                return {
                    "status": "error",
                    "columns": [],
                    "rows": [],
                    "row_count": 0,
                    "total_rows": 0,
                    "truncated": False,
                    "rows_affected": 0,
                    "error": scrubbed,
                    "winning_rule_id": None,
                    "reason": None,
                    "required_approval": None,
                }

    return server


def run_mcp_server(
    app_service: AppService,
    *,
    client_name: str = "default",
) -> None:
    """Run MCP server over standard input/output transport."""
    server = create_mcp_server(app_service, client_name=client_name)
    server.run(transport="stdio")
