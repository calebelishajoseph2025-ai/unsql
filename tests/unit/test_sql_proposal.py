"""Unit tests for Phase 5 Packet 5.4: SQL Proposal & Static Analysis (INV-04, D-20, D-80).

Tests:
- Model prompt generation and structured extraction of StatementProposal matching PlanStep.
- Separation of SQL query and named parameters (D-78).
- Deterministic static analysis producing AnalyzedStatement with risk classification (D-80).
- Immediate blocking of hallucinated tables and columns before execution (Exit Criterion 4).
- Rejection of multiquery SQL proposals (INV-04).
- Syntax validation and bounded format repair (D-40, D-90).
"""

from __future__ import annotations

import json
from collections.abc import Generator

import pytest

from unsql.domain.contracts import (
    AnalyzedStatement,
    ConnectionCapabilities,
    ConnectionContext,
    PlanStep,
    PlanTarget,
    Postcondition,
    StatementProposal,
)
from unsql.domain.errors import AnalysisError, ValidationError
from unsql.domain.ids import StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.providers.testing import ScriptedProvider
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.planner import SingleStepPlanner


def make_context(
    db_path: str = ":memory:",
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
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
        secret_references={},
    )


@pytest.fixture
def sqlite_grounding() -> Generator[GroundingSnapshot, None, None]:
    ctx = make_context()
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    raw.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL, email TEXT);")
    raw.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, "
        "FOREIGN KEY(user_id) REFERENCES users(id));"
    )
    manager = GroundingManager()
    snapshot = manager.capture(adapter)
    try:
        yield snapshot
    finally:
        adapter.disconnect()


@pytest.fixture
def sample_plan_step() -> PlanStep:
    return PlanStep(
        step_id=StepID.generate().value,
        category="read",
        purpose="Query user by id",
        targets=[PlanTarget(name="users", kind="table")],
        preconditions=["Table users exists"],
        postconditions=[Postcondition(type="result_shape", parameters={})],
        dependencies=[],
        consumes_prior_results=False,
        declared_write_set=None,
        language=None,
    )


def test_propose_statement_from_model(
    sqlite_grounding: GroundingSnapshot, sample_plan_step: PlanStep
) -> None:
    """Model generates valid parameterized SQL proposal analyzed into AnalyzedStatement."""
    provider = ScriptedProvider()
    valid_payload = {
        "sql": "SELECT id, username, email FROM users WHERE id = :user_id;",
        "parameters": {"user_id": 42},
        "expected_kind": "select",
        "intended_resources": [{"name": "users", "kind": "table"}],
        "explanation": "Query user record by primary key",
        "expected_result_shape": {"columns": ["id", "username", "email"]},
    }
    provider.queue_response(json.dumps(valid_payload))

    planner = SingleStepPlanner()
    proposal, analyzed = planner.propose_statement(
        step=sample_plan_step,
        grounding=sqlite_grounding,
        provider=provider,
        dialect="sqlite",
    )

    assert isinstance(proposal, StatementProposal)
    assert proposal.step_id == sample_plan_step.step_id
    assert proposal.parameters == {"user_id": 42}

    assert isinstance(analyzed, AnalyzedStatement)
    assert analyzed.step_id == sample_plan_step.step_id
    assert analyzed.parsed_kind == "select"
    assert analyzed.risk_class == "read"
    assert analyzed.read_resources == ["users"]
    assert analyzed.write_resources == []
    assert len(analyzed.statement_fingerprint) == 64


def test_propose_statement_rejects_hallucinated_table(
    sqlite_grounding: GroundingSnapshot, sample_plan_step: PlanStep
) -> None:
    """Proposal referencing non-existent table is blocked before execution (Exit Criterion 4)."""
    provider = ScriptedProvider()
    hallucinated_payload = {
        "sql": "SELECT * FROM secret_invoices;",
        "parameters": {},
        "expected_kind": "select",
        "intended_resources": [{"name": "secret_invoices", "kind": "table"}],
        "explanation": "Query non-existent invoices",
    }
    provider.queue_response(json.dumps(hallucinated_payload))

    planner = SingleStepPlanner()
    with pytest.raises(AnalysisError, match="secret_invoices"):
        planner.propose_statement(
            step=sample_plan_step,
            grounding=sqlite_grounding,
            provider=provider,
            dialect="sqlite",
        )


def test_propose_statement_rejects_hallucinated_column(
    sqlite_grounding: GroundingSnapshot, sample_plan_step: PlanStep
) -> None:
    """Proposal referencing non-existent column is blocked before execution (Exit Criterion 4)."""
    provider = ScriptedProvider()
    hallucinated_payload = {
        "sql": "SELECT fake_column FROM users;",
        "parameters": {},
        "expected_kind": "select",
        "intended_resources": [{"name": "users", "kind": "table"}],
        "explanation": "Query non-existent column",
    }
    provider.queue_response(json.dumps(hallucinated_payload))

    planner = SingleStepPlanner()
    with pytest.raises(AnalysisError, match="fake_column"):
        planner.propose_statement(
            step=sample_plan_step,
            grounding=sqlite_grounding,
            provider=provider,
            dialect="sqlite",
        )


def test_propose_statement_rejects_multi_statement(
    sqlite_grounding: GroundingSnapshot, sample_plan_step: PlanStep
) -> None:
    """Multiple statements in a single proposal are rejected (INV-04)."""
    provider = ScriptedProvider()
    multiquery_payload = {
        "sql": "SELECT 1; DROP TABLE users;",
        "parameters": {},
        "expected_kind": "select",
        "intended_resources": [{"name": "users", "kind": "table"}],
        "explanation": "Adversarial multiquery",
    }
    provider.queue_response(json.dumps(multiquery_payload))

    planner = SingleStepPlanner()
    with pytest.raises(ValidationError, match="Expected single statement"):
        planner.propose_statement(
            step=sample_plan_step,
            grounding=sqlite_grounding,
            provider=provider,
            dialect="sqlite",
        )


def test_propose_statement_deterministic_from_sql(
    sqlite_grounding: GroundingSnapshot, sample_plan_step: PlanStep
) -> None:
    """Direct SQL input generates StatementProposal and AnalyzedStatement without LLM."""
    planner = SingleStepPlanner()
    proposal, analyzed = planner.propose_statement_from_sql(
        sql="SELECT username, email FROM users WHERE id = :id;",
        parameters={"id": 10},
        step=sample_plan_step,
        grounding=sqlite_grounding,
        dialect="sqlite",
    )

    assert isinstance(proposal, StatementProposal)
    assert proposal.step_id == sample_plan_step.step_id
    assert proposal.parameters == {"id": 10}
    assert analyzed.risk_class == "read"
    assert analyzed.read_resources == ["users"]
