"""Oracle 26ai Free verification spike (Packet 18.1, D-131, D-132, D-145)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import oracledb
import sqlglot


def run_spike() -> dict[str, Any]:  # noqa: PLR0915
    env_file = Path("tests/docker/.env")
    dsn = None
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("UNSQL_TEST_ORACLE_DSN="):
                dsn = line.split("=", 1)[1].strip()

    if not dsn:
        raise RuntimeError("UNSQL_TEST_ORACLE_DSN not set in tests/docker/.env")

    user_pass, host_svc = dsn.split("@", 1)
    user, password = user_pass.split(":", 1)
    host_port, svc = host_svc.split("/", 1)
    host, port = host_port.split(":", 1) if ":" in host_port else (host_port, 1521)

    # 1. Thin mode connection
    conn = oracledb.connect(
        user=user,
        password=password,
        host=host,
        port=int(port),
        service_name=svc,
    )
    is_thin = conn.thin if hasattr(conn, "thin") else True
    cur = conn.cursor()
    version = conn.version

    # 2. Test DBMS_OUTPUT
    cur.callproc("dbms_output.enable")
    cur.execute("BEGIN dbms_output.put_line('Hello from Oracle 26ai PL/SQL!'); END;")
    line_var = cur.var(str)
    status_var = cur.var(int)
    cur.callproc("dbms_output.get_line", [line_var, status_var])
    output_line = line_var.getvalue()
    output_status = status_var.getvalue()

    # 3. Test SET TRANSACTION READ ONLY prevents DML
    cur.execute("CREATE TABLE probe_dml_ro (id NUMBER)")
    conn.commit()

    cur.execute("SET TRANSACTION READ ONLY")
    read_only_error = None
    try:
        cur.execute("INSERT INTO probe_dml_ro VALUES (1)")
    except oracledb.DatabaseError as exc:
        read_only_error = str(exc)
    conn.rollback()

    cur.execute("DROP TABLE probe_dml_ro")
    conn.commit()

    # 4. Test DBMS_SQL.PARSE on DDL executes immediately (D-132 verification)
    c_ddl = cur.callfunc("dbms_sql.open_cursor", int)
    cur.execute(
        "BEGIN "
        "  dbms_sql.parse(:c, 'CREATE TABLE probe_ddl_executed (x NUMBER)', dbms_sql.native); "
        "  dbms_sql.close_cursor(:c); "
        "END;",
        c=c_ddl,
    )
    cur.execute("SELECT table_name FROM user_tables WHERE table_name = 'PROBE_DDL_EXECUTED'")
    ddl_table_created = cur.fetchone() is not None
    if ddl_table_created:
        cur.execute("DROP TABLE probe_ddl_executed")
        conn.commit()

    # 5. Test DBMS_SQL.PARSE on DML validates without executing
    cur.execute("CREATE TABLE probe_dml_parse (val NUMBER)")
    conn.commit()
    c_dml = cur.callfunc("dbms_sql.open_cursor", int)
    cur.execute(
        "BEGIN "
        "  dbms_sql.parse(:c, 'INSERT INTO probe_dml_parse VALUES (42)', dbms_sql.native); "
        "  dbms_sql.close_cursor(:c); "
        "END;",
        c=c_dml,
    )
    cur.execute("SELECT count(*) FROM probe_dml_parse")
    (dml_rows_inserted,) = cur.fetchone()
    cur.execute("DROP TABLE probe_dml_parse")
    conn.commit()

    # 6. Test Implicit Commit on DDL
    cur.execute("CREATE TABLE probe_commit_test (id NUMBER)")
    cur.execute("INSERT INTO probe_commit_test VALUES (100)")
    # Execute DDL
    cur.execute("CREATE TABLE probe_commit_test2 (id NUMBER)")
    # Rollback
    conn.rollback()
    # Check if row 100 survived because DDL committed implicitly!
    cur.execute("SELECT count(*) FROM probe_commit_test")
    (count_after_rollback,) = cur.fetchone()
    # Clean up
    cur.execute("DROP TABLE probe_commit_test")
    cur.execute("DROP TABLE probe_commit_test2")
    conn.commit()

    # 7. sqlglot on PL/SQL block
    sqlglot_parsed = None
    try:
        res = sqlglot.parse("BEGIN NULL; END;", read="oracle")
        sqlglot_parsed = [type(s).__name__ for s in res]
    except Exception as exc:
        sqlglot_parsed = f"failed: {exc}"

    cur.close()
    conn.close()

    return {
        "oracle_version": version,
        "thin_mode": is_thin,
        "dbms_output": {"line": output_line, "status": output_status},
        "read_only_enforced_for_dml": "ORA-01456" in (read_only_error or ""),
        "dbms_sql_parse_executes_ddl": ddl_table_created,
        "dbms_sql_parse_validates_dml_without_executing": dml_rows_inserted == 0,
        "implicit_commit_on_ddl": count_after_rollback == 1,
        "sqlglot_block_behavior": sqlglot_parsed,
    }


if __name__ == "__main__":
    result = run_spike()
    print(json.dumps(result, indent=2))
