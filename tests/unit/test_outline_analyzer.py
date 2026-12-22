"""Unit and table-driven tests for outline analyzer and denied constructs (Packet 17.4).

Enforces D-119, D-120:
1. Token-level analysis: keywords inside strings or comments never trigger hits.
2. Every entry in denied_sqlite.toml, denied_postgres.toml, denied_oracle.toml tested.
3. Analysis confidence: full for valid SQLite triggers, outline for PL/pgSQL/PL/SQL.
4. Dynamic SQL opt-in via allow_dynamic_sql=True on PostgreSQL only.
5. Incomplete statement rejection via sqlite3.complete_statement on SQLite.
"""

from __future__ import annotations

import pytest

from unsql.sql.outline_analyzer import OutlineAnalyzer, load_denied_constructs


@pytest.fixture
def analyzer() -> OutlineAnalyzer:
    return OutlineAnalyzer()


# --- SQLite Tests ---


def test_sqlite_trigger_positive_outline(analyzer: OutlineAnalyzer) -> None:
    """Valid SQLite trigger yields full analysis confidence with targets and statements."""
    sql = """
    CREATE TRIGGER tr_audit AFTER INSERT ON accounts
    FOR EACH ROW
    WHEN new.balance > 1000
    BEGIN
        INSERT INTO audit_log (acc_id, action) VALUES (new.id, 'large_deposit');
        UPDATE stats SET count = count + 1 WHERE id = 1;
    END;
    """
    outline = analyzer.analyze(sql, "sqlite")
    assert outline.kind == "trigger"
    assert outline.name == "tr_audit"
    assert outline.trigger_table == "accounts"
    assert outline.trigger_timing == "after"
    assert "insert" in outline.trigger_events
    assert outline.trigger_for_each_row is True
    assert outline.when_clause == "new.balance > 1000"
    assert outline.analysis_confidence == "full"
    assert len(outline.embedded_statements) == 2
    assert "audit_log" in outline.target_tables
    assert "stats" in outline.target_tables
    assert len(outline.denied_construct_hits) == 0


def test_sqlite_trigger_incomplete_statement_rejected(analyzer: OutlineAnalyzer) -> None:
    """Trigger missing END closing token is rejected by complete_statement check (D-119 rule 2)."""
    sql = "CREATE TRIGGER tr_broken AFTER INSERT ON t BEGIN INSERT INTO x VALUES(1);"
    outline = analyzer.analyze(sql, "sqlite")
    assert outline.analysis_confidence == "opaque"
    assert "sqlite_incomplete_statement" in outline.findings


def test_sqlite_comment_and_string_containment(analyzer: OutlineAnalyzer) -> None:
    """Keywords like COMMIT, BEGIN, PRAGMA inside comments or strings do NOT trigger hits."""
    sql = """
    CREATE TRIGGER tr_safe AFTER INSERT ON t
    BEGIN
        -- This comment mentions COMMIT, ROLLBACK, and PRAGMA
        /* Block comment with ATTACH and DETACH */
        INSERT INTO audit VALUES ('COMMIT; PRAGMA; load_extension');
    END;
    """
    outline = analyzer.analyze(sql, "sqlite")
    assert outline.analysis_confidence == "full"
    assert len(outline.denied_construct_hits) == 0
    assert len(outline.transaction_control_hits) == 0


# Table-driven tests for every denied construct in denied_sqlite.toml
def test_all_denied_sqlite_entries_have_tests(analyzer: OutlineAnalyzer) -> None:
    """Every entry in denied_sqlite.toml must trigger a denied construct hit."""
    denied = load_denied_constructs("sqlite")

    # 1. Transaction control keywords
    assert len(denied.transaction_control_keywords) > 0
    for kw in sorted(denied.transaction_control_keywords):
        sql = f"CREATE TRIGGER tr_tx AFTER INSERT ON t BEGIN {kw}; END;"
        outline = analyzer.analyze(sql, "sqlite")
        assert kw in outline.denied_construct_hits, f"Expected {kw} to be denied in SQLite"
        assert outline.analysis_confidence == "opaque"

    # 2. Denied functions
    assert len(denied.denied_functions) > 0
    for fn in sorted(denied.denied_functions):
        sql = f"CREATE TRIGGER tr_fn AFTER INSERT ON t BEGIN SELECT {fn}('foo'); END;"
        outline = analyzer.analyze(sql, "sqlite")
        assert fn in outline.denied_construct_hits, f"Expected {fn} to be denied in SQLite"
        assert outline.analysis_confidence == "opaque"

    # 3. Denied commands
    assert len(denied.denied_commands) > 0
    for cmd in sorted(denied.denied_commands):
        sql = f"CREATE TRIGGER tr_cmd AFTER INSERT ON t BEGIN {cmd} foreign_keys = ON; END;"
        outline = analyzer.analyze(sql, "sqlite")
        assert cmd in outline.denied_construct_hits, f"Expected {cmd} to be denied in SQLite"
        assert outline.analysis_confidence == "opaque"


