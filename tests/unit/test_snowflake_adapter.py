"""Unit tests for SnowflakeEngineAdapter in STATIC mode."""

from __future__ import annotations

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import PolicyError, ValidationError
from unsql.domain.ids import ConnectionID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.capabilities import SNOWFLAKE_CAPABILITIES
from unsql.engines.snowflake import SnowflakeEngineAdapter, lint_sql_for_dialect_leaks


@pytest.fixture
def snowflake_adapter() -> SnowflakeEngineAdapter:
    ctx = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="snowflake",
        server_version="8.0.0",
        database_name="snowflake://test_account/test_db",
        schema_name="PUBLIC",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=False,
            cancellation=True,
            preview_rollback_safe=False,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SnowflakeEngineAdapter(ctx)
    adapter.connect()
    return adapter


def test_snowflake_capabilities():
    assert SNOWFLAKE_CAPABILITIES.engine_type == "snowflake"
    assert SNOWFLAKE_CAPABILITIES.transactions is True
    assert SNOWFLAKE_CAPABILITIES.savepoints is False
    assert SNOWFLAKE_CAPABILITIES.ddl_transactions is False
    assert SNOWFLAKE_CAPABILITIES.cancellation is True
    assert "sql" in SNOWFLAKE_CAPABILITIES.supported_languages
    assert SNOWFLAKE_CAPABILITIES.is_managed_service is True


def test_snowflake_health_check(snowflake_adapter: SnowflakeEngineAdapter):
    health = snowflake_adapter.health_check()
    assert health.ok is True
    assert "STATIC mode" in health.message


def test_snowflake_introspection(snowflake_adapter: SnowflakeEngineAdapter):
    snap = snowflake_adapter.introspect()
    table_names = {t.name for t in snap.tables}
    assert "DEPARTMENTS" in table_names
    assert "EMPLOYEES" in table_names
    assert "CUSTOMERS" in table_names
    assert "PRODUCTS" in table_names
    assert "ORDERS" in table_names
    assert "ORDER_ITEMS" in table_names
    assert "AUDIT_LOG" in table_names

    # Check products.tags fixture extension
    products_tbl = next(t for t in snap.tables if t.name == "PRODUCTS")
    col_names = {c.name for c in products_tbl.columns}
    assert "TAGS" in col_names


def test_snowflake_dialect_leak_linter():
    # Valid Snowflake syntax must not produce hits
    assert len(lint_sql_for_dialect_leaks("SELECT * FROM orders QUALIFY ROW_NUMBER() OVER (...) = 1")) == 0
    assert len(lint_sql_for_dialect_leaks("SELECT p.name, f.value::string FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f")) == 0
    assert len(lint_sql_for_dialect_leaks("SELECT COALESCE(total, 0), NVL(status, 'unknown'), CURRENT_TIMESTAMP")) == 0

    # Forbidden constructs must produce hits
    assert any("ROWNUM" in h for h in lint_sql_for_dialect_leaks("SELECT * FROM orders WHERE ROWNUM <= 5"))
    assert any("CREATE TRIGGER" in h for h in lint_sql_for_dialect_leaks("CREATE TRIGGER trg AFTER INSERT ON orders ..."))
    assert any("CREATE INDEX" in h for h in lint_sql_for_dialect_leaks("CREATE INDEX idx_orders ON orders (cust_id)"))
    assert any("AUTO_INCREMENT" in h for h in lint_sql_for_dialect_leaks("CREATE TABLE t (id INT AUTO_INCREMENT)"))
    assert any("SERIAL" in h for h in lint_sql_for_dialect_leaks("CREATE TABLE t (id SERIAL)"))
    assert any("Backtick" in h for h in lint_sql_for_dialect_leaks("SELECT `order_id` FROM orders"))
    assert any("Bracket" in h for h in lint_sql_for_dialect_leaks("SELECT [order_id] FROM orders"))
    assert any("FOR UPDATE" in h for h in lint_sql_for_dialect_leaks("SELECT * FROM orders FOR UPDATE"))


def test_snowflake_savepoints_fail_closed(snowflake_adapter: SnowflakeEngineAdapter):
    with pytest.raises(PolicyError) as exc_info:
        snowflake_adapter.create_savepoint("sp1")
    assert "savepoints" in str(exc_info.value)


def test_snowflake_execute_unit_qualify(snowflake_adapter: SnowflakeEngineAdapter):
    sql = "SELECT cust_id, order_id, order_date, status FROM orders QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(status) = 'CANCELLED'"
    res = snowflake_adapter.execute_unit(sql)
    assert res.status == "ok"
    assert res.rows_affected > 0
    # Every returned row must have status CANCELLED
    for r in res.rows:
        status_val = r.get("status") or r.get("STATUS")
        assert status_val is not None and status_val.upper() == "CANCELLED"


def test_snowflake_outline_analyzer():
    from unsql.sql.outline_analyzer import OutlineAnalyzer

    sql = """
    CREATE OR REPLACE PROCEDURE dept_salaries()
    RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER)
    LANGUAGE SQL
    AS $$
    DECLARE
        res RESULTSET DEFAULT (SELECT d.name, SUM(e.salary) FROM departments d JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.name);
    BEGIN
        RETURN TABLE(res);
    END;
    $$;
    """
    outline = OutlineAnalyzer().analyze(sql, dialect="snowflake")
    assert outline.kind == "procedure"
    assert outline.name == "dept_salaries"
    assert outline.language == "sql"
    assert outline.analysis_confidence == "outline"
    assert "departments" in [t.lower() for t in outline.target_tables]
    assert "employees" in [t.lower() for t in outline.target_tables]

    call_outline = OutlineAnalyzer().analyze("CALL dept_salaries();", dialect="snowflake")
    assert call_outline.kind == "call"
    assert call_outline.name == "dept_salaries"

    denied_sql = "CREATE OR REPLACE PROCEDURE p() LANGUAGE JAVA AS $$ ... $$;"
    denied_outline = OutlineAnalyzer().analyze(denied_sql, dialect="snowflake")
    assert denied_outline.analysis_confidence == "opaque"

