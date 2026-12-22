"""Integration tests for Oracle schema introspection and fingerprint sensitivity.

Packet 18.4, D-132, INV-05.
"""

from __future__ import annotations

import contextlib

import pytest

from tests.unit.test_oracle_connection import (
    get_test_oracle_dsn,
    is_oracle_reachable,
    make_oracle_context,
)
from unsql.engines.oracle import OracleEngineAdapter


@pytest.fixture
def oracle_adapter() -> OracleEngineAdapter:
    if not is_oracle_reachable():
        pytest.skip("Oracle 26ai instance unreachable")
    dsn = get_test_oracle_dsn()
    assert dsn is not None
    ctx = make_oracle_context(dsn=dsn)
    adapter = OracleEngineAdapter(ctx, enforce_tickets=False)
    adapter.connect()

    # Clean up prior test objects if present
    cleanup_statements = [
        "DROP TRIGGER trig_intro_emp",
        "DROP PROCEDURE proc_intro_calc",
        "DROP FUNCTION func_intro_add",
        "DROP PACKAGE pkg_intro_tools",
        "DROP VIEW v_intro_emp",
        "DROP TABLE tbl_intro_emp CASCADE CONSTRAINTS",
        "DROP TABLE tbl_intro_dept CASCADE CONSTRAINTS",
        "DROP SEQUENCE seq_intro_id",
        "DROP TYPE typ_intro_coord",
    ]
    for stmt in cleanup_statements:
        with contextlib.suppress(Exception):
            adapter.execute_unit(
                f"BEGIN EXECUTE IMMEDIATE '{stmt}'; EXCEPTION WHEN OTHERS THEN NULL; END;",
                _ticket_verified=True,
            )

    try:
        yield adapter
    finally:
        for stmt in cleanup_statements:
            with contextlib.suppress(Exception):
                adapter.execute_unit(
                    f"BEGIN EXECUTE IMMEDIATE '{stmt}'; EXCEPTION WHEN OTHERS THEN NULL; END;",
                    _ticket_verified=True,
                )
        adapter.disconnect()


def test_oracle_introspection_comprehensive_catalog(  # noqa: PLR0915
    oracle_adapter: OracleEngineAdapter,
) -> None:
    """Introspect tables, constraints, indexes, views, routines, sequences, triggers, types."""
    # 1. Departments table (referenced by FK)
    oracle_adapter.execute_unit(
        "CREATE TABLE tbl_intro_dept ("
        "  dept_id INT PRIMARY KEY, "
        "  dept_name VARCHAR2(50) NOT NULL"
        ")",
        _ticket_verified=True,
    )

    # 2. Employees table with FK, unique constraint, index
    oracle_adapter.execute_unit(
        "CREATE TABLE tbl_intro_emp ("
        "  emp_id INT PRIMARY KEY, "
        "  dept_id INT REFERENCES tbl_intro_dept(dept_id), "
        "  email VARCHAR2(100) UNIQUE, "
        "  salary NUMBER(10,2) DEFAULT 50000"
        ")",
        _ticket_verified=True,
    )
    oracle_adapter.execute_unit(
        "CREATE INDEX idx_intro_emp_dept ON tbl_intro_emp(dept_id)",
        _ticket_verified=True,
    )

    # 3. View
    oracle_adapter.execute_unit(
        "CREATE VIEW v_intro_emp AS SELECT emp_id, email FROM tbl_intro_emp",
        _ticket_verified=True,
    )

    # 4. Sequence
    oracle_adapter.execute_unit(
        "CREATE SEQUENCE seq_intro_id START WITH 100 INCREMENT BY 5",
        _ticket_verified=True,
    )

    # 5. Trigger
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE TRIGGER trig_intro_emp "
        "BEFORE INSERT OR UPDATE ON tbl_intro_emp "
        "FOR EACH ROW "
        "BEGIN "
        "  NULL; "
        "END;",
        _ticket_verified=True,
    )

    # 7. Procedure with AUTHID CURRENT_USER (invoker's rights, security_definer=False)
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PROCEDURE proc_intro_calc(x IN NUMBER) "
        "AUTHID CURRENT_USER AS "
        "BEGIN "
        "  NULL; "
        "END;",
        _ticket_verified=True,
    )

    # 8. Function with default definer's rights (security_definer=True)
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE FUNCTION func_intro_add(a IN NUMBER, b IN NUMBER) "
        "RETURN NUMBER AS "
        "BEGIN "
        "  RETURN a + b; "
        "END;",
        _ticket_verified=True,
    )

    # 9. Package
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PACKAGE pkg_intro_tools AS   PROCEDURE ping; END pkg_intro_tools;",
        _ticket_verified=True,
    )

    # Perform full introspection
    snap = oracle_adapter.introspect()
    assert snap.schema_fingerprint is not None
    assert len(snap.schema_fingerprint) == 64

    # Verify tables
    table_names = [t.name for t in snap.tables]
    assert "TBL_INTRO_DEPT" in table_names
    assert "TBL_INTRO_EMP" in table_names

    emp_meta = next(t for t in snap.tables if t.name == "TBL_INTRO_EMP")
    col_names = [c.name for c in emp_meta.columns]
    assert "EMP_ID" in col_names
    assert "DEPT_ID" in col_names
    assert "EMAIL" in col_names
    assert "SALARY" in col_names

    # Check constraints on EMP table
    cons_types = [c.type for c in emp_meta.constraints]
    assert "primary_key" in cons_types
    assert "foreign_key" in cons_types

    # Check index
    idx_names = [i.name for i in emp_meta.indexes]
    assert any("IDX_INTRO_EMP_DEPT" in idx for idx in idx_names)

    # Verify view
    view_names = [v.name for v in snap.views]
    assert "V_INTRO_EMP" in view_names
    v_meta = next(v for v in snap.views if v.name == "V_INTRO_EMP")
    assert any(c.name == "EMP_ID" for c in v_meta.columns)

    # Verify sequence
    seq_names = [s.name for s in snap.sequences]
    assert "SEQ_INTRO_ID" in seq_names
    seq_meta = next(s for s in snap.sequences if s.name == "SEQ_INTRO_ID")
    assert seq_meta.increment_by == 5

    # Verify types and materialized views containers
    assert isinstance(snap.types, list)
    assert isinstance(snap.materialized_views, list)

    # Verify trigger
    trig_names = [tr.name for tr in snap.triggers]
    assert "TRIG_INTRO_EMP" in trig_names
    trig_meta = next(tr for tr in snap.triggers if tr.name == "TRIG_INTRO_EMP")
    assert trig_meta.timing == "before"
    assert "insert" in trig_meta.events
    assert "update" in trig_meta.events
    assert len(trig_meta.source_hash) == 64

    # Verify routines
    routine_names = [r.name for r in snap.routines]
    assert "PROC_INTRO_CALC" in routine_names
    assert "FUNC_INTRO_ADD" in routine_names
    assert "PKG_INTRO_TOOLS" in routine_names

    proc_meta = next(r for r in snap.routines if r.name == "PROC_INTRO_CALC")
    assert proc_meta.kind == "procedure"
    assert proc_meta.compile_status == "valid"
    assert proc_meta.security_definer is False  # AUTHID CURRENT_USER (D-133)
    assert len(proc_meta.source_hash) == 64

    func_meta = next(r for r in snap.routines if r.name == "FUNC_INTRO_ADD")
    assert func_meta.kind == "function"
    assert func_meta.compile_status == "valid"
    assert func_meta.security_definer is True  # Default definer rights