# --- PostgreSQL Tests ---


def test_postgres_plpgsql_function_positive_outline(analyzer: OutlineAnalyzer) -> None:
    """Valid PL/pgSQL function produces outline confidence with targets and called routines."""
    sql = """
    CREATE OR REPLACE FUNCTION calc_bonus(p_emp_id INT) RETURNS NUMERIC AS $$
    DECLARE
        v_sal NUMERIC;
    BEGIN
        SELECT sal INTO v_sal FROM employees WHERE id = p_emp_id;
        INSERT INTO bonus_log (emp_id, bonus) VALUES (p_emp_id, v_sal * 0.1);
        PERFORM notify_manager(p_emp_id);
        RETURN v_sal * 0.1;
    END;
    $$ LANGUAGE plpgsql STABLE;
    """
    outline = analyzer.analyze(sql, "postgres")
    assert outline.kind == "function"
    assert outline.name == "calc_bonus"
    assert outline.language == "plpgsql"
    assert outline.volatility == "stable"
    assert outline.security_definer is False
    assert outline.analysis_confidence == "outline"
    assert "bonus_log" in outline.target_tables
    assert "notify_manager" in outline.called_routines
    assert len(outline.denied_construct_hits) == 0


def test_postgres_anonymous_block_positive_outline(analyzer: OutlineAnalyzer) -> None:
    """DO block with cursor loop is analyzed as anonymous_block with outline confidence."""
    sql = """
    DO $$
    DECLARE
        cur CURSOR FOR SELECT id, balance FROM accounts;
        r RECORD;
    BEGIN
        OPEN cur;
        LOOP
            FETCH cur INTO r;
            EXIT WHEN NOT FOUND;
            UPDATE accounts SET balance = balance + 10 WHERE id = r.id;
        END LOOP;
        CLOSE cur;
    END;
    $$ LANGUAGE plpgsql;
    """
    outline = analyzer.analyze(sql, "postgres")
    assert outline.kind == "anonymous_block"
    assert outline.language == "plpgsql"
    assert outline.analysis_confidence == "outline"
    assert "explicit_cursor" in outline.cursor_declarations
    assert "accounts" in outline.target_tables
    assert len(outline.denied_construct_hits) == 0


def test_postgres_dynamic_sql_denied_by_default(analyzer: OutlineAnalyzer) -> None:
    """EXECUTE inside plpgsql is denied by default."""
    sql = """
    CREATE OR REPLACE PROCEDURE run_dyn(p_tbl TEXT) AS $$
    BEGIN
        EXECUTE 'TRUNCATE TABLE ' || quote_ident(p_tbl);
    END;
    $$ LANGUAGE plpgsql;
    """
    outline = analyzer.analyze(sql, "postgres", allow_dynamic_sql=False)
    assert "execute" in outline.denied_construct_hits
    assert outline.analysis_confidence == "opaque"
    assert any("denied_dynamic_sql:execute" in f for f in outline.findings)


def test_postgres_dynamic_sql_opt_in(analyzer: OutlineAnalyzer) -> None:
    """EXECUTE with allow_dynamic_sql=True yields outline confidence (D-120)."""
    sql = """
    CREATE OR REPLACE PROCEDURE run_dyn(p_tbl TEXT) AS $$
    BEGIN
        EXECUTE 'TRUNCATE TABLE ' || quote_ident(p_tbl);
    END;
    $$ LANGUAGE plpgsql;
    """
    outline = analyzer.analyze(sql, "postgres", allow_dynamic_sql=True)
    assert outline.analysis_confidence == "outline"
    assert "dynamic_sql_allowed_by_user_config" in outline.findings
    assert "execute" not in outline.denied_construct_hits


