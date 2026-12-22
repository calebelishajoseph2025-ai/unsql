"""Unit tests for MCP server actor-aware audit logging (D-62, D-144, Packet 11.4)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.ids import SessionID
from unsql.domain.redaction import Redactor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditReader, AuditVerificationStatus, AuditWriter
from unsql.events.bus import EventBus
from unsql.mcp.server import create_mcp_server
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _create_audited_mcp_app(
    tmp_path: Path,
    *,
    client_name: str = "claude_desktop",
    session_id: str | None = None,
) -> tuple[AppService, AuditWriter]:
    sid = session_id or str(SessionID.generate())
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
    conn.execute("CREATE TABLE inventory (sku TEXT PRIMARY KEY, qty INTEGER);")
    conn.execute("INSERT INTO inventory VALUES ('ITEM_001', 50);")
    conn.commit()

    redactor = Redactor()
    bus = EventBus(redactor=redactor)
    writer = AuditWriter(session_id=sid, base_dir=tmp_path, redactor=redactor)
    bus.subscribe(writer.as_subscriber())

    broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
    managed = load_managed_policy()
    gateway = ExecutionGateway(
        adapter,
        approval_broker=broker,
        managed_policy=managed,
        audit_writer=writer,
        event_bus=bus,
        session_id=sid,
    )
    actor = Actor(kind="mcp", id=f"mcp:{client_name}")
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        actor=actor,
        event_bus=bus,
        session_id=sid,
    )
    mode_manager = WorkflowModeManager(initial_mode="plan", managed_policy=managed)

    app = AppService(
        gateway=gateway,
        orchestrator=orchestrator,
        mode_manager=mode_manager,
        actor=actor,
    )
    return app, writer


def test_mcp_all_tool_calls_emit_actor_attributed_audit_events(tmp_path: Path) -> None:
    """Verify inspect_schema, plan_query, explain_query, and execute_statement
    record actor metadata.
    """

    async def _test() -> None:
        client = "cursor_agent"
        session_id = str(SessionID.generate())
        app, writer = _create_audited_mcp_app(tmp_path, client_name=client, session_id=session_id)
        server = create_mcp_server(app, client_name=client)

        # 1. Call inspect_schema
        await server.call_tool("inspect_schema", {})

        # 2. Call plan_query
        await server.call_tool("plan_query", {"prompt": "SELECT * FROM inventory;"})

        # 3. Call explain_query
        await server.call_tool("explain_query", {"sql": "SELECT * FROM inventory;"})

        # 4. Call execute_statement (allowed SELECT)
        await server.call_tool("execute_statement", {"sql": "SELECT * FROM inventory;"})

        # 5. Call execute_statement (denied mutation)
        await server.call_tool("execute_statement", {"sql": "DROP TABLE inventory;"})

        writer.close()

        # Read audit log and verify actor attribution
        reader = AuditReader(session_id=session_id, base_dir=tmp_path)
        events = reader.read_all()
        assert len(events) >= 5

        for evt in events:
            assert evt.actor.kind == "mcp"
            assert evt.actor.id == f"mcp:{client}"
            assert evt.session_id == session_id

        # Verify tool-called event payloads
        mcp_tool_events = [e for e in events if e.event_type == "mcp.tool_called"]
        tools_called = [e.payload.get("tool") for e in mcp_tool_events]
        assert "inspect_schema" in tools_called
        assert "plan_query" in tools_called
        assert "explain_query" in tools_called
        assert "execute_statement" in tools_called

        # Verify cryptographic chain integrity
        v_res = reader.verify()
        assert v_res.status == AuditVerificationStatus.OK

    asyncio.run(_test())