def test_oracle_fingerprint_sensitivity(oracle_adapter: OracleEngineAdapter) -> None:
    """Schema fingerprint changes when schema structure or procedural units change (INV-05)."""
    oracle_adapter.execute_unit(
        "CREATE TABLE tbl_intro_dept (dept_id INT PRIMARY KEY, name VARCHAR2(50))",
        _ticket_verified=True,
    )
    snap1 = oracle_adapter.introspect()
    fp1 = snap1.schema_fingerprint

    # 1. Alter table adds column -> fingerprint changes
    oracle_adapter.execute_unit(
        "ALTER TABLE tbl_intro_dept ADD (budget NUMBER(12,2))",
        _ticket_verified=True,
    )
    snap2 = oracle_adapter.introspect()
    fp2 = snap2.schema_fingerprint
    assert fp1 != fp2, "Adding a column must change schema fingerprint"

    # 2. Add procedural unit -> fingerprint changes
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PROCEDURE proc_intro_calc AUTHID CURRENT_USER AS BEGIN NULL; END;",
        _ticket_verified=True,
    )
    snap3 = oracle_adapter.introspect()
    fp3 = snap3.schema_fingerprint
    assert fp2 != fp3, "Adding a procedure must change schema fingerprint"

    # 3. Modify procedure code -> procedure source_hash and schema fingerprint change
    oracle_adapter.execute_unit(
        "CREATE OR REPLACE PROCEDURE proc_intro_calc AUTHID CURRENT_USER AS "
        "BEGIN DBMS_OUTPUT.PUT_LINE('modified'); END;",
        _ticket_verified=True,
    )
    snap4 = oracle_adapter.introspect()
    fp4 = snap4.schema_fingerprint
    assert fp3 != fp4, "Modifying procedure body must change schema fingerprint"

    proc3 = next(r for r in snap3.routines if r.name == "PROC_INTRO_CALC")
    proc4 = next(r for r in snap4.routines if r.name == "PROC_INTRO_CALC")
    assert proc3.source_hash != proc4.source_hash, (
        "Procedure source_hash must reflect modified code"
    )
