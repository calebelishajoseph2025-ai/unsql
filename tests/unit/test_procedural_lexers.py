"""Unit and property tests for custom procedural lexers (Packet 17.2, D-119).

Tests:
1. PLpgSQLLexer tokenizes PL/pgSQL, dollar-quoted blocks, and nested comments.
2. PLSQLLexer tokenizes PL/SQL, q-quoted strings, and bind variables.
3. SQLiteTriggerLexer tokenizes SQLite triggers, preserving BEGIN...END blocks.
4. Delimiters (;, --, /*, $$, BEGIN, END) inside strings or comments stay in one token.
5. Hypothesis property tests: lexers never crash on arbitrary input, and joining token
   values reproduces the original text verbatim (round-trip invariant).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.sql.lexers import (
    BaseLexer,
    PLpgSQLLexer,
    PLSQLLexer,
    SQLiteTriggerLexer,
    TokenType,
)


@pytest.mark.parametrize("lexer_cls", [PLpgSQLLexer, PLSQLLexer, SQLiteTriggerLexer])
def test_lexer_round_trip_verbatim(lexer_cls: type[BaseLexer]) -> None:
    """Joining token values reproduces original source string identically."""
    lexer = lexer_cls()
    sample = (
        "-- Header comment with ; inside\n"
        "CREATE OR REPLACE FUNCTION audit_fn() RETURNS TRIGGER AS $body$\n"
        "DECLARE\n"
        "  v_msg TEXT := 'hello; world /* not comment */';\n"
        "BEGIN\n"
        "  /* block comment with ; and $$ inside */\n"
        "  IF NEW.status = 'active' THEN\n"
        "    INSERT INTO log VALUES (NEW.id, v_msg);\n"
        "  END IF;\n"
        "  RETURN NEW;\n"
        "END;\n"
        "$body$ LANGUAGE plpgsql;"
    )
    tokens = lexer.tokenize(sample)
    assert "".join(t.value for t in tokens) == sample


def test_plpgsql_dollar_quoted_string_preserves_internal_delimiters() -> None:
    """Semicolons, comments, and block markers inside $$ stay inside DOLLAR_QUOTED_STRING."""
    lexer = PLpgSQLLexer()
    sql = "DO $code$ BEGIN UPDATE t SET x = 1; /* ; */ -- ;\n END; $code$;"
    tokens = lexer.tokenize(sql)

    # Only one standalone semicolon: after the DO block and none from inside $code$
    semicolons = [t for t in tokens if t.token_type == TokenType.SEMICOLON]
    assert len(semicolons) == 1

    dollar_tokens = [t for t in tokens if t.token_type == TokenType.DOLLAR_QUOTED_STRING]
    assert len(dollar_tokens) == 1
    assert "BEGIN UPDATE t SET x = 1;" in dollar_tokens[0].value
    assert "$code$" in dollar_tokens[0].value


def test_plpgsql_nested_block_comments() -> None:
    """PostgreSQL supports nested block comments /* outer /* inner */ outer */."""
    lexer = PLpgSQLLexer()
    sql = "SELECT /* outer /* nested ; */ still comment */ 1;"
    tokens = lexer.tokenize(sql)

    comments = [t for t in tokens if t.token_type == TokenType.COMMENT]
    assert len(comments) == 1
    assert comments[0].value == "/* outer /* nested ; */ still comment */"

    semicolons = [t for t in tokens if t.token_type == TokenType.SEMICOLON]
    assert len(semicolons) == 1


def test_plsql_q_quoted_strings() -> None:
    """Oracle q-quote strings q'[...]' or q'{...}' preserve semicolons and comments."""
    lexer = PLSQLLexer()
    sql = "v_sql := q'[SELECT * FROM emp WHERE name = 'O''Connor'; -- comment]';"
    tokens = lexer.tokenize(sql)

    string_tokens = [t for t in tokens if t.token_type == TokenType.STRING_LITERAL]
    assert len(string_tokens) == 1
    assert string_tokens[0].value == "q'[SELECT * FROM emp WHERE name = 'O''Connor'; -- comment]'"


def test_plsql_bind_variables() -> None:
    """Oracle bind variables :new, :old, :var are recognized."""
    lexer = PLSQLLexer()
    sql = ":new.total := :old.total + :val;"
    tokens = lexer.tokenize(sql)

    bind_tokens = [t for t in tokens if t.token_type == TokenType.BIND_VARIABLE]
    assert len(bind_tokens) == 3
    assert [t.value for t in bind_tokens] == [":new", ":old", ":val"]


def test_sqlite_trigger_tokenization() -> None:
    """SQLite trigger lexer distinguishes header tokens and body statements."""
    lexer = SQLiteTriggerLexer()
    sql = (
        "CREATE TRIGGER update_customer_address UPDATE OF street ON customers "
        "BEGIN "
        "  UPDATE orders SET address = 'changed; address' WHERE customer_id = old.id; "
        "END;"
    )
    tokens = lexer.tokenize(sql)

    assert tokens[0].value.upper() == "CREATE"
    assert tokens[2].value.upper() == "TRIGGER"

    # Semicolon inside 'changed; address' is not emitted as SEMICOLON token
    semicolons = [t for t in tokens if t.token_type == TokenType.SEMICOLON]
    assert len(semicolons) == 2  # One after UPDATE orders statement, one after END


# Property-based testing with Hypothesis (D-119 requirement: never raise on arbitrary input)
@settings(max_examples=100)
@given(st.text())
def test_hypothesis_plpgsql_lexer_never_crashes(text: str) -> None:
    """PLpgSQLLexer never raises on arbitrary input and preserves round-trip text."""
    lexer = PLpgSQLLexer()
    tokens = lexer.tokenize(text)
    assert "".join(t.value for t in tokens) == text


@settings(max_examples=100)
@given(st.text())
def test_hypothesis_plsql_lexer_never_crashes(text: str) -> None:
    """PLSQLLexer never raises on arbitrary input and preserves round-trip text."""
    lexer = PLSQLLexer()
    tokens = lexer.tokenize(text)
    assert "".join(t.value for t in tokens) == text


@settings(max_examples=100)
@given(st.text())
def test_hypothesis_sqlite_trigger_lexer_never_crashes(text: str) -> None:
    """SQLiteTriggerLexer never raises on arbitrary input and preserves round-trip text."""
    lexer = SQLiteTriggerLexer()
    tokens = lexer.tokenize(text)
    assert "".join(t.value for t in tokens) == text


def test_corpus_procedural_lexing() -> None:
    """Corpus validation: verify all corpus items tokenize cleanly and preserve text."""
    corpus_path = Path(__file__).parent.parent / "fixtures" / "lexers" / "corpus.json"
    with open(corpus_path, encoding="utf-8") as f:
        cases = json.load(f)

    for case in cases:
        dialect = case["dialect"]
        sql = case["sql"]
        lexer: BaseLexer
        if dialect == "plpgsql":
            lexer = PLpgSQLLexer()
        elif dialect == "plsql":
            lexer = PLSQLLexer()
        else:
            lexer = SQLiteTriggerLexer()

        tokens = lexer.tokenize(sql)
        assert "".join(t.value for t in tokens) == sql, f"Round-trip failed on {case['id']}"
