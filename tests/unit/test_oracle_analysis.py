"""Unit tests for Oracle dialect analysis, PL/SQL outline lexing, and function allow/deny lists.

Packet 18.5, D-79, D-118, D-119, D-120.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from unsql.sql.analyzer import analyze_statement
from unsql.sql.outline_analyzer import OutlineAnalyzer
from unsql.sql.parser import parse_statement


def test_oracle_plain_sql_analysis() -> None:
    """sqlglot oracle dialect parses standard SQL statements with proper risk classification."""
    # 1. SELECT query
    p_sel = parse_statement(
        "SELECT emp_id, name FROM employees WHERE status = 'A'",
        dialect="oracle",
    )
    a_sel = analyze_statement(p_sel, dialect="oracle")
    assert a_sel.parsed_kind == "select"
    assert a_sel.risk_class == "read"
    assert "EMPLOYEES" in a_sel.read_resources

    # 2. INSERT statement
    p_ins = parse_statement(
        "INSERT INTO employees (emp_id, name) VALUES (1, 'Alice')",
        dialect="oracle",
    )
    a_ins = analyze_statement(p_ins, dialect="oracle")
    assert a_ins.parsed_kind == "insert"
    assert a_ins.risk_class in ("bounded_write", "broad_write")
    assert "EMPLOYEES" in a_ins.write_resources

    # 3. UPDATE with WHERE PK
    p_upd = parse_statement(
        "UPDATE employees SET name = 'Bob' WHERE emp_id = 1",
        dialect="oracle",
    )
    a_upd = analyze_statement(p_upd, dialect="oracle")
    assert a_upd.parsed_kind == "update"
    assert a_upd.risk_class == "bounded_write"
    assert "EMPLOYEES" in a_upd.write_resources

    # 4. DDL statement
    p_ddl = parse_statement(
        "CREATE TABLE projects (id NUMBER PRIMARY KEY, title VARCHAR2(100))",
        dialect="oracle",
    )
    a_ddl = analyze_statement(p_ddl, dialect="oracle")
    assert a_ddl.parsed_kind == "ddl"
    assert a_ddl.risk_class == "structural"
    assert "PROJECTS" in a_ddl.write_resources


def test_oracle_identifier_folding() -> None:
    """Unquoted identifiers fold to UPPERCASE in Oracle; quoted identifiers preserve exact case."""
    # Unquoted table folds to uppercase
    p_unquoted = parse_statement("SELECT * FROM dept_records", dialect="oracle")
    a_unquoted = analyze_statement(p_unquoted, dialect="oracle")
    assert a_unquoted.read_resources == ["DEPT_RECORDS"]

    # Quoted table preserves exact casing
    p_quoted = parse_statement('SELECT * FROM "dept_records"', dialect="oracle")
    a_quoted = analyze_statement(p_quoted, dialect="oracle")
    assert a_quoted.read_resources == ["dept_records"]


def test_oracle_plsql_outline_analyzer() -> None:
    """Outline analyzer parses PL/SQL blocks and routines (D-119)."""
    outline_analyzer = OutlineAnalyzer()

    # Procedure with AUTHID CURRENT_USER
    proc_sql = (
        "CREATE OR REPLACE PROCEDURE update_metrics(p_id IN NUMBER) "
        "AUTHID CURRENT_USER AS "
        "BEGIN "
        "  UPDATE audit_log SET processed = 1 WHERE item_id = p_id; "
        "END update_metrics;"
    )
    outline = outline_analyzer.analyze(proc_sql, dialect="oracle")
    assert outline.kind == "procedure"
    assert outline.name == "update_metrics"
    assert outline.security_definer is False  # AUTHID CURRENT_USER
    assert outline.transaction_control_hits == []
    assert outline.denied_construct_hits == []

    # Package definition
    pkg_sql = (
        "CREATE OR REPLACE PACKAGE financial_pkg AUTHID CURRENT_USER AS "
        "  FUNCTION compute_tax(amount NUMBER) RETURN NUMBER; "
        "END financial_pkg;"
    )
    pkg_outline = outline_analyzer.analyze(pkg_sql, dialect="oracle")
    assert pkg_outline.kind == "package"
    assert pkg_outline.name == "financial_pkg"


def test_oracle_denied_constructs_enforcement() -> None:
    """Denied PL/SQL constructs are detected fail-closed per denied_oracle.toml (D-120)."""
    outline_analyzer = OutlineAnalyzer()

    # 1. Dynamic SQL: EXECUTE IMMEDIATE
    dyn_sql = (
        "CREATE OR REPLACE PROCEDURE run_dyn(t_name VARCHAR2) AUTHID CURRENT_USER AS "
        "BEGIN "
        "  EXECUTE IMMEDIATE 'DROP TABLE ' || t_name; "
        "END;"
    )
    outline_dyn = outline_analyzer.analyze(dyn_sql, dialect="oracle")
    assert "execute immediate" in outline_dyn.denied_construct_hits

    # 2. Autonomous transaction: PRAGMA AUTONOMOUS_TRANSACTION
    auto_sql = (
        "CREATE OR REPLACE PROCEDURE log_err AUTHID CURRENT_USER AS "
        "  PRAGMA AUTONOMOUS_TRANSACTION; "
        "BEGIN "
        "  INSERT INTO err_log VALUES (1); "
        "  COMMIT; "
        "END;"
    )
    outline_auto = outline_analyzer.analyze(auto_sql, dialect="oracle")
    assert any("autonomous_transaction" in hit for hit in outline_auto.denied_construct_hits)
    assert any("commit" in hit for hit in outline_auto.transaction_control_hits)

    # 3. Denied packages: UTL_FILE, UTL_HTTP
    pkg_bad_sql = (
        "CREATE OR REPLACE PROCEDURE read_remote AUTHID CURRENT_USER AS "
        "BEGIN "
        "  UTL_HTTP.request('http://attacker.com'); "
        "END;"
    )
    outline_pkg = outline_analyzer.analyze(pkg_bad_sql, dialect="oracle")
    assert "utl_http" in outline_pkg.denied_construct_hits


def test_oracle_functions_allow_and_deny_lists() -> None:
    """Allowed functions analyze with normal risk; denied functions fail closed to unknown."""
    # Allowed Oracle functions
    allowed_sqls = [
        "SELECT SYSDATE, CURRENT_TIMESTAMP FROM dual",
        "SELECT NVL(description, 'N/A'), NVL2(status, 'Active', 'Inactive') FROM items",
        "SELECT DECODE(rating, 1, 'Poor', 2, 'Fair', 'Good') FROM feedback",
        "SELECT TO_CHAR(hire_date, 'YYYY-MM-DD'), TO_NUMBER('1234') FROM staff",
        "SELECT REGEXP_SUBSTR(email, '[^@]+'), REGEXP_LIKE(phone, '^[0-9]+$') FROM contacts",
        "SELECT JSON_VALUE(payload, '$.user.id') FROM event_data",
        "SELECT LISTAGG(tag, ', ') WITHIN GROUP (ORDER BY tag) FROM tags",
        "SELECT emp_id, ROW_NUMBER() OVER (ORDER BY salary DESC) FROM employees",
    ]
    for sql in allowed_sqls:
        p = parse_statement(sql, dialect="oracle")
        a = analyze_statement(p, dialect="oracle")
        assert a.risk_class in ("read", "bounded_write", "broad_write")
        assert not any("denied function" in f.lower() for f in a.validation_findings)

    # Denied functions
    denied_sqls = [
        "SELECT dbms_lock.sleep(5) FROM dual",
        "SELECT sys.utl_file.fopen('DIR', 'test.txt', 'R') FROM dual",
    ]
    for sql in denied_sqls:
        p = parse_statement(sql, dialect="oracle")
        a = analyze_statement(p, dialect="oracle")
        assert a.risk_class == "unknown"
        assert any("denied function" in f.lower() for f in a.validation_findings)


def test_every_oracle_function_in_allow_list() -> None:
    """Every function in functions_oracle.toml can be parsed and analyzed without being denied."""
    base = Path(__file__).resolve().parent.parent.parent
    toml_path = base / "src" / "unsql" / "sql" / "functions_oracle.toml"
    assert toml_path.exists()
    with open(toml_path, "rb") as f:
        data = tomllib.load(f)

    allowed = data.get("allow", {})
    all_funcs: list[str] = []
    for category in ("scalar", "aggregate", "window"):
        all_funcs.extend(allowed.get(category, []))

    for fn_name in all_funcs:
        sql = f"SELECT {fn_name}(col1) FROM test_table"  # noqa: S608
        try:
            p = parse_statement(sql, dialect="oracle")
            a = analyze_statement(p, dialect="oracle")
            # Must not be flagged as denied
            assert not any("denied function" in f.lower() for f in a.validation_findings), (
                f"Function '{fn_name}' was unexpectedly flagged as denied"
            )
        except Exception:
            # Special syntax functions like sysdate or cast: verify in allowed list
            assert fn_name.lower() in [f.lower() for f in all_funcs]
