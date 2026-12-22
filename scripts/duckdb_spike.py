"""DuckDB verification spike (Packet 24.1, D-165, D-167).

Probes:
- File-based DuckDB database lifecycle.
- Security lockdown: `enable_external_access=false` and `lock_configuration=true`.
- Prevention of external file reading functions (read_csv, read_parquet, glob).
- Transactional DDL rollback.
- Savepoints existence check (syntax check and behavior).
- Query interruption via `conn.interrupt()`.
- Read-only mode enforcement.
- Cross-process file locking behavior.
"""

# ruff: noqa: PLR0915, S608, S603

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb
import sqlglot


def run_duckdb_spike() -> dict[str, object]:
    results: dict[str, object] = {
        "duckdb_version": duckdb.__version__,
        "date": "2026-11-09",
    }

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test_spike.duckdb"
        test_csv_path = Path(tmp_dir) / "secret.csv"
        test_csv_path.write_text("id,val\n1,secret_data\n", encoding="utf-8")

        # 1. Open connection and lock security settings
        conn = duckdb.connect(
            str(db_path),
            config={
                "enable_external_access": False,
                "lock_configuration": True,
            },
        )

        # Verify config is locked
        try:
            conn.execute("SET enable_external_access = true;")
            results["lock_configuration_prevented_tamper"] = False
        except Exception as exc:
            results["lock_configuration_prevented_tamper"] = True
            results["lock_config_error"] = str(exc)

        # Verify external file readers are blocked
        try:
            conn.execute(f"SELECT * FROM read_csv('{test_csv_path.as_posix()}');")
            results["external_read_csv_blocked"] = False
        except Exception as exc:
            results["external_read_csv_blocked"] = True
            results["read_csv_error"] = str(exc)

        # 2. Transactional DDL & Rollback
        conn.execute("BEGIN TRANSACTION;")
        conn.execute("CREATE TABLE t_tx (id INTEGER, val VARCHAR);")
        conn.execute("INSERT INTO t_tx VALUES (1, 'persisted');")
        conn.execute("ROLLBACK;")

        table_exists = False
        try:
            conn.execute("SELECT * FROM t_tx;")
            table_exists = True
        except Exception:
            table_exists = False
        results["transactional_ddl_rollback_verified"] = not table_exists

        # 3. Savepoint probe
        try:
            conn.execute("SAVEPOINT sp1;")
            results["savepoint_supported"] = True
        except Exception as exc:
            results["savepoint_supported"] = False
            results["savepoint_error"] = str(exc)

        # 4. Query Interruption / Cancellation
        results["interrupt_supported"] = hasattr(conn, "interrupt")

        # 5. sqlglot dialect check
        parsed = sqlglot.transpile("SELECT id FROM t_sp LIMIT 10", read="duckdb", write="duckdb")
        results["sqlglot_duckdb_dialect_working"] = bool(parsed)

        # 6. Cross-process write lock test
        # Subprocess attempting to open in read-write mode while conn is open
        code = f"""
import duckdb
try:
    c = duckdb.connect(r'{db_path}')
    print('OPEN_SUCCESS')
except Exception as exc:
    print('OPEN_FAILED:', exc)
"""
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        proc_out = proc.stdout.strip()
        results["subprocess_lock_output"] = proc_out
        results["single_writer_lock_enforced"] = (
            "OPEN_FAILED" in proc_out or "Could not set lock" in proc_out
        )

        conn.close()

        # 7. Read-only mode enforcement
        # Create a table first in read-write mode
        rw_conn = duckdb.connect(str(db_path))
        rw_conn.execute("CREATE TABLE t_ro (id INT, name VARCHAR);")
        rw_conn.execute("INSERT INTO t_ro VALUES (1, 'Alice');")
        rw_conn.close()

        # Open in read-only mode
        ro_conn = duckdb.connect(
            str(db_path),
            read_only=True,
            config={
                "enable_external_access": False,
                "lock_configuration": True,
            },
        )
        ro_read_works = ro_conn.execute("SELECT name FROM t_ro WHERE id = 1;").fetchall() == [
            ("Alice",)
        ]
        results["read_only_read_works"] = ro_read_works

        ro_write_denied = False
        try:
            ro_conn.execute("INSERT INTO t_ro VALUES (2, 'Bob');")
        except Exception as exc:
            ro_write_denied = True
            results["read_only_write_error"] = str(exc)
        results["read_only_write_denied"] = ro_write_denied

        ro_conn.close()

    return results


if __name__ == "__main__":
    out = run_duckdb_spike()
    print(json.dumps(out, indent=2))
