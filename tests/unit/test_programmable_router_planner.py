"""Unit tests for Phase 17 Packet 17.10: Router and Planner (D-129).

Verifies:
1. IntentRouter routes slash commands and dot commands to COMMAND.
2. IntentRouter routes direct procedural SQL (CALL, DO, etc.) to PROGRAMMABLE.
3. IntentRouter routes natural language procedural requests to PROGRAMMABLE.
4. Set-based queries are strictly NOT routed to PROGRAMMABLE.
5. SingleStepPlanner enforces set-based preference: rejects programmable proposal if not on route.
6. SingleStepPlanner accepts programmable proposal when route is PROGRAMMABLE.
7. PlanStep requires 'language' when category is programmable.
8. Grounding prompt includes engine dialect for version-aware generation.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    EngineType,
    PlanStep,
    PlanTarget,
    Postcondition,
    PreviewResult,
    TableDelta,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.providers.testing import ScriptedProvider
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.router import IntentRouter, RequestKind

_VALID_CONN_ID = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV"
_VALID_STEP_ID = "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"


@pytest.fixture
def router() -> IntentRouter:
    return IntentRouter()


def make_context(
    db_path: str = ":memory:",
    connection_id: str = _VALID_CONN_ID,
    engine: EngineType = "postgres",
    version: str = "16.1",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
        engine=engine,
        server_version=version,
        database_name=db_path,
        schema_name="public",
        role_name="postgres",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=True,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


@pytest.fixture
def sqlite_grounding() -> Generator[GroundingSnapshot, None, None]:
    ctx = make_context(engine="sqlite", version="3.45.0")
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    raw = adapter.raw_connection
    assert raw is not None
    with raw:
        raw.execute("CREATE TABLE IF NOT EXISTS accounts (id INTEGER PRIMARY KEY, balance REAL);")
        raw.execute("CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY, note TEXT);")

    gm = GroundingManager()
    yield gm.capture(adapter)
    adapter.disconnect()


# --- 1. Router Tests ---


def test_router_slash_and_dot_commands(router: IntentRouter) -> None:
    """Test 1: IntentRouter routes slash commands and dot commands to COMMAND."""
    slash_cmds = ["/help", "/tables", "/describe accounts", "/trust-function public.my_fn", "/more"]
    for cmd in slash_cmds:
        res = router.route(cmd)
        assert res.kind == RequestKind.COMMAND
        assert res.command_name == cmd.split()[0]

    dot_cmds = [".help", ".tables", ".schema"]
    for cmd in dot_cmds:
        res = router.route(cmd)
        assert res.kind == RequestKind.COMMAND


def test_router_direct_procedural_sql(router: IntentRouter) -> None:
    """Test 2: IntentRouter routes direct procedural SQL to PROGRAMMABLE."""
    procedural_sqls = [
        "CALL process_orders()",
        "DO $$ BEGIN NULL; END; $$;",
        "CREATE TRIGGER tr_audit AFTER INSERT ON accounts BEGIN SELECT 1; END;",
        (
            "CREATE OR REPLACE FUNCTION calc_tax(x int) RETURNS int AS $$ "
            "BEGIN RETURN x; END; $$ LANGUAGE plpgsql;"
        ),
        "CREATE PROCEDURE sync_inventory() LANGUAGE SQL AS $$ UPDATE accounts SET balance = 0; $$;",
        "DROP TRIGGER tr_audit ON accounts;",
        "DROP FUNCTION calc_tax(int);",
        "DROP PROCEDURE sync_inventory();",
    ]
    for sql in procedural_sqls:
        res = router.route(sql)
        assert res.kind == RequestKind.PROGRAMMABLE, f"Expected PROGRAMMABLE for: {sql}"
        assert res.is_sql is True


def test_router_natural_language_programmable(router: IntentRouter) -> None:
    """Test 3: IntentRouter routes natural language programmable requests to PROGRAMMABLE."""
    queries = [
        "create an audit trigger on accounts",
        "write a stored procedure to recalculate balances",
        "define a function to calculate sales tax",
        "use a cursor loop to update each account",
        "run an anonymous block to test plpgsql execution",
        "call procedure archive_old_records()",
    ]
    for q in queries:
        res = router.route(q)
        assert res.kind == RequestKind.PROGRAMMABLE, f"Expected PROGRAMMABLE for: {q}"


def test_router_set_based_sql_not_programmable(router: IntentRouter) -> None:
    """Test 4: Set-based SQL queries and prompts are strictly NOT routed to PROGRAMMABLE."""
    read_queries = [
        "SELECT id, balance FROM accounts WHERE balance > 100",
        "how many accounts have balance above 1000",
        "show me the top 10 accounts",
    ]
    for q in read_queries:
        res = router.route(q)
        assert res.kind == RequestKind.READ

    mutation_queries = [
        "UPDATE accounts SET balance = balance + 10 WHERE id = 1",
        "INSERT INTO accounts (id, balance) VALUES (5, 200.0)",
        "update the status of account 5 to active",
    ]
    for q in mutation_queries:
        res = router.route(q)
        assert res.kind == RequestKind.MUTATION


# --- 2. Planner Tests ---


def test_planner_enforces_set_based_preference_rejection(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """Test 5: SingleStepPlanner rejects programmable proposal on non-programmable route (D-129)."""
    # Fake model improperly proposing a programmable procedure on a READ route
    improper_proposal = {
        "purpose": "Use a procedure to loop through accounts",
        "category": "programmable_execution",
        "targets": [{"name": "accounts", "kind": "table"}],
        "preconditions": [],
        "postconditions": [{"type": "result_shape", "parameters": {}}],
        "assumptions": [],
        "declared_write_set": ["accounts"],
        "language": "plpgsql",
        "security_attribute": "invoker",
    }
    provider = ScriptedProvider()
    provider.queue_response(json.dumps(improper_proposal))
    planner = SingleStepPlanner()

    with pytest.raises(ValidationError) as exc_info:
        planner.propose_plan(
            user_prompt="calculate sum of accounts",
            grounding=sqlite_grounding,
            provider=provider,
            route=RequestKind.READ,  # Set-based route!
        )
    assert "only permitted on the 'programmable' route" in str(exc_info.value)


def test_planner_accepts_programmable_proposal_on_programmable_route(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """Test 6: SingleStepPlanner accepts programmable proposal when route is PROGRAMMABLE."""
    valid_prog_proposal = {
        "purpose": "Create audit trigger logging balance updates",
        "category": "programmable_definition",
        "targets": [{"name": "audit_log", "kind": "table"}],
        "preconditions": ["Table audit_log exists"],
        "postconditions": [{"type": "row_exists", "parameters": {"target": "audit_log"}}],
        "assumptions": ["SQLite syntax"],
        "declared_write_set": ["audit_log"],
        "language": "sql",
        "security_attribute": None,
    }
    provider = ScriptedProvider()
    provider.queue_response(json.dumps(valid_prog_proposal))
    planner = SingleStepPlanner()

    plan = planner.propose_plan(
        user_prompt="create an audit trigger on accounts",
        grounding=sqlite_grounding,
        provider=provider,
        route=RequestKind.PROGRAMMABLE,
    )

    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.category == "programmable_definition"
    assert step.language == "sql"
    assert step.declared_write_set == ["audit_log"]
    assert step.security_attribute == "invoker"
    assert step.postconditions[0].type == "row_exists"


def test_planner_version_awareness_in_prompt(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """Test 7: Propose plan prompt includes engine dialect and server version (D-129)."""
    valid_proposal = {
        "purpose": "Select all accounts",
        "category": "read",
        "targets": [{"name": "accounts", "kind": "table"}],
        "preconditions": [],
        "postconditions": [{"type": "result_shape", "parameters": {}}],
        "assumptions": [],
    }
    provider = ScriptedProvider()
    provider.queue_response(json.dumps(valid_proposal))
    planner = SingleStepPlanner()

    planner.propose_plan(
        user_prompt="show accounts",
        grounding=sqlite_grounding,
        provider=provider,
        route=RequestKind.READ,
    )

    assert len(provider.requests) == 1
    req = provider.requests[0]
    user_msg = next(m.content for m in req.messages if m.role.value == "user")
    assert "engine: sqlite" in user_msg
    assert "ACTIVE ROUTE: read" in user_msg


def test_plan_step_contract_validation() -> None:
    """Test 8: PlanStep enforces language requirement on programmable categories."""
    # Fails without language
    with pytest.raises(ValueError, match="requires 'language' to be declared"):
        PlanStep(
            step_id=_VALID_STEP_ID,
            category="programmable_definition",
            purpose="Define proc",
            targets=[PlanTarget(name="accounts", kind="table")],
            preconditions=[],
            postconditions=[Postcondition(type="result_shape", parameters={})],
            dependencies=[],
            consumes_prior_results=False,
            language=None,
        )

    # Succeeds with language, security_attribute, declared_write_set, and preview
    step = PlanStep(
        step_id=_VALID_STEP_ID,
        category="programmable_definition",
        purpose="Define proc",
        targets=[PlanTarget(name="accounts", kind="table")],
        preconditions=[],
        postconditions=[Postcondition(type="result_shape", parameters={})],
        dependencies=[],
        consumes_prior_results=False,
        language="plpgsql",
        security_attribute="definer",
        declared_write_set=["accounts"],
        preview=PreviewResult(
            status="observed",
            is_observed=True,
            table_deltas=[TableDelta(table_name="accounts", inserted=1)],
        ),
    )
    assert step.language == "plpgsql"
    assert step.security_attribute == "definer"
    assert step.declared_write_set == ["accounts"]
    assert step.preview is not None
    assert step.preview.is_observed is True


def test_propose_statement_wraps_existing_source_as_untrusted(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """Test 9: propose_statement wraps existing source definition with untrusted_data (D-87)."""
    planner = SingleStepPlanner()
    provider = ScriptedProvider()
    resp_payload: dict[str, Any] = {
        "sql": (
            "CREATE OR REPLACE FUNCTION audit_fn() RETURNS void AS $$ "
            "BEGIN NULL; END; $$ LANGUAGE plpgsql;"
        ),
        "parameters": {},
        "expected_kind": "create_function",
        "intended_resources": [{"name": "audit_fn", "kind": "routine"}],
        "explanation": "Update audit function",
        "expected_result_shape": None,
    }
    provider.queue_response(json.dumps(resp_payload))

    step = PlanStep(
        step_id=_VALID_STEP_ID,
        category="programmable_definition",
        purpose="Update audit function",
        targets=[PlanTarget(name="audit_fn", kind="routine")],
        preconditions=[],
        postconditions=[Postcondition(type="result_shape", parameters={})],
        dependencies=[],
        consumes_prior_results=False,
        language="plpgsql",
        security_attribute="invoker",
        declared_write_set=["accounts"],
    )

    existing_code = (
        "CREATE OR REPLACE FUNCTION audit_fn() RETURNS void AS $$ "
        "BEGIN SELECT 1; END; $$ LANGUAGE plpgsql;"
    )
    planner.propose_statement(
        step=step,
        grounding=sqlite_grounding,
        provider=provider,
        dialect="postgres",
        existing_source=existing_code,
        engine_version="16.0",
        user_request="Replace the audit function and keep the original actor in each row.",
    )

    # Verify that the generated request user message contained the wrapped untrusted data
    assert len(provider.requests) == 1
    req = provider.requests[0]
    user_msg_content = next(m.content for m in req.messages if m.role.value == "user")
    assert "<untrusted_data nonce=" in user_msg_content
    assert existing_code in user_msg_content
    assert "ENGINE VERSION: 16.0" in user_msg_content
    assert "LANGUAGE: plpgsql" in user_msg_content
    assert "SECURITY ATTRIBUTE: invoker" in user_msg_content
    assert "DECLARED WRITE SET: ['accounts']" in user_msg_content
    assert "keep the original actor in each row." in user_msg_content


def test_postgres_planner_marks_read_of_planned_routine_for_approval(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """Calling a routine created by the plan is subject to programmable policy."""
    provider = ScriptedProvider()
    provider.queue_response(
        json.dumps(
            {
                "steps": [
                    {
                        "purpose": "Define a table-valued SQL function.",
                        "category": "programmable_definition",
                        "targets": [{"name": "lookup_items", "kind": "routine"}],
                        "language": "sql",
                        "declared_write_set": [],
                    },
                    {
                        "purpose": "Show the rows returned by the function.",
                        "category": "read",
                        "targets": [{"name": "lookup_items", "kind": "routine"}],
                    },
                ]
            }
        )
    )
    grounding = sqlite_grounding.model_copy(
        update={
            "capabilities": sqlite_grounding.capabilities.model_copy(
                update={"engine_type": "postgres", "supported_languages": ["sql", "plpgsql"]}
            )
        }
    )
    plan = SingleStepPlanner().propose_plan(
        "Create a SQL function and show its returned rows.",
        grounding,
        provider,
        route=RequestKind.PROGRAMMABLE,
    )
    assert plan.steps[1].category == "programmable_execution"
    assert plan.steps[1].declared_write_set == []


def test_postgres_generated_write_must_include_planned_scope_table(
    sqlite_grounding: GroundingSnapshot,
) -> None:
    """A write proposal may not omit a table that determines its planned scope."""
    provider = ScriptedProvider()
    provider.queue_response(json.dumps({"sql": "UPDATE accounts SET balance = 5"}))
    provider.queue_response(
        json.dumps(
            {
                "sql": "UPDATE accounts SET balance = 5 WHERE EXISTS (SELECT 1 FROM eligible_accounts)"
            }
        )
    )
    step = PlanStep(
        step_id=_VALID_STEP_ID,
        category="broad_write",
        purpose="Set the balance for eligible accounts",
        targets=[
            PlanTarget(name="accounts", kind="table"),
            PlanTarget(name="eligible_accounts", kind="table"),
        ],
        preconditions=[],
        postconditions=[],
        dependencies=[],
        consumes_prior_results=False,
    )
    accounts = sqlite_grounding.raw_schema.tables[0]
    grounding = sqlite_grounding.model_copy(
        update={
            "raw_schema": sqlite_grounding.raw_schema.model_copy(
                update={
                    "tables": [accounts, accounts.model_copy(update={"name": "eligible_accounts"})]
                }
            )
        }
    )
    proposed, _ = SingleStepPlanner().propose_statement(step, grounding, provider, "postgres")
    assert len(provider.requests) == 2
    assert "eligible_accounts" in proposed.sql


# --- Hypothesis Property Tests ---


@given(
    col=st.sampled_from(["id", "name", "amount", "total"]),
    tbl=st.sampled_from(["accounts", "users", "orders", "audit_log"]),
    val=st.integers(min_value=1, max_value=1000),
)
def test_hypothesis_set_based_never_routes_to_programmable(col: str, tbl: str, val: int) -> None:
    """Property: Pure set-based SELECT and DML statements never route to PROGRAMMABLE."""
    router = IntentRouter()
    queries = [
        f"SELECT {col} FROM {tbl} WHERE {col} = {val}",  # noqa: S608
        f"INSERT INTO {tbl} ({col}) VALUES ({val})",  # noqa: S608
        f"UPDATE {tbl} SET {col} = {val}",  # noqa: S608
        f"DELETE FROM {tbl} WHERE {col} = {val}",  # noqa: S608
    ]
    for q in queries:
        decision = router.route(q)
        assert decision.kind != RequestKind.PROGRAMMABLE, (
            f"Query '{q}' unexpectedly routed to PROGRAMMABLE"
        )


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    route=st.sampled_from(
        [
            RequestKind.READ,
            RequestKind.MUTATION,
            RequestKind.SCHEMA_QUESTION,
            RequestKind.EDUCATIONAL,
            RequestKind.CONNECTION_HELP,
        ]
    ),
    category=st.sampled_from(
        [
            "programmable_definition",
            "programmable_execution",
        ]
    ),
)
def test_hypothesis_planner_rejects_programmable_on_non_programmable_routes(
    sqlite_grounding: GroundingSnapshot,
    route: RequestKind,
    category: str,
) -> None:
    """Property: Any programmable proposal on non-programmable route is rejected."""
    proposal = {
        "purpose": "Procedural action",
        "category": category,
        "targets": [{"name": "accounts", "kind": "table"}],
        "preconditions": [],
        "postconditions": [{"type": "result_shape", "parameters": {}}],
        "assumptions": [],
        "declared_write_set": ["accounts"],
        "language": "plpgsql",
        "security_attribute": "invoker",
    }
    provider = ScriptedProvider()
    provider.queue_response(json.dumps(proposal))
    planner = SingleStepPlanner()

    with pytest.raises(ValidationError) as exc_info:
        planner.propose_plan(
            user_prompt="run task",
            grounding=sqlite_grounding,
            provider=provider,
            route=route,
        )
    assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
    assert "only permitted on the 'programmable' route" in str(exc_info.value)