def test_postgres_comment_and_string_containment(analyzer: OutlineAnalyzer) -> None:
    """Denied constructs inside comments or strings in PostgreSQL do NOT trigger hits."""
    sql = """
    CREATE OR REPLACE FUNCTION test_safe() RETURNS VOID AS $$
    BEGIN
        -- line comment with COMMIT, pg_notify, EXECUTE
        /* block comment /* with nested */ pg_sleep */
        INSERT INTO audit VALUES ('EXECUTE IMMEDIATE; COMMIT; pg_notify');
    END;
    $$ LANGUAGE plpgsql;
    """
    outline = analyzer.analyze(sql, "postgres")
    assert outline.analysis_confidence == "outline"
    assert len(outline.denied_construct_hits) == 0


# Table-driven test for every denied construct in denied_postgres.toml
def test_all_denied_postgres_entries_have_tests(analyzer: OutlineAnalyzer) -> None:
    """Every entry in denied_postgres.toml must trigger a denied construct hit."""
    denied = load_denied_constructs("postgres")

    # 1. Dynamic SQL keywords
    assert len(denied.dynamic_sql_keywords) > 0
    for kw in sorted(denied.dynamic_sql_keywords):
        sql = f"CREATE FUNCTION f() RETURNS VOID AS $$ BEGIN {kw} 'foo'; END; $$ LANGUAGE plpgsql;"
        outline = analyzer.analyze(sql, "postgres", allow_dynamic_sql=False)
        assert kw in outline.denied_construct_hits, f"Expected {kw} to be denied in Postgres"
        assert outline.analysis_confidence == "opaque"

    # 2. Transaction control keywords
    assert len(denied.transaction_control_keywords) > 0
    for kw in sorted(denied.transaction_control_keywords):
        sql = f"CREATE PROCEDURE p() AS $$ BEGIN {kw}; END; $$ LANGUAGE plpgsql;"
        outline = analyzer.analyze(sql, "postgres")
        assert kw in outline.denied_construct_hits, f"Expected {kw} to be denied in Postgres"
        assert outline.analysis_confidence == "opaque"

    # 3. Denied languages
    assert len(denied.denied_languages) > 0
    for lang in sorted(denied.denied_languages):
        sql = f"CREATE FUNCTION f() RETURNS INT AS $$ return 1 $$ LANGUAGE {lang};"
        outline = analyzer.analyze(sql, "postgres")
        assert lang in outline.denied_construct_hits, f"Expected language {lang} to be denied"
        assert outline.analysis_confidence == "opaque"

    # 4. Denied functions
    assert len(denied.denied_functions) > 0
    for fn in sorted(denied.denied_functions):
        sql = (
            f"CREATE FUNCTION f() RETURNS VOID AS $$ BEGIN PERFORM {fn}('foo'); END; $$ "
            "LANGUAGE plpgsql;"
        )
        outline = analyzer.analyze(sql, "postgres")
        assert fn in outline.denied_construct_hits, f"Expected {fn} to be denied in Postgres"
        assert outline.analysis_confidence == "opaque"

    # 5. Denied commands
    assert len(denied.denied_commands) > 0
    for cmd in sorted(denied.denied_commands):
        sql = (
            f"CREATE FUNCTION f() RETURNS VOID AS $$ BEGIN {cmd} channel; END; $$ LANGUAGE plpgsql;"
        )
        outline = analyzer.analyze(sql, "postgres")
        assert cmd in outline.denied_construct_hits, f"Expected {cmd} to be denied in Postgres"
        assert outline.analysis_confidence == "opaque"
        assert outline.analysis_confidence == "opaque"


# --- Oracle Tests ---


