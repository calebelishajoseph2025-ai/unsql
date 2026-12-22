"""Unit tests for Oracle capability truth (Packet 18.6, D-132, INV-08, INV-09).

Proves that:
1. ddl_rollback (ddl_transactions) and preview_rollback_safe are False.
2. PreviewRunner skips execution safely without speculative rollback.
3. Multi-step plans with DDL force per_step atomicity and reject all_or_nothing.
4. Oracle mutations are honestly labelled unobserved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from unittest.mock import MagicMock

import pytest

from tests.unit.test_oracle_connection import make_oracle_context
from unsql.domain.contracts import (
    Plan,
    PlanStep,
    PlanTarget,
    SchemaSnapshot,
)
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import PlanID
from unsql.engines.capabilities import ORACLE_CAPABILITIES
from unsql.engines.oracle import OracleEngineAdapter
from unsql.runtime.dag import PlanValidationError
from unsql.runtime.grounding import GroundingSnapshot
from unsql.runtime.plan_validator import PlanValidator
from unsql.runtime.preview import PreviewRunner
from unsql.runtime.transactions import TransactionCoordinator
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def _make_dummy_schema() -> SchemaSnapshot:
    return SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-08T12:00:00Z",
        schema_fingerprint="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        tables=[],
        views=[],
        triggers=[],
        routines=[],
    )


def _make_dummy_grounding(connection_id: str) -> GroundingSnapshot:
    dummy_schema = _make_dummy_schema()
    return GroundingSnapshot(
        connection_id=connection_id,
        schema_snapshot=dummy_schema,
        raw_schema=dummy_schema,
        capabilities=ORACLE_CAPABILITIES,
        schema_fingerprint="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        captured_at=datetime.now(UTC),
        context_text="",
    )


def _make_plan(steps: list[PlanStep], atomicity: Literal["all_or_nothing", "per_step"]) -> Plan:
    return Plan(
        plan_id=str(PlanID.generate()),
        schema_fingerprint="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        assumptions=["Oracle plan"],
        atomicity=atomicity,
        failure_policy="stop_on_first_error",
        steps=steps,
    )


def test_oracle_engine_capabilities_truth() -> None:
    """Oracle capabilities honestly report limitations (INV-08, INV-09, D-132)."""
    assert ORACLE_CAPABILITIES.engine_type == "oracle"
    assert ORACLE_CAPABILITIES.ddl_transactions is False  # DDL commits implicitly
    assert ORACLE_CAPABILITIES.preview_rollback_safe is False  # Never preview DDL on Oracle
    assert ORACLE_CAPABILITIES.write_observation is False  # Executions labelled unobserved
    assert ORACLE_CAPABILITIES.transactions is True
    assert ORACLE_CAPABILITIES.savepoints is True
    assert ORACLE_CAPABILITIES.read_only_transactions is True


def test_oracle_preview_runner_skips_when_unsafe() -> None:
    """PreviewRunner skips speculative execution on Oracle fail-closed (D-122, D-132)."""
    ctx = make_oracle_context()
    adapter = OracleEngineAdapter(ctx)
    runner = PreviewRunner(adapter=adapter)

    res = runner.execute_preview(
        "UPDATE employees SET salary = salary * 1.1 WHERE dept_id = 10",
        schema_snapshot=_make_dummy_schema(),
    )
    assert res.status == "skipped"
    assert res.is_observed is False
    assert res.rolled_back is False
    assert "does not support safe preview rollback" in (res.failure_reason or "")


def test_oracle_plan_validator_rejects_all_or_nothing_ddl() -> None:
    """PlanValidator rejects all_or_nothing atomicity for DDL plans on Oracle (D-91, D-132)."""
    ctx = make_oracle_context()
    grounding = _make_dummy_grounding(ctx.connection_id)

    step = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        category="structural",
        purpose="Create audit table",
        targets=[PlanTarget(name="audit_log", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = _make_plan([step], atomicity="all_or_nothing")

    validator = PlanValidator()
    with pytest.raises(PlanValidationError) as exc_info:
        validator.validate(plan, grounding)
    assert "lacks transactional DDL capability" in str(exc_info.value)
    assert "Use 'per_step'" in str(exc_info.value)


def test_oracle_plan_validator_accepts_per_step_ddl() -> None:
    """PlanValidator accepts per_step atomicity for DDL plans on Oracle (D-91, D-132)."""
    ctx = make_oracle_context()
    grounding = _make_dummy_grounding(ctx.connection_id)

    step = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        category="structural",
        purpose="Create audit table",
        targets=[PlanTarget(name="audit_log", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = _make_plan([step], atomicity="per_step")

    validator = PlanValidator()
    # Validation passes without error
    validator.validate(plan, grounding)


def test_oracle_transaction_coordinator_rejects_all_or_nothing_ddl() -> None:
    """TransactionCoordinator enforces per_step for DDL on Oracle (D-91, D-132)."""
    mock_gateway = MagicMock()
    mock_gateway.adapter.capabilities = ORACLE_CAPABILITIES
    coordinator = TransactionCoordinator(gateway=mock_gateway)

    step = PlanStep(
        step_id="stp_01ARZ3NDEKTSV4RRFFQ69G5FA1",
        category="structural",
        purpose="Create table",
        targets=[PlanTarget(name="test_tab", kind="table")],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    plan = _make_plan([step], atomicity="all_or_nothing")

    with pytest.raises(PolicyError) as exc_info:
        coordinator.check_atomic_eligibility(plan)
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "does not support transactional DDL" in exc_info.value.message


def test_oracle_analyzer_classifies_statements_honestly() -> None:
    """Statements analyzed for Oracle inherit appropriate effect observability."""
    # Read query
    p_sel = parse_statement("SELECT * FROM employees", dialect="oracle")
    a_sel = analyze_statement(p_sel, dialect="oracle")
    assert a_sel.risk_class == "read"

    # DDL
    p_ddl = parse_statement("DROP TABLE old_records", dialect="oracle")
    a_ddl = analyze_statement(p_ddl, dialect="oracle")
    assert a_ddl.risk_class == "destructive_structural"
    assert a_ddl.parsed_kind == "ddl"
