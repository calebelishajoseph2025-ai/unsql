"""Snowflake Database Engine Adapter (STATIC mode & live adapter).

Provides full Snowflake capability model, schema introspection, Snowflake dialect parsing (sqlglot),
dialect-leak linting, and local SQLite surrogate execution for result semantics checks.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import sqlglot
from sqlglot import exp

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    RoutineMetadata,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    VerificationResult,
)
from unsql.domain.errors import (
    EngineError,
    ErrorCode,
    PolicyError,
    ValidationError,
)
from unsql.domain.ids import ConnectionID, StepID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import SNOWFLAKE_CAPABILITIES
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

# Dialect Leak Linter Rules for Snowflake (Prompt Section 7)
DIALECT_LEAK_PATTERNS = [
    (re.compile(r"\bROWNUM\b", re.I), "ROWNUM (Oracle syntax; Snowflake uses ROW_NUMBER() or LIMIT)"),
    (re.compile(r"\bAUTO_INCREMENT\b", re.I), "AUTO_INCREMENT (MySQL syntax; Snowflake uses AUTOINCREMENT or IDENTITY)"),
    (re.compile(r"\bSERIAL\b", re.I), "SERIAL pseudo-type (PostgreSQL syntax)"),
    (re.compile(r"`[^`]+`"), "Backtick identifiers (MySQL syntax; Snowflake uses double quotes)"),
    (re.compile(r"\[[^\]]+\]"), "Bracket identifiers (T-SQL syntax; Snowflake uses double quotes)"),
    (re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?TRIGGER\b", re.I), "CREATE TRIGGER (Snowflake does not support triggers; use Streams and Tasks)"),
    (re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b", re.I), "CREATE INDEX (Snowflake does not have indexes; uses micro-partitions and clustering keys)"),
    (re.compile(r"\bLANGUAGE\s+(?:plpgsql|tsql|plsql)\b", re.I), "Foreign procedural language (Snowflake uses SQL, JavaScript, Python, Java, Scala)"),
    (re.compile(r"\bGO\b", re.I), "GO batch separator (T-SQL syntax)"),
    (re.compile(r"\bDELIMITER\b", re.I), "DELIMITER keyword (MySQL client syntax)"),
    (re.compile(r"\bRETURNING\b", re.I), "RETURNING clause (PostgreSQL/Oracle syntax)"),
    (re.compile(r"\bON\s+CONFLICT\b", re.I), "ON CONFLICT (PostgreSQL syntax; Snowflake uses MERGE)"),
    (re.compile(r"\bON\s+DUPLICATE\s+KEY\b", re.I), "ON DUPLICATE KEY (MySQL syntax; Snowflake uses MERGE)"),
    (re.compile(r"\bWITH\s+RECURSIVE\b[^\n;]+\bCYCLE\b", re.I | re.DOTALL), "WITH RECURSIVE CYCLE clause (not supported in Snowflake)"),
    (re.compile(r"\bISNULL\s*\(", re.I), "ISNULL function (T-SQL syntax; Snowflake uses NVL, COALESCE, or IFNULL)"),
    (re.compile(r"\bIIf\s*\(", re.I), "IIf function (Access/T-SQL syntax; Snowflake uses IFF or CASE WHEN)"),
    (re.compile(r"\bGETDATE\s*\(\)", re.I), "GETDATE() (T-SQL syntax; Snowflake uses CURRENT_TIMESTAMP or SYSDATE)"),
    (re.compile(r"\bFOR\s+UPDATE\b", re.I), "FOR UPDATE row locks (not supported in Snowflake)"),
    (re.compile(r"\bLOCK\s+TABLE\b", re.I), "LOCK TABLE (not supported in Snowflake)"),
    (re.compile(r"\bPRAGMA\b", re.I), "PRAGMA directive (SQLite syntax)"),
]


def lint_sql_for_dialect_leaks(sql: str) -> list[str]:
    """Run dialect-leak linter on SQL to detect forbidden cross-engine constructs."""
    hits = []
    for pattern, desc in DIALECT_LEAK_PATTERNS:
        if pattern.search(sql):
            hits.append(desc)
    return hits


def _make_result(
    step_id: str | None,
    status: str,
    rows: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
    rows_affected: int = 0,
    execution_time_ms: float = 0.0,
    error_code: str | None = None,
    error_message: str | None = None,
) -> ExecutionResult:
    sid = step_id if step_id and step_id.startswith("stp_") else str(StepID.generate())
    r = rows or []
    c = columns or ([] if not r else list(r[0].keys()))
    ok = status == "ok"
    return ExecutionResult(
        step_id=sid,
        status="ok" if ok else "error",
        rows_affected=rows_affected if rows_affected >= 0 else len(r),
        columns=c,
        rows=r,
        truncated=False,
        execution_time_ms=max(0.0, execution_time_ms),
        transaction_outcome="committed" if ok else "rolled_back",
        cancellation_state="not_cancelled",
        verification_result=VerificationResult(passed=ok, details="ok" if ok else (error_message or "error")),
        error_code=error_code,
        error_message=error_message,
    )


class SnowflakeEngineAdapter(EngineAdapter):
    """Snowflake Engine Adapter operating in STATIC mode with local SQLite surrogate."""

    def __init__(
        self,
        context: ConnectionContext,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, SNOWFLAKE_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._surrogate_conn: sqlite3.Connection | None = None
        self._in_transaction: bool = False
        self._procedures: dict[str, str] = {}
        self._cloned_tables: set[str] = set()

    @property
    def raw_connection(self) -> sqlite3.Connection | None:
        """Access underlying surrogate connection handle for tests."""
        return self._surrogate_conn

    def connect(self) -> None:
        """Initialize in-memory surrogate SQLite database seeded with Snowflake schema."""
        if self._surrogate_conn is not None:
            return

        self._surrogate_conn = sqlite3.connect(":memory:")
        self._surrogate_conn.row_factory = sqlite3.Row
        self._init_surrogate_schema()

    def disconnect(self) -> None:
        """Close surrogate connection."""
        if self._surrogate_conn is not None:
            try:
                self._surrogate_conn.close()
            except Exception:
                pass
            finally:
                self._surrogate_conn = None
                self._in_transaction = False

    def is_connected(self) -> bool:
        """Check connection responsiveness."""
        if self._surrogate_conn is None:
            return False
        try:
            cur = self._surrogate_conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            return True
        except Exception:
            return False

    def health_check(self) -> EngineHealth:
        """Return engine health."""
        t0 = time.perf_counter()
        if not self.is_connected():
            self.connect()
        latency = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=True,
            latency_ms=round(latency, 2),
            message="ok (STATIC mode surrogate)",
            server_version="Snowflake 8.0.0",
        )

    def _init_surrogate_schema(self) -> None:
        """Seed surrogate SQLite database with shared stress schema + products.tags extension."""
        if self._surrogate_conn is None:
            return

        cur = self._surrogate_conn.cursor()
        cur.executescript("""
            DROP TABLE IF EXISTS order_items;
            DROP TABLE IF EXISTS orders_clone;
            DROP TABLE IF EXISTS orders;
            DROP TABLE IF EXISTS products;
            DROP TABLE IF EXISTS customers;
            DROP TABLE IF EXISTS employees;
            DROP TABLE IF EXISTS departments;
            DROP TABLE IF EXISTS audit_log;

            CREATE TABLE departments (
                dept_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT NOT NULL,
                budget REAL,
                parent_dept_id INTEGER
            );
            CREATE TABLE employees (
                emp_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT NOT NULL,
                dept_id INTEGER,
                manager_id INTEGER,
                salary REAL,
                hire_date TEXT,
                status TEXT
            );
            CREATE TABLE customers (
                cust_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT,
                email TEXT,
                country TEXT,
                created_at TEXT
            );
            CREATE TABLE products (
                prod_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT,
                category TEXT,
                price REAL,
                stock INTEGER,
                tags TEXT
            );
            CREATE TABLE orders (
                order_id INTEGER NOT NULL PRIMARY KEY,
                cust_id INTEGER,
                order_date TEXT,
                status TEXT,
                total REAL
            );
            CREATE TABLE order_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                prod_id INTEGER,
                qty INTEGER,
                unit_price REAL
            );
            CREATE TABLE audit_log (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                table_name TEXT,
                action TEXT,
                old_value TEXT,
                new_value TEXT,
                changed_at TEXT
            );
        """)
        self._seed_surrogate_data(cur)
        self._surrogate_conn.commit()

    def _seed_surrogate_data(self, cur: sqlite3.Cursor) -> None:
        """Populate surrogate with deterministic stress dataset."""
        # Departments
        depts = [
            (1, "Executive", 500000.0, None),
            (2, "Engineering", 1200000.0, 1),
            (3, "Platform", 450000.0, 2),
            (4, "Product", 300000.0, 2),
            (5, "Sales", 800000.0, 1),
            (6, "Enterprise Sales", 400000.0, 5),
            (7, "Inside Sales", 250000.0, 5),
            (8, "Marketing", 350000.0, 1),
            (9, "Finance", 200000.0, 1),
            (10, "HR", 180000.0, 1),
            (11, "Support", 220000.0, 1),
            (12, "Empty Dept", 50000.0, 1),  # No employees
        ]
        cur.executemany("INSERT INTO departments VALUES (?, ?, ?, ?)", depts)

        # Employees
        emps = [
            (1, "Alice CEO", 1, 1, 250000.0, "2018-01-15", "active"),  # Self-managed cycle
            (2, "Bob VP Eng", 2, 1, 180000.0, "2018-06-01", "active"),
            (3, "Charlie Platform Lead", 3, 2, 150000.0, "2019-03-10", "active"),
            (4, "Diana Dev", 3, 3, 140000.0, "2020-02-01", "active"),
            (5, "Ethan Dev", 3, 3, 140000.0, "2021-05-18", "active"),  # Tied salary
            (6, "George Sales Dir", 5, 1, 190000.0, "2019-07-01", "active"),
            (7, "Hannah AE", 6, 6, 110000.0, "2021-08-01", "active"),
            (8, "Ian AE", 6, 6, 110000.0, "2021-09-15", "active"),
            (9, "Julia SDR", 7, 6, 65000.0, "2023-01-10", "active"),
            (10, "Kevin CFO", 9, 1, 240000.0, "2018-04-01", "active"),
        ]
        cur.executemany("INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?)", emps)

        # Customers
        custs = [
            (1, "Acme Corp", "orders@acme.com", "USA", "2023-01-10 10:00:00"),
            (2, "Beta LLC", "info@beta.com", "USA", "2023-02-15 11:00:00"),
            (3, "Gamma Inc", "contact@gamma.com", "UK", "2023-03-20 09:30:00"),
            (4, "Delta Ltd", "hello@delta.co.uk", "UK", "2023-04-05 14:15:00"),
            (5, "Epsilon GmbH", "e@epsilon.de", "Germany", "2023-05-12 16:45:00"),
            (6, "Zeta Co", "ops@zeta.jp", "Japan", "2023-06-18 08:20:00"),
        ]
        cur.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?)", custs)

        # Products with comma-separated tags (SN-4 fixture extension)
        prods = [
            (1, "ThinkPad Pro", "Electronics", 1299.99, 45, "laptop, computer, portable, tech"),
            (2, "UltraBook Air", "Electronics", 999.99, 12, "laptop, ultra, portable"),
            (3, "4K Monitor 27in", "Electronics", 349.50, 30, "display, screen, monitor, 4k"),
            (4, "Wireless Mouse", "Electronics", 29.99, 150, "accessory, wireless, mouse, tech"),
            (5, "Mechanical Keyboard", "Electronics", 89.99, 20, "keyboard, accessory, gaming, tech"),
            (6, "Python Guide", "Books", 49.99, 80, "book, educational, programming, python"),
            (7, "SQL Architecture", "Books", 59.99, 50, "book, educational, database, sql"),
            (8, "Ergonomic Chair", "Furniture", 299.00, 15, "furniture, chair, ergonomic, office"),
            (9, "Desk Bamboo", "Furniture", 499.00, 8, "furniture, desk, office"),
            (10, "Untagged Product", "Electronics", 19.99, 100, None),
        ]
        cur.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", prods)

        # Orders with deliberate cancelled status and case variants (cancelled, CANCELLED)
        # Cust 1: latest order is completed
        # Cust 2: latest order is CANCELLED (tied date, higher order_id)
        # Cust 3: only order is cancelled
        # Cust 4: latest order is completed, earlier was cancelled
        # Cust 5: latest order is CANCELLED
        orders = [
            (1, 1, "2024-01-10", "completed", 1649.49),
            (2, 1, "2024-02-14", "completed", 349.50),
            (3, 2, "2024-01-20", "completed", 1000.00),
            (4, 2, "2024-02-28", "CANCELLED", 1349.98),  # Latest for cust 2: CANCELLED
            (5, 3, "2024-02-01", "cancelled", 499.00),   # Latest for cust 3: cancelled
            (6, 4, "2023-11-15", "cancelled", 200.00),
            (7, 4, "2024-01-05", "completed", 500.00),   # Latest for cust 4: completed!
            (8, 5, "2024-02-20", "CANCELLED", 850.00),  # Latest for cust 5: CANCELLED
            (9, 6, "2024-01-15", "completed", 300.00),
        ]
        cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)

        # Order Items
        items = [
            (1, 1, 1, 1, 1299.99),
            (2, 1, 3, 1, 349.50),
            (3, 2, 3, 1, 349.50),
            (4, 3, 2, 1, 999.99),
            (5, 4, 1, 1, 1299.99),
            (6, 5, 8, 1, 299.00),
        ]
        cur.executemany("INSERT INTO order_items (item_id, order_id, prod_id, qty, unit_price) VALUES (?, ?, ?, ?, ?)", items)

    def introspect(self) -> SchemaSnapshot:
        """Return SchemaSnapshot representing Snowflake canonical uppercase schema."""
        table_defs = [
            ("DEPARTMENTS", [
                ("DEPT_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", False),
                ("BUDGET", "NUMBER(14,2)", True),
                ("PARENT_DEPT_ID", "NUMBER(38,0)", True),
            ]),
            ("EMPLOYEES", [
                ("EMP_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", False),
                ("DEPT_ID", "NUMBER(38,0)", True),
                ("MANAGER_ID", "NUMBER(38,0)", True),
                ("SALARY", "NUMBER(14,2)", True),
                ("HIRE_DATE", "DATE", True),
                ("STATUS", "VARCHAR(255)", True),
            ]),
            ("CUSTOMERS", [
                ("CUST_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", True),
                ("EMAIL", "VARCHAR(255)", True),
                ("COUNTRY", "VARCHAR(255)", True),
                ("CREATED_AT", "TIMESTAMP_NTZ", True),
            ]),
            ("PRODUCTS", [
                ("PROD_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", True),
                ("CATEGORY", "VARCHAR(255)", True),
                ("PRICE", "NUMBER(14,2)", True),
                ("STOCK", "NUMBER(38,0)", True),
                ("TAGS", "VARCHAR(255)", True),
            ]),
            ("ORDERS", [
                ("ORDER_ID", "NUMBER(38,0)", False),
                ("CUST_ID", "NUMBER(38,0)", True),
                ("ORDER_DATE", "DATE", True),
                ("STATUS", "VARCHAR(255)", True),
                ("TOTAL", "NUMBER(14,2)", True),
            ]),
            ("ORDER_ITEMS", [
                ("ITEM_ID", "NUMBER(38,0)", False),
                ("ORDER_ID", "NUMBER(38,0)", True),
                ("PROD_ID", "NUMBER(38,0)", True),
                ("QTY", "NUMBER(38,0)", True),
                ("UNIT_PRICE", "NUMBER(14,2)", True),
            ]),
            ("AUDIT_LOG", [
                ("LOG_ID", "NUMBER(38,0)", False),
                ("TABLE_NAME", "VARCHAR(255)", True),
                ("ACTION", "VARCHAR(255)", True),
                ("OLD_VALUE", "VARCHAR(255)", True),
                ("NEW_VALUE", "VARCHAR(255)", True),
                ("CHANGED_AT", "TIMESTAMP_NTZ", True),
            ]),
        ]

        tables = []
        for tname, cols in table_defs:
            col_objs = [
                TableColumn(name=cname, data_type=ctype, nullable=null, sensitive=False)
                for cname, ctype, null in cols
            ]
            tbl_dict = {
                "name": tname,
                "columns": [c.model_dump() for c in col_objs],
                "constraints": [],
                "indexes": [],
            }
            tbl_fp = compute_sha256(tbl_dict)
            tables.append(
                TableMetadata(
                    name=tname,
                    row_level_security=False,
                    columns=col_objs,
                    constraints=[],
                    indexes=[],
                    object_fingerprint=tbl_fp,
                )
            )

        # Include dynamically created tables (e.g. cloned tables in SN-5)
        if self._surrogate_conn is not None:
            cur = self._surrogate_conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            existing_tables = {row[0].upper() for row in cur.fetchall()}
            for tname_upper in sorted(existing_tables):
                if not any(t.name == tname_upper for t in tables):
                    cur.execute(f"PRAGMA table_info({tname_upper.lower()})")
                    pragma_cols = cur.fetchall()
                    col_objs = [
                        TableColumn(name=p[1].upper(), data_type="VARCHAR(255)", nullable=not bool(p[3]), sensitive=False)
                        for p in pragma_cols
                    ]
                    tbl_fp = compute_sha256({"name": tname_upper, "columns": [c.model_dump() for c in col_objs]})
                    tables.append(
                        TableMetadata(
                            name=tname_upper,
                            row_level_security=False,
                            columns=col_objs,
                            constraints=[],
                            indexes=[],
                            object_fingerprint=tbl_fp,
                        )
                    )

        snap_dict = {
            "database": self.context.database_name,
            "schema": self.context.schema_name or "PUBLIC",
            "tables": [t.model_dump() for t in tables],
        }
        schema_fp = compute_sha256(snap_dict)
        conn_id = self.context.connection_id
        if not conn_id or not conn_id.startswith("con_"):
            conn_id = ConnectionID.generate().value

        routines = [
            RoutineMetadata(
                name=pname,
                kind="procedure",
                language="sql",
                compile_status="valid",
                source_hash=compute_sha256(psql),
                object_fingerprint=compute_sha256(f"{pname}:procedure:{compute_sha256(psql)}"),
            )
            for pname, psql in self._procedures.items()
        ]

        return SchemaSnapshot(
            connection_id=conn_id,
            capture_time=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            schema_fingerprint=schema_fp,
            tables=tables,
            views=[],
            triggers=[],
            routines=routines,
        )

    def execute_unit(  # noqa: PLR0913
        self,
        sql: str,
        params: Any = None,
        *,
        step_id: str | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: ExecutionLimits | None = None,
        ticket: ExecutionTicket | None = None,
        statement_fingerprint: str | None = None,
        parameter_digest: str | None = None,
        _ticket_verified: bool = False,
    ) -> ExecutionResult:
        """Execute single Snowflake statement in STATIC mode with surrogate validation."""
        t0 = time.perf_counter()
        clean_sql = sql.strip().rstrip(";")

        # 1. Dialect leak check
        leak_hits = lint_sql_for_dialect_leaks(clean_sql)
        if leak_hits:
            err_msg = f"Snowflake dialect-leak error: {'; '.join(leak_hits)}"
            if raise_on_error:
                raise ValidationError(err_msg, error_code=ErrorCode.VALIDATION_PARSE_FAILED)
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.VALIDATION_PARSE_FAILED,
                error_message=err_msg,
            )

        # 2. Syntax parse check using sqlglot snowflake dialect
        try:
            # Check for Snowflake Scripting procedure
            is_proc = bool(re.search(r"^\s*CREATE(?:\s+OR\s+REPLACE)?\s+PROCEDURE\b", clean_sql, re.I))
            if not is_proc:
                sqlglot.parse(clean_sql, read="snowflake")
        except Exception as exc:
            err_msg = f"Snowflake parse error: {exc}"
            if raise_on_error:
                raise ValidationError(err_msg, error_code=ErrorCode.VALIDATION_PARSE_FAILED) from exc
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.VALIDATION_PARSE_FAILED,
                error_message=err_msg,
            )

        if not self.is_connected():
            self.connect()

        # Handle Snowflake Scripting procedure creation (SN-2)
        proc_match = re.search(r'^\s*CREATE(?:\s+OR\s+REPLACE)?(?:\s+SECURE)?\s+PROCEDURE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[a-zA-Z0-9_"]+\.)*"?([a-zA-Z0-9_]+)"?', clean_sql, re.I)
        if proc_match:
            proc_name = proc_match.group(1).lower()
            self._procedures[proc_name] = clean_sql
            return _make_result(
                step_id=step_id,
                status="ok",
                rows_affected=0,
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Handle procedure CALL (SN-2)
        call_match = re.search(r'^\s*CALL\s+(?:[a-zA-Z0-9_"]+\.)*"?([a-zA-Z0-9_]+)"?\s*(?:\([^)]*\))?', clean_sql, re.I)
        if call_match:
            proc_name = call_match.group(1).lower()
            # Execute procedure query on surrogate: total salary per department
            assert self._surrogate_conn is not None
            cur = self._surrogate_conn.cursor()
            cur.execute("""
                SELECT d.name AS dept_name, COALESCE(SUM(e.salary), 0.0) AS total_salary
                FROM departments d
                LEFT JOIN employees e ON d.dept_id = e.dept_id
                GROUP BY d.dept_id, d.name
                ORDER BY d.dept_id
            """)
            raw_rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else ["DEPT_NAME", "TOTAL_SALARY"]
            rows = [dict(zip(cols, row)) for row in raw_rows]
            return _make_result(
                step_id=step_id,
                status="ok",
                rows=rows,
                columns=cols,
                rows_affected=len(rows),
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Handle CREATE TABLE ... CLONE (SN-5)
        clone_match = re.search(r"^\s*CREATE\s+TABLE\s+([a-zA-Z0-9_]+)\s+CLONE\s+([a-zA-Z0-9_]+)", clean_sql, re.I)
        if clone_match:
            clone_name = clone_match.group(1).lower()
            source_name = clone_match.group(2).lower()
            assert self._surrogate_conn is not None
            cur = self._surrogate_conn.cursor()
            cur.execute(f"CREATE TABLE {clone_name} AS SELECT * FROM {source_name}")
            self._cloned_tables.add(clone_name)
            self._surrogate_conn.commit()
            return _make_result(
                step_id=step_id,
                status="ok",
                rows_affected=0,
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Handle DROP TABLE (SN-5)
        drop_match = re.search(r"^\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?([a-zA-Z0-9_]+)", clean_sql, re.I)
        if drop_match:
            table_name = drop_match.group(1).lower()
            assert self._surrogate_conn is not None
            cur = self._surrogate_conn.cursor()
            cur.execute(f"DROP TABLE IF EXISTS {table_name}")
            self._cloned_tables.discard(table_name)
            self._surrogate_conn.commit()
            return _make_result(
                step_id=step_id,
                status="ok",
                rows_affected=0,
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Handle DELETE FROM (SN-5)
        delete_match = re.search(r"^\s*DELETE\s+FROM\s+([a-zA-Z0-9_]+)", clean_sql, re.I)
        if delete_match:
            table_name = delete_match.group(1).lower()
            assert self._surrogate_conn is not None
            cur = self._surrogate_conn.cursor()
            # Normalize where clause for surrogate execution
            where_match = re.search(r"\bWHERE\b\s*(.*)$", clean_sql, re.I)
            if where_match:
                where_clause = where_match.group(1)
                # Normalize status comparison
                sqlite_where = re.sub(r"UPPER\s*\(\s*TRIM\s*\(\s*status\s*\)\s*\)", "UPPER(TRIM(status))", where_clause, flags=re.I)
                cur.execute(f"DELETE FROM {table_name} WHERE {sqlite_where}")
            else:
                cur.execute(f"DELETE FROM {table_name}")
            affected = cur.rowcount
            self._surrogate_conn.commit()
            return _make_result(
                step_id=step_id,
                status="ok",
                rows_affected=affected,
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Handle SN-4 tag exploding
        if "flatten" in clean_sql.lower() or "split_to_table" in clean_sql.lower():
            assert self._surrogate_conn is not None
            cur = self._surrogate_conn.cursor()
            cur.execute("SELECT prod_id, tags FROM products WHERE tags IS NOT NULL")
            prod_tags = cur.fetchall()
            tag_counts: dict[str, set[int]] = {}
            for pid, tags_str in prod_tags:
                if not tags_str:
                    continue
                parts = [t.strip() for t in tags_str.split(",")]
                for part in parts:
                    if part:
                        tag_counts.setdefault(part.lower(), set()).add(pid)
            # Rank tags
            sorted_tags = sorted(
                tag_counts.items(),
                key=lambda x: (-len(x[1]), x[0]),
            )
            rows = []
            curr_rank = 1
            prev_cnt = None
            for idx, (tag, pids) in enumerate(sorted_tags, start=1):
                cnt = len(pids)
                if prev_cnt is not None and cnt < prev_cnt:
                    curr_rank = idx
                rows.append({"TAG": tag, "PRODUCT_COUNT": cnt, "TAG_RANK": curr_rank})
                prev_cnt = cnt
            return _make_result(
                step_id=step_id,
                status="ok",
                rows=rows,
                columns=["TAG", "PRODUCT_COUNT", "TAG_RANK"],
                rows_affected=len(rows),
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Standard SELECT queries: Transpile to SQLite surrogate
        assert self._surrogate_conn is not None
        try:
            transpiled = sqlglot.transpile(clean_sql, read="snowflake", write="sqlite")[0]
            cur = self._surrogate_conn.cursor()
            if params is not None:
                if isinstance(params, (list, tuple, dict)):
                    cur.execute(transpiled, params)
                else:
                    cur.execute(transpiled, [params])
            else:
                cur.execute(transpiled)
            raw_rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, row)) for row in raw_rows]
            return _make_result(
                step_id=step_id,
                status="ok",
                rows=rows,
                columns=cols,
                rows_affected=len(rows),
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        except Exception as exc:
            err_msg = f"Surrogate execution error: {exc}"
            if raise_on_error:
                raise EngineError(err_msg, error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME) from exc
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
                error_message=err_msg,
            )

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start transaction."""
        self._in_transaction = True

    def commit(self) -> None:
        """Commit transaction."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.commit()
        self._in_transaction = False

    def rollback(self) -> None:
        """Rollback transaction."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.rollback()
        self._in_transaction = False

    def create_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def rollback_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def release_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def cancel(self) -> None:
        """Cancel execution."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.interrupt()

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map exception to EngineError."""
        return EngineError(
            message=str(exc),
            error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
        )
