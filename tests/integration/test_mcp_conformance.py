"""Integration tests proving semantic parity between MCP tools and AppService
(D-144, Packet 11.5).
"""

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
from unsql.mcp.server import create_mcp_server
from unsql.mcp.tools import format_execution_result
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _setup_conformance_fixture(
    *,
    client_name: str = "claude_agent",
    mode: str = "plan",
) -> tuple[AppService, Any]:
    ctx = ConnectionContext(
        connection_id="con_01HZX000000000000000000001",
        engine="sqlite",
        server_version="3.45.0",
        database_name=":memory:",
        schema_name="main",
        role_name="default",
        read_only=False,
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

    conn = adapter.raw_connection
    assert conn is not None
    conn.execute("CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT, price REAL);")
    conn.execute("INSERT INTO products VALUES ('SKU_A', 'Widget A', 19.99);")
    conn.execute("INSERT INTO products VALUES ('SKU_B', 'Gadget B', 49.50);")
    conn.commit()

    bus = EventBus(redactor=Redactor())
    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    managed = load_managed_policy()
    gateway = ExecutionGateway(
        adapter,
        approval_broker=broker,
        managed_policy=managed,
        event_bus=bus,
    )
    actor = Actor(kind="mcp", id=f"mcp:{client_name}")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor, event_bus=bus)
    mode_manager = WorkflowModeManager(initial_mode=mode, managed_policy=managed)

    app = AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )
    server = create_mcp_server(app, client_name=client_name)
    return app, server


def _extract_data(call_result: Any) -> Any:
    if hasattr(call_result, "content") and call_result.content:
        first = call_result.content[0]
        if hasattr(first, "text"):
            try:
                return json.loads(first.text)
            except json.JSONDecodeError:
                return first.text
    return call_result


def test_schema_introspection_semantic_parity() -> None:
    """Prove MCP inspect_schema returns identical table structures to app_service.inspect_schema."""

    async def _test() -> None:
        app, server = _setup_conformance_fixture()

        direct_data = app.inspect_schema()
        mcp_res = await server.call_tool("inspect_schema", {})
        mcp_data = _extract_data(mcp_res)

        assert direct_data["schema_fingerprint"] == mcp_data["schema_fingerprint"]
        assert len(direct_data["tables"]) == len(mcp_data["tables"])
        assert direct_data["tables"][0]["name"] == mcp_data["tables"][0]["name"]
        assert direct_data["tables"][0]["columns"] == mcp_data["tables"][0]["columns"]

    asyncio.run(_test())


def test_explain_query_semantic_parity() -> None:
    """Prove MCP explain_query returns identical output to app_service.explain_query."""

    async def _test() -> None:
        app, server = _setup_conformance_fixture()
        sql = "SELECT * FROM products WHERE price > 20;"

        direct_explain = app.explain_query(sql)
        mcp_res = await server.call_tool("explain_query", {"sql": sql})
        mcp_explain = _extract_data(mcp_res)

        assert direct_explain.strip() == mcp_explain.strip()

    asyncio.run(_test())


def test_query_execution_semantic_parity() -> None:
    """Prove MCP execute_statement returns identical rows to app_service.run_statement."""

    async def _test() -> None:
        app, server = _setup_conformance_fixture()
        sql = "SELECT sku, name, price FROM products ORDER BY price ASC;"

        direct_resp = app.run_statement(sql)
        direct_formatted = format_execution_result(direct_resp)

        mcp_res = await server.call_tool("execute_statement", {"sql": sql})
        mcp_data = _extract_data(mcp_res)

        assert direct_formatted["status"] == mcp_data["status"]
        assert direct_formatted["columns"] == mcp_data["columns"]
        assert direct_formatted["rows"] == mcp_data["rows"]
        assert direct_formatted["row_count"] == mcp_data["row_count"]
        assert direct_formatted["truncated"] == mcp_data["truncated"]

    asyncio.run(_test())


def test_distinct_mcp_client_actors_distinguished() -> None:
    """Prove different external client names produce distinct actor IDs (D-62)."""

    async def _test() -> None:
        app1, s1 = _setup_conformance_fixture(client_name="cursor_ide")
        app2, s2 = _setup_conformance_fixture(client_name="claude_desktop")

        assert app1.actor.id == "mcp:cursor_ide"
        assert app2.actor.id == "mcp:claude_desktop"

        res1 = await s1.call_tool("execute_statement", {"sql": "SELECT 1 as val;"})
        res2 = await s2.call_tool("execute_statement", {"sql": "SELECT 2 as val;"})

        data1 = _extract_data(res1)
        data2 = _extract_data(res2)
        assert data1["rows"][0]["val"] == 1
        assert data2["rows"][0]["val"] == 2

    asyncio.run(_test())
