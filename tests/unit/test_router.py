"""Unit tests for Phase 5 Packet 5.1: Intent Router (INV-04, D-88).

Tests:
- Deterministic dot-command routing (.help, .tables, .schema, .quit).
- Direct SQL detection (SELECT -> READ, UPDATE/DELETE/CREATE -> MUTATION).
- Natural language read vs mutation intent classification.
- Live-schema questions classification.
- Educational concept questions classification.
- Connection troubleshooting guidance routing.
- Conservative clarification behavior on ambiguous or underspecified queries.
"""

from __future__ import annotations

import pytest

from unsql.runtime.router import IntentRouter, RequestKind


@pytest.fixture
def router() -> IntentRouter:
    return IntentRouter()


def test_route_dot_commands(router: IntentRouter) -> None:
    """Dot-commands are deterministically routed to COMMAND with command name and args."""
    res1 = router.route(".help")
    assert res1.kind == RequestKind.COMMAND
    assert res1.command_name == ".help"
    assert res1.command_args == []

    res2 = router.route(".schema users")
    assert res2.kind == RequestKind.COMMAND
    assert res2.command_name == ".schema"
    assert res2.command_args == ["users"]

    res3 = router.route(".tables")
    assert res3.kind == RequestKind.COMMAND
    assert res3.command_name == ".tables"

    res4 = router.route(".quit")
    assert res4.kind == RequestKind.COMMAND
    assert res4.command_name == ".quit"


def test_route_direct_sql_queries(router: IntentRouter) -> None:
    """Direct SQL SELECT queries are routed to READ."""
    res = router.route("SELECT id, name FROM users WHERE active = 1")
    assert res.kind == RequestKind.READ


def test_route_direct_sql_mutations(router: IntentRouter) -> None:
    """Direct SQL INSERT/UPDATE/DELETE/DDL statements are routed to MUTATION."""
    assert router.route("INSERT INTO users (name) VALUES ('Alice')").kind == RequestKind.MUTATION
    assert router.route("UPDATE users SET active = 0 WHERE id = 5").kind == RequestKind.MUTATION
    assert router.route("DELETE FROM users WHERE id = 10").kind == RequestKind.MUTATION
    assert router.route("CREATE TABLE items (id INT PRIMARY KEY)").kind == RequestKind.MUTATION
    assert router.route("DROP TABLE items").kind == RequestKind.MUTATION


@pytest.mark.parametrize(
    ("query", "is_sql"),
    [
        ("delete all employees", False),
        ("delete the employees", False),
        ("DELETE /* comment */ FROM employees", True),
        ("WITH ids AS (SELECT id FROM old) DELETE FROM employees USING ids WHERE employees.id = ids.id", True),
    ],
)
def test_route_postgres_delete_syntax(router: IntentRouter, query: str, is_sql: bool) -> None:
    decision = router.route(query, dialect="postgres")
    assert decision.kind == RequestKind.MUTATION
    assert decision.is_sql == is_sql


def test_route_postgres_refuses_drop_connected_database(router: IntentRouter) -> None:
    decision = router.route("drop the database", dialect="postgres")
    assert decision.kind == RequestKind.CLARIFICATION_NEEDED
    assert decision.clarification_question == "PostgreSQL refuses to drop the database you are connected to."
    assert router.route("DROP DATABASE test_db", dialect="postgres").is_sql


def test_route_natural_language_reads(router: IntentRouter) -> None:
    """Natural language questions inquiring about data rows are routed to READ."""
    queries = [
        "How many active users are there?",
        "Show me the top 10 customers by total spend",
        "List all products priced over $50",
        "Find orders placed yesterday",
        "What is the average transaction amount?",
    ]
    for q in queries:
        assert router.route(q).kind == RequestKind.READ, f"Expected READ for query: {q}"


def test_route_natural_language_mutations(router: IntentRouter) -> None:
    """Natural language requests intending to modify data or structure are routed to MUTATION."""
    mutations = [
        "Add a new user named Bob with role admin",
        "Update the status of order 42 to shipped",
        "Remove all inactive accounts created before 2024",
        "Add an email column to the customers table",
        "Delete table test_data",
    ]
    for m in mutations:
        assert router.route(m).kind == RequestKind.MUTATION, f"Expected MUTATION for: {m}"


def test_route_schema_questions(router: IntentRouter) -> None:
    """Questions inspecting database catalog structure are routed to SCHEMA_QUESTION."""
    schema_queries = [
        "What tables exist in this database?",
        "Describe the schema for the orders table",
        "Show columns and foreign keys for users",
        "What indexes are defined on products?",
    ]
    for sq in schema_queries:
        assert router.route(sq).kind == RequestKind.SCHEMA_QUESTION, f"Expected SCHEMA for: {sq}"


def test_route_educational_inquiries(router: IntentRouter) -> None:
    """Conceptual database questions are routed to EDUCATIONAL without engine calls."""
    educational = [
        "What is a foreign key?",
        "Explain the difference between inner join and left outer join",
        "What is an index and how does B-Tree indexing work?",
        "What are window functions in SQL?",
    ]
    for eq in educational:
        assert router.route(eq).kind == RequestKind.EDUCATIONAL, f"Expected EDUCATIONAL for: {eq}"


def test_route_connection_troubleshooting(router: IntentRouter) -> None:
    """Connection troubleshooting inquiries are routed to CONNECTION_HELP."""
    conn_queries = [
        "How do I connect to PostgreSQL?",
        "Connection refused on port 5432",
        "FATAL: password authentication failed for user 'postgres'",
        "Help me connect to SQLite database file",
    ]
    for cq in conn_queries:
        assert router.route(cq).kind == RequestKind.CONNECTION_HELP, f"Expected CONN for: {cq}"


def test_route_ambiguous_requests_require_clarification(router: IntentRouter) -> None:
    """Vague or underspecified inputs trigger CLARIFICATION_NEEDED (INV-04)."""
    ambiguous = [
        "users",
        "fix it",
        "do something",
        "cleanup",
    ]
    for amb in ambiguous:
        decision = router.route(amb)
        assert decision.kind == RequestKind.CLARIFICATION_NEEDED, f"Expected CLARIFY for: {amb}"
        assert decision.clarification_question is not None
        assert len(decision.clarification_question) > 0
