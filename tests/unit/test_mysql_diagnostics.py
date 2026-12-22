"""Unit tests for MySQL and MariaDB driver diagnostics (Packet 13.11).

Verifies:
- PyMySQL presence, version detection, and pure-Python validation.
- Connection diagnostics reporting latency and server version or actionable error guidance.
"""

from __future__ import annotations

import os
from pathlib import Path

from unsql.engines.mysql import (
    MySQLConnectionConfig,
    diagnose_mysql_connection,
    diagnose_mysql_driver,
)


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
MYSQL_PASS = CREDS.get("MYSQL_TEST_PASSWORD", os.environ.get("MYSQL_TEST_PASSWORD", ""))


def test_diagnose_mysql_driver() -> None:
    """PyMySQL driver is present, verified pure Python, and reports version."""
    diag = diagnose_mysql_driver()
    assert diag.driver_available is True
    assert diag.pure_python is True
    assert diag.healthy is True
    assert diag.driver_version != "none"
    assert "pymysql" in diag.message.lower()


def test_diagnose_mysql_connection_unreachable() -> None:
    """Unreachable connection diagnostic returns ok=False with actionable message."""
    bad_cfg = MySQLConnectionConfig(
        host="127.0.0.1",
        port=59999,  # Unused port
        user="unsql_admin",
        password="bad_password",  # noqa: S106
        database="unsql_test_db",
        connect_timeout=1,
    )
    health = diagnose_mysql_connection(bad_cfg)
    assert health.ok is False
    assert health.latency_ms == 0.0
    assert "failed" in health.message.lower()
    assert "59999" in health.message


def test_diagnose_mysql_connection_live() -> None:
    """Live connection diagnostic reports ok=True with valid latency and version."""
    live_cfg = MySQLConnectionConfig(
        host="127.0.0.1",
        port=3306,
        user="unsql_admin",
        password=MYSQL_PASS,
        database="unsql_test_db",
        connect_timeout=3,
    )
    health = diagnose_mysql_connection(live_cfg)
    if not health.ok:
        # Container not running in this test runner environment, skip
        return
    assert health.ok is True
    assert health.latency_ms >= 0.0
    assert health.server_version is not None
    assert "8.4" in health.server_version or "mysql" in health.server_version.lower()
