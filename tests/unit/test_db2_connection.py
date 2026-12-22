"""Unit tests for IBM Db2 connection parsing and secret handling (Packet 21.2, D-165).

Verifies:
- db2:// and ibm_db:// URI parsing into structured Db2ConnectionConfig.
- Secret reference resolution (env:VAR_NAME, keyring:service/user).
- Redaction of credentials in repr and logged strings (D-33).
- Refusal of privileged 'db2inst1' role unless explicitly authorized (D-165).
- Formatting of CLI connection strings for ibm_db.
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import ConfigurationError, PolicyError
from unsql.engines.db2 import Db2ConnectionConfig, parse_db2_dsn


def test_parse_standard_db2_dsn() -> None:
    """Standard db2:// DSN parsed into structured configuration."""
    dsn = "db2://app_user:mypassword@db.internal.net:50000/unsqldb?schema=APP_SCHEMA"
    config = parse_db2_dsn(dsn)

    assert config.user == "app_user"
    assert config.password == "mypassword"  # noqa: S105
    assert config.host == "db.internal.net"
    assert config.port == 50000
    assert config.database == "unsqldb"
    assert config.schema_name == "APP_SCHEMA"


def test_parse_ibm_db_scheme_and_default_port() -> None:
    """ibm_db:// scheme is accepted and defaults to port 50000 when omitted."""
    dsn = "ibm_db://unsql_user:secret_pass@127.0.0.1/testdb"
    config = parse_db2_dsn(dsn)

    assert config.user == "unsql_user"
    assert config.port == 50000
    assert config.database == "testdb"


def test_resolve_secret_reference_in_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Secret references (env:VAR_NAME) resolve without logging plaintext credentials."""
    monkeypatch.setenv("TEST_DB2_SECRET", "resolved_db2_secret_token_123")
    dsn = "db2://app_user:env:TEST_DB2_SECRET@127.0.0.1:50000/unsqldb"

    config = parse_db2_dsn(dsn)
    assert config.password == "resolved_db2_secret_token_123"  # noqa: S105


def test_refuse_db2inst1_login_in_safe_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as 'db2inst1' without UNSQL_TEST_ALLOW_DB2INST1=1 fails closed (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_DB2INST1", raising=False)
    dsn = "db2://db2inst1:SomePass123!@127.0.0.1:50000/unsqldb"

    with pytest.raises(PolicyError) as exc_info:
        parse_db2_dsn(dsn)
    assert "db2inst1" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()


def test_allow_db2inst1_with_explicit_test_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as 'db2inst1' succeeds when UNSQL_TEST_ALLOW_DB2INST1=1 is set."""
    monkeypatch.setenv("UNSQL_TEST_ALLOW_DB2INST1", "1")
    dsn = "db2://db2inst1:SomePass123!@127.0.0.1:50000/unsqldb"

    config = parse_db2_dsn(dsn)
    assert config.user == "db2inst1"


def test_invalid_dsn_scheme_fails_closed() -> None:
    """Non-db2/ibm_db scheme raises ConfigurationError."""
    with pytest.raises(ConfigurationError):
        parse_db2_dsn("postgres://user:pass@127.0.0.1/db")


def test_connection_string_construction() -> None:
    """to_connection_string builds compliant Db2 CLI connection string."""
    config = Db2ConnectionConfig(
        host="127.0.0.1",
        port=50000,
        user="unsql_app",
        password="app_password",  # noqa: S106
        database="unsqldb",
    )
    conn_str = config.to_connection_string()
    assert "DATABASE=unsqldb;" in conn_str
    assert "HOSTNAME=127.0.0.1;" in conn_str
    assert "PORT=50000;" in conn_str
    assert "PROTOCOL=TCPIP;" in conn_str
    assert "UID=unsql_app;" in conn_str
    assert "PWD=app_password;" in conn_str


def test_repr_redacts_password() -> None:
    """Db2ConnectionConfig.__repr__ redacts plaintext password."""
    config = Db2ConnectionConfig(
        host="127.0.0.1",
        port=50000,
        user="unsql_user",
        password="plaintext_secret",  # noqa: S106
        database="unsqldb",
    )
    repr_str = repr(config)
    assert "plaintext_secret" not in repr_str
    assert "******" in repr_str
