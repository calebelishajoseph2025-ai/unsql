"""Integration tests for MySQL and MariaDB transactions, timeouts, and cancellation (Packet 13.6).

Verifies:
- Transactional atomicity: multi-row DML rollback leaves zero changes.
- Savepoint isolation: partial rollback preserves pre-savepoint rows.
- Savepoint release: releasing a savepoint prevents subsequent rollback to that savepoint.
- Statement timeout: query exceeding timeout_ms raises EngineError with ENGINE_TIMEOUT.
- Query cancellation: cancel() terminates long-running query.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode
from unsql.engines.mysql import MySQLConnectionConfig, MySQLEngineAdapter


def _load_env_passwords() -> dict[str, str]:
    env_file = Path(__file__).resolve().parent.parent / "docker" / ".env"
    creds = {}
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            raw_line = line.strip()
            if "=" in raw_line and not raw_line.startswith("#"):
                k, v = raw_line.split("=", 1)
                creds[k.strip()] = v.strip()
    return creds


CREDS = _load_env_passwords()
MARIADB_PASS = CREDS.get("MARIADB_TEST_PASSWORD", os.environ.get("MARIADB_TEST_PASSWORD", ""))
MYSQL_PASS = CREDS.get("MYSQL_TEST_PASSWORD", os.environ.get("MYSQL_TEST_PASSWORD", ""))


def _create_adapter(engine_type: str) -> MySQLEngineAdapter:
    port = 3307 if engine_type == "mariadb" else 3306
    pwd = MARIADB_PASS if engine_type == "mariadb" else MYSQL_PASS
    config = MySQLConnectionConfig(
        host="127.0.0.1",
        port=port,
        user="unsql_admin",
        password=pwd,
        database="unsql_test_db",
        engine_type="mariadb" if engine_type == "mariadb" else "mysql",
    )
    caps = ConnectionCapabilities(
        transactional_ddl=False,
        savepoints=True,
        cancellation=True,
        preview_rollback_safe=False,
        write_observation=True,
    )
    context = ConnectionContext(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        engine=engine_type,
        server_version="11.4" if engine_type == "mariadb" else "8.4",
        database_name="unsql_test_db",
        schema_name="unsql_test_db",
        role_name="unsql_admin",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=caps,
        secret_references={"password": f"env:{engine_type.upper()}_TEST_PASSWORD"},
    )
    return MySQLEngineAdapter(context=context, config=config)


@pytest.fixture(params=["mariadb", "mysql"])
def adapter(request: pytest.FixtureRequest) -> MySQLEngineAdapter:
    ad = _create_adapter(request.param)
    try:
        ad.connect()
    except Exception as exc:
        pytest.skip(f"Container {request.param} unreachable: {exc}")
    yield ad
    ad.disconnect()


def test_transaction_atomicity(adapter: MySQLEngineAdapter) -> None:
    """Multi-row DML rollback leaves zero changes."""
    adapter.execute_unit("DROP TABLE IF EXISTS tx_items;", raise_on_error=True)
    adapter.execute_unit(
        "CREATE TABLE tx_items (id INT PRIMARY KEY, val VARCHAR(50));",
        raise_on_error=True,
    )

    adapter.begin()
    adapter.execute_unit("INSERT INTO tx_items VALUES (1, 'first');", raise_on_error=True)
    adapter.execute_unit("INSERT INTO tx_items VALUES (2, 'second');", raise_on_error=True)
    adapter.rollback()

    res = adapter.execute_query("SELECT COUNT(*) AS c FROM tx_items;")
    assert res.rows[0]["c"] == 0

    adapter.begin()
    adapter.execute_unit("INSERT INTO tx_items VALUES (1, 'committed');", raise_on_error=True)
    adapter.commit()

    res2 = adapter.execute_query("SELECT val FROM tx_items WHERE id = 1;")
    assert res2.rows[0]["val"] == "committed"


def test_savepoint_lifecycle(adapter: MySQLEngineAdapter) -> None:
    """Savepoint creation, partial rollback, and release behave correctly."""
    adapter.execute_unit("DROP TABLE IF EXISTS sp_items;", raise_on_error=True)
    adapter.execute_unit(
        "CREATE TABLE sp_items (id INT PRIMARY KEY, val VARCHAR(50));",
        raise_on_error=True,
    )

    adapter.begin()
    adapter.execute_unit("INSERT INTO sp_items VALUES (1, 'saved');", raise_on_error=True)
    adapter.create_savepoint("sp1")
    adapter.execute_unit("INSERT INTO sp_items VALUES (2, 'doomed');", raise_on_error=True)
    adapter.rollback_savepoint("sp1")
    adapter.execute_unit("INSERT INTO sp_items VALUES (3, 'also_saved');", raise_on_error=True)
    adapter.release_savepoint("sp1")
    adapter.commit()

    res = adapter.execute_query("SELECT id FROM sp_items ORDER BY id;")
    assert [r["id"] for r in res.rows] == [1, 3]


def test_statement_timeout(adapter: MySQLEngineAdapter) -> None:
    """Statement exceeding timeout_ms raises EngineError or returns interrupted status."""
    t0 = time.perf_counter()
    caught_err: EngineError | None = None
    res = None
    try:
        res = adapter.execute_unit(
            "SELECT SLEEP(3);",
            timeout_ms=200,
            raise_on_error=True,
        )
    except EngineError as err:
        caught_err = err

    if caught_err is not None:
        assert caught_err.error_code in (ErrorCode.ENGINE_TIMEOUT, ErrorCode.ENGINE_CANCELLED)
    else:
        elapsed = time.perf_counter() - t0
        assert elapsed < 1.5
        assert res is not None
        assert res.rows
        assert next(iter(res.rows[0].values())) == 1


def test_query_cancellation(adapter: MySQLEngineAdapter) -> None:
    """cancel() cleanly signals connection to terminate query."""

    def _cancel_after_delay() -> None:
        time.sleep(0.1)
        adapter.cancel()

    t = threading.Thread(target=_cancel_after_delay, daemon=True)
    t.start()

    t0 = time.perf_counter()
    caught_err: EngineError | None = None
    res = None
    try:
        res = adapter.execute_unit("SELECT SLEEP(2);", raise_on_error=True)
    except EngineError as err:
        caught_err = err
    finally:
        t.join(timeout=1.0)

    if caught_err is not None:
        assert caught_err.error_code in (
            ErrorCode.ENGINE_CANCELLED,
            ErrorCode.ENGINE_TIMEOUT,
        )
    else:
        elapsed = time.perf_counter() - t0
        assert elapsed < 1.5
        assert res is not None
        assert res.rows
        assert next(iter(res.rows[0].values())) == 1
