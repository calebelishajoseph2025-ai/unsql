"""Unit tests for UNSQL Model Context Protocol (MCP) server (D-44, D-101, D-117, D-144)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.bus import EventBus
from unsql.mcp.rate_limiter import RateLimiter
from unsql.mcp.server import create_mcp_server
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _create_test_app_service(
    *,
    read_only: bool = False,
    mode: str = "plan",
    actor: Actor | None = None,
) -> AppService:
    ctx = ConnectionContext(
        connection_id="con_01HZX000000000000000000001",
        engine="sqlite",
        server_version="3.45.0",
        database_name=":memory:",
        schema_name="main",
        role_name="default",
        read_only=read_only,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()

    # Seed schema
    conn = adapter.raw_connection
    assert conn is not None
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);")
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, "
        "FOREIGN KEY(user_id) REFERENCES users(id));"
    )
    conn.execute("INSERT INTO users VALUES (1, 'Alice', 'alice@example.com');")
    conn.execute("INSERT INTO users VALUES (2, 'Bob', 'bob@example.com');")
    conn.execute("INSERT INTO orders VALUES (101, 1, 99.95);")
    conn.commit()

    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    managed = load_managed_policy()
    event_bus = EventBus(redactor=Redactor())
    gateway = ExecutionGateway(
        adapter,
        approval_broker=broker,
        managed_policy=managed,
        event_bus=event_bus,
    )
    act = actor or Actor(kind="mcp", id="mcp:test_client")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=act, event_bus=event_bus)
    mode_manager = WorkflowModeManager(initial_mode=mode, managed_policy=managed)

    return AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=act,
    )


def _parse_tool_result(call_result: Any) -> Any:
    """Extract returned python value from MCP call_tool result."""
    if hasattr(call_result, "content") and call_result.content:
        first = call_result.content[0]
        if hasattr(first, "text"):
            try:
                return json.loads(first.text)
            except json.JSONDecodeError:
                return first.text
    return call_result


def test_mcp_server_lists_all_four_tools() -> None:
    """Verify standard MCP tools are registered with schemas (Packet 11.2)."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="test_client")

        tools = await server.list_tools()
        tool_names = {t.name for t in tools}
        expected = {"inspect_schema", "plan_query", "explain_query", "execute_statement"}
        assert expected.issubset(tool_names), f"Missing tools: {expected - tool_names}"

    asyncio.run(_test())


def test_mcp_tool_inspect_schema_all_and_filtered() -> None:
    """Verify inspect_schema tool retrieves schema information (D-144)."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="test_client")

        # Inspect all tables
        res_all = await server.call_tool("inspect_schema", {})
        data_all = _parse_tool_result(res_all)
        table_names = [t["name"] for t in data_all["tables"]]
        assert "users" in table_names
        assert "orders" in table_names
        assert "schema_fingerprint" in data_all

        # Inspect specific table
        res_users = await server.call_tool("inspect_schema", {"table_name": "users"})
        data_users = _parse_tool_result(res_users)
        assert len(data_users["tables"]) == 1
        u = data_users["tables"][0]
        assert u["name"] == "users"
        col_names = [c["name"] for c in u["columns"]]
        assert "id" in col_names
        assert "name" in col_names
        assert "email" in col_names
        assert "id" in u["primary_keys"]

    asyncio.run(_test())


def test_mcp_tool_plan_query_deterministic() -> None:
    """Verify plan_query analyzes statements and produces structured steps without writes."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="test_client")

        res = await server.call_tool("plan_query", {"prompt": "SELECT * FROM users WHERE id = 1;"})
        plan_data = _parse_tool_result(res)

        assert "plan_id" in plan_data
        assert "schema_fingerprint" in plan_data
        assert len(plan_data["steps"]) >= 1
        step = plan_data["steps"][0]
        assert step["category"] == "read"
        assert any(t["name"] == "users" for t in step["targets"])

    asyncio.run(_test())


def test_mcp_tool_explain_query_read_only() -> None:
    """Verify explain_query returns native engine query plan and forbids EXPLAIN ANALYZE."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="test_client")

        # Allowed EXPLAIN
        res = await server.call_tool("explain_query", {"sql": "SELECT * FROM users WHERE id = 1;"})
        plan_text = _parse_tool_result(res)
        assert isinstance(plan_text, str)
        assert len(plan_text) > 0

        # Forbidden EXPLAIN ANALYZE (D-95)
        res_analyze = await server.call_tool(
            "explain_query",
            {"sql": "EXPLAIN ANALYZE SELECT * FROM users;"},
        )
        err_text = _parse_tool_result(res_analyze)
        assert "forbidden" in str(err_text).lower() or "error" in str(err_text).lower()

    asyncio.run(_test())


def test_mcp_tool_execute_statement_select() -> None:
    """Verify execute_statement executes allowed read queries with bounded rows (D-87)."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="test_client")

        res = await server.call_tool(
            "execute_statement",
            {"sql": "SELECT id, name FROM users ORDER BY id;"},
        )
        data = _parse_tool_result(res)

        assert data["status"] == "ok"
        assert data["row_count"] == 2
        assert data["truncated"] is False
        assert len(data["rows"]) == 2
        assert data["rows"][0]["name"] == "Alice"
        assert data["rows"][1]["name"] == "Bob"

    asyncio.run(_test())


def test_mcp_tool_execute_statement_result_bounds_and_truncation() -> None:
    """Verify output is capped at 50 rows and cells at 2,000 characters (D-87)."""

    async def _test() -> None:
        app_service = _create_test_app_service()
        # Insert 60 rows and one long string
        conn = app_service.gateway.adapter.raw_connection
        assert conn is not None
        for i in range(10, 75):
            conn.execute("INSERT INTO users VALUES (?, ?, ?);", (i, f"User_{i}", "x" * 2500))
        conn.commit()

        server = create_mcp_server(app_service, client_name="test_client")
        res = await server.call_tool(
            "execute_statement",
            {"sql": "SELECT id, name, email FROM users;"},
        )
        data = _parse_tool_result(res)

        assert data["status"] == "ok"
        assert data["row_count"] == 50
        assert data["total_rows"] > 50
        assert data["truncated"] is True

        # Check cell character capping
        sample_cell = data["rows"][2]["email"]
        assert len(sample_cell) <= 2001
        assert sample_cell.endswith("…")

    asyncio.run(_test())


def test_mcp_rate_limiter_throttles_exceeded_requests() -> None:
    """Verify RateLimiter blocks requests exceeding allocated limit (D-87)."""

    async def _test() -> None:
        limiter = RateLimiter(max_requests=3, window_seconds=60.0)
        app_service = _create_test_app_service()
        server = create_mcp_server(app_service, client_name="rate_client", rate_limiter=limiter)

        # 3 allowed calls
        for _ in range(3):
            res = await server.call_tool("inspect_schema", {})
            data = _parse_tool_result(res)
            assert "tables" in data

        # 4th call exceeds limit
        res_exceeded = await server.call_tool("inspect_schema", {})
        data_exceeded = _parse_tool_result(res_exceeded)
        assert data_exceeded.get("status") == "error"
        assert "rate limit exceeded" in data_exceeded.get("error", "").lower()

    asyncio.run(_test())