def test_oracle_procedure_positive_outline(analyzer: OutlineAnalyzer) -> None:
    """Valid Oracle procedure with AUTHID CURRENT_USER yields outline confidence."""
    sql = """
    CREATE OR REPLACE PROCEDURE update_dept(p_id IN NUMBER) AUTHID CURRENT_USER IS
    BEGIN
        UPDATE departments SET active = 1 WHERE id = p_id;
    END update_dept;
    """
    outline = analyzer.analyze(sql, "oracle")
    assert outline.kind == "procedure"
    assert outline.name == "update_dept"
    assert outline.language == "plsql"
    assert outline.security_definer is False
    assert outline.analysis_confidence == "outline"
    assert "departments" in outline.target_tables
    assert len(outline.denied_construct_hits) == 0


def test_oracle_definer_rights_default_flagged(analyzer: OutlineAnalyzer) -> None:
    """Procedure without AUTHID CURRENT_USER defaults to definer rights (D-118, D-133)."""
    sql = """
    CREATE OR REPLACE PROCEDURE default_rights IS
    BEGIN
        INSERT INTO audit VALUES (1);
    END;
    """
    outline = analyzer.analyze(sql, "oracle")
    assert outline.security_definer is True
    assert "oracle_definer_rights_default" in outline.findings


def test_oracle_comment_and_q_quote_containment(analyzer: OutlineAnalyzer) -> None:
    """Denied keywords inside Oracle q-quotes or comments do NOT trigger hits."""
    sql = """
    CREATE OR REPLACE PROCEDURE q_test AUTHID CURRENT_USER IS
        v_sql VARCHAR2(200) := q'[COMMIT; ROLLBACK; UTL_FILE.FOPEN; EXECUTE IMMEDIATE]';
    BEGIN
        -- Line comment with COMMIT and DBMS_SCHEDULER
        INSERT INTO audit VALUES (v_sql);
    END;
    """
    outline = analyzer.analyze(sql, "oracle")
    assert outline.analysis_confidence == "outline"
    assert len(outline.denied_construct_hits) == 0


# Table-driven test for every denied construct in denied_oracle.toml
def test_all_denied_oracle_entries_have_tests(analyzer: OutlineAnalyzer) -> None:
    """Every entry in denied_oracle.toml must trigger a denied construct hit."""
    denied = load_denied_constructs("oracle")

    # 1. Dynamic SQL keywords
    assert len(denied.dynamic_sql_keywords) > 0
    for dyn in sorted(denied.dynamic_sql_keywords):
        if dyn == "open for":
            sql = "BEGIN OPEN c FOR 'SELECT 1 FROM dual'; END;"
        elif dyn == "dbms_sql":
            sql = "BEGIN dbms_sql.parse(c, 'SELECT 1 FROM dual', 1); END;"
        else:
            sql = f"BEGIN {dyn} 'SELECT 1 FROM dual'; END;"  # noqa: S608
        outline = analyzer.analyze(sql, "oracle")
        assert dyn in outline.denied_construct_hits, f"Expected {dyn} to be denied in Oracle"
        assert outline.analysis_confidence == "opaque"

    # 2. Transaction control keywords
    assert len(denied.transaction_control_keywords) > 0
    for tx in sorted(denied.transaction_control_keywords):
        if tx == "pragma autonomous_transaction":
            sql = "CREATE PROCEDURE p IS PRAGMA AUTONOMOUS_TRANSACTION; BEGIN NULL; END;"
        else:
            sql = f"BEGIN {tx}; END;"
        outline = analyzer.analyze(sql, "oracle")
        assert tx in outline.denied_construct_hits, f"Expected {tx} to be denied in Oracle"
        assert outline.analysis_confidence == "opaque"

    # 3. Denied packages
    assert len(denied.denied_packages) > 0
    for pkg in sorted(denied.denied_packages):
        sql = f"BEGIN {pkg}.call_something(); END;"
        outline = analyzer.analyze(sql, "oracle")
        assert pkg in outline.denied_construct_hits, (
            f"Expected package {pkg} to be denied in Oracle"
        )
        assert outline.analysis_confidence == "opaque"

    # 4. Denied commands
    assert len(denied.denied_commands) > 0
    for cmd in sorted(denied.denied_commands):
        sql = f"BEGIN {cmd} 'dir'; END;"
        outline = analyzer.analyze(sql, "oracle")
        assert cmd in outline.denied_construct_hits, (
            f"Expected command {cmd} to be denied in Oracle"
        )
        assert outline.analysis_confidence == "opaque"
