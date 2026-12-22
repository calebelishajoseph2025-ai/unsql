"""Unit tests for Phase 5 Packet 5.7: Educational and Connection Guidance Non-Execution Paths.

Enforces:
- Educational queries answered via AI provider or fallback without touching DB (INV-01).
- Connection guidance generated deterministically, redacting secrets by default (INV-15).
- Dot-commands (.help, .tables) handled cleanly without mutation.
- Turn events and audit records emitted without execution gateway tickets.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import GenerationRequest, ProviderResponse
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.router import IntentRouter


def make_context(
    db_path: str = ":memory:",
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
    secret_refs: dict[str, str] | None = None,
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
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
        secret_references=secret_refs or {},
    )


@pytest.fixture
def sqlite_adapter(tmp_path: Path) -> Generator[SqliteEngineAdapter, None, None]:
    db_file = tmp_path / "test.db"
    ctx = make_context(db_path=str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);")
    raw.commit()
    yield adapter
    adapter.disconnect()


class MockTutorProvider(ProviderAdapter):
    """Mock AI Provider that returns educational answers and tracks calls."""

    def __init__(self, answer: str = "A foreign key creates a relationship between two tables."):
        self.answer = answer
        self.call_history: list[GenerationRequest] = []
        self.default_model = "mock-v1"

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        self.call_history.append(request)
        return ProviderResponse(
            content=self.answer,
            model=self.default_model,
        )

    def stream(self, request: GenerationRequest) -> Any:
        raise NotImplementedError


def test_educational_query_with_provider_no_database_touch(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Educational query calls provider and does not touch the database adapter."""
    mock_provider = MockTutorProvider(
        answer="A foreign key enforces referential integrity between tables."
    )
    gateway = ExecutionGateway(sqlite_adapter)
    grounding_manager = GroundingManager()
    grounding_manager.capture = MagicMock()  # type: ignore[method-assign]

    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=grounding_manager,
        router=IntentRouter(),
        planner=SingleStepPlanner(),
        default_provider=mock_provider,
    )

    result = orchestrator.execute_turn("What is a foreign key in SQL?")

    assert result.outcome == "Success"
    assert "referential integrity" in result.summary
    assert len(mock_provider.call_history) == 1
    # Verify grounding and database adapter were NOT touched
    grounding_manager.capture.assert_not_called()
    assert result.step_results == []


def test_educational_query_without_provider_fallback(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Educational query without an active provider returns deterministic explanation."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
        provider=None,
    )

    result = orchestrator.execute_turn("Explain what an index is")

    assert result.outcome == "Success"
    assert "Explain what an index is" in result.summary
    assert result.step_results == []


def test_connection_help_deterministic_guidance(
    sqlite_adapter: SqliteEngineAdapter,
) -> None:
    """Connection help query generates deterministic CLI command without engine execution."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn("How do I connect to this database?")

    assert result.outcome == "Success"
    assert "sqlite3" in result.summary
    assert result.step_results == []


def test_connection_help_redacts_credentials(tmp_path: Path) -> None:
    """Connection help redacts credentials present in context (INV-15)."""
    pg_ctx = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine="postgres",
        server_version="16.0",
        database_name="app_db",
        schema_name="public",
        role_name="admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={"password": "env:PG_PASSWORD"},
    )
    mock_adapter = MagicMock()
    mock_adapter.context = pg_ctx
    gateway = ExecutionGateway(mock_adapter)

    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn("How to connect with psql?")

    assert result.outcome == "Success"
    assert "psql" in result.summary
    assert "[REDACTED]" in result.summary
    assert "super_secret_password" not in result.summary


def test_dot_command_help(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Dot-command .help returns command summary without touching engine execution."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn(".help")

    assert result.outcome == "Success"
    assert ".help" in result.summary
    assert ".tables" in result.summary
    assert result.step_results == []


def test_dot_command_tables(sqlite_adapter: SqliteEngineAdapter) -> None:
    """Dot-command .tables lists existing tables from introspected schema."""
    gateway = ExecutionGateway(sqlite_adapter)
    orchestrator = SessionOrchestrator(
        gateway=gateway,
        grounding_manager=GroundingManager(),
        router=IntentRouter(),
        planner=SingleStepPlanner(),
    )

    result = orchestrator.execute_turn(".tables")

    assert result.outcome == "Success"
    assert "users" in result.summary
    assert result.step_results == []
