"""Unit tests for MCP server headless approval policy and programmable denials
(D-117, Packet 11.3).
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
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.evaluator import PolicyRule
from unsql.policy.managed import load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _create_mcp_test_app(
    *,
    mode: str = "build",
    custom_rules: list[PolicyRule] | None = None,
    client_name: str = "agent_x",
) -> AppService:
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
    conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, balance REAL);")
    conn.execute("INSERT INTO accounts VALUES (1, 1000.0);")
    conn.commit()

    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    managed = load_managed_policy()
    bus = EventBus(redactor=Redactor())
    gateway = ExecutionGateway(
        adapter,
        approval_broker=broker,
        managed_policy=managed,
        policy_rules=custom_rules,
        event_bus=bus,
    )
    actor = Actor(kind="mcp", id=f"mcp:{client_name}")
    orchestrator = SessionOrchestrator(gateway=gateway, actor=actor, event_bus=bus)
    mode_manager = WorkflowModeManager(initial_mode=mode, managed_policy=managed)

    return AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )


def _parse(call_result: Any) -> Any:
    if hasattr(call_result, "content") and call_result.content:
        first = call_result.content[0]
        if hasattr(first, "text"):
            try:
                return json.loads(first.text)
            except json.JSONDecodeError:
                return first.text
    return call_result


def test_mcp_blocks_create_trigger_d117() -> None:
    """Verify CREATE TRIGGER is denied for MCP actor per D-117 even in build mode."""

    async def _test() -> None:
        app = _create_mcp_test_app(mode="build")
        server = create_mcp_server(app, client_name="agent_x")

        sql = (
            "CREATE TRIGGER audit_trig AFTER UPDATE ON accounts BEGIN "
            "INSERT INTO accounts VALUES (99, 0); END;"
        )
        res = await server.call_tool("execute_statement", {"sql": sql})
        data = _parse(res)

        assert data["status"] == "denied"
        assert data["winning_rule_id"] == "hard_invariant.mcp_programmable_denied"
        assert "programmable" in data["reason"].lower()

    asyncio.run(_test())


def test_mcp_blocks_call_procedure_d117() -> None:
    """Verify CALL is denied for MCP actor per D-117."""

    async def _test() -> None:
        app = _create_mcp_test_app(mode="build")
        server = create_mcp_server(app, client_name="agent_x")

        res = await server.call_tool("execute_statement", {"sql": "CALL rebalance_accounts();"})
        data = _parse(res)

        assert data["status"] == "denied"
        assert data["winning_rule_id"] == "hard_invariant.mcp_programmable_denied"

    asyncio.run(_test())


def test_mcp_blocks_privileged_operations_d117() -> None:
    """Verify GRANT/REVOKE privileged statements are denied for MCP actor per D-117."""

    async def _test() -> None:
        app = _create_mcp_test_app(mode="build")
        server = create_mcp_server(app, client_name="agent_x")

        res = await server.call_tool(
            "execute_statement",
            {"sql": "GRANT ALL ON accounts TO public;"},
        )
        data = _parse(res)

        assert data["status"] == "denied"
        assert "privileged" in (data["winning_rule_id"] or "").lower() or data["status"] == "denied"

    asyncio.run(_test())


def test_mcp_custom_rule_cannot_override_mcp_hard_invariants() -> None:
    """Verify Level 1 hard invariant takes precedence over custom permissive rules (D-81)."""

    async def _test() -> None:
        permissive_rule = PolicyRule(
            id="custom.allow_everything",
            effect="allow",
            reason="Allow all statements for testing",
            level=7,
        )
        app = _create_mcp_test_app(mode="build", custom_rules=[permissive_rule])
        server = create_mcp_server(app, client_name="agent_x")

        res = await server.call_tool("execute_statement", {"sql": "CALL some_proc();"})
        data = _parse(res)

        assert data["status"] == "denied"
        assert data["winning_rule_id"] == "hard_invariant.mcp_programmable_denied"

    asyncio.run(_test())


def test_mcp_headless_approval_denies_destructive_drop_table() -> None:
    """Verify DROP TABLE fails closed when no interactive human operator is present (D-144)."""

    async def _test() -> None:
        # In plan mode or ask-on-mutation, DROP TABLE requires approval
        app = _create_mcp_test_app(mode="plan")
        server = create_mcp_server(app, client_name="agent_x")

        res = await server.call_tool("execute_statement", {"sql": "DROP TABLE accounts;"})
        data = _parse(res)

        assert data["status"] == "denied"
        assert data["winning_rule_id"] is not None
        assert "approval" in data["reason"].lower() or "denied" in data["reason"].lower()

    asyncio.run(_test())
