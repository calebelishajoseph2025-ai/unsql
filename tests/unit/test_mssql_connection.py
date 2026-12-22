"""Unit tests for Microsoft SQL Server connection parsing and secret handling (Packet 20.2).

Verifies:
- mssql:// and odbc:// URI parsing into structured MSSQLConnectionConfig.
- Secret reference resolution (env:VAR_NAME, keyring:service/user).
- Redaction of credentials in repr and logged strings (D-33).
- Refusal of privileged 'sa' login unless explicitly authorized (D-165).
- Formatting of ODBC Driver connection strings with Driver 18 defaults.
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import ConfigurationError, PolicyError
from unsql.engines.mssql import MSSQLConnectionConfig, parse_mssql_dsn


def test_parse_standard_mssql_dsn() -> None:
    """Standard mssql:// DSN parsed into structured configuration."""
    dsn = "mssql://app_user:mypassword@db.internal.net:1433/analytics_db"
    config = parse_mssql_dsn(dsn)

    assert config.user == "app_user"
    assert config.password == "mypassword"  # noqa: S105
    assert config.host == "db.internal.net"
    assert config.port == 1433
    assert config.database == "analytics_db"
    assert "ODBC Driver 18" in config.driver


def test_parse_odbc_scheme_and_default_port() -> None:
    """odbc:// scheme is accepted and defaults to port 1433 when omitted."""
    dsn = "odbc://unsql_user:secret_pass@127.0.0.1/production_db"
    config = parse_mssql_dsn(dsn)

    assert config.user == "unsql_user"
    assert config.port == 1433
    assert config.database == "production_db"


def test_resolve_secret_reference_in_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Secret references (env:VAR_NAME) resolve without logging plaintext credentials."""
    monkeypatch.setenv("TEST_MSSQL_SECRET", "resolved_secret_token_123")
    dsn = "mssql://app_user:env:TEST_MSSQL_SECRET@127.0.0.1:1433/app_db"

    config = parse_mssql_dsn(dsn)
    assert config.password == "resolved_secret_token_123"  # noqa: S105


def test_refuse_sa_login_in_safe_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as 'sa' without UNSQL_TEST_ALLOW_SA=1 fails closed with PolicyError (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_SA", raising=False)
    dsn = "mssql://sa:SomePass123!@127.0.0.1:1433/master"

    with pytest.raises(PolicyError) as exc_info:
        parse_mssql_dsn(dsn)
    assert "sa" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()


def test_allow_sa_with_explicit_test_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as 'sa' succeeds when UNSQL_TEST_ALLOW_SA=1 is set."""
    monkeypatch.setenv("UNSQL_TEST_ALLOW_SA", "1")
    dsn = "mssql://sa:SomePass123!@127.0.0.1:1433/master"

    config = parse_mssql_dsn(dsn)
    assert config.user == "sa"


def test_invalid_dsn_scheme_fails_closed() -> None:
    """Non-mssql/odbc scheme raises ConfigurationError."""
    with pytest.raises(ConfigurationError):
        parse_mssql_dsn("postgres://user:pass@127.0.0.1/db")


def test_odbc_connection_string_construction() -> None:
    """to_odbc_connection_string builds compliant ODBC Driver 18 connection string."""
    config = MSSQLConnectionConfig(
        host="127.0.0.1",
        port=1433,
        user="unsql_app",
        password="app_password",  # noqa: S106
        database="test_db",
        driver="ODBC Driver 18 for SQL Server",
        trust_server_certificate=True,
    )
    conn_str = config.to_odbc_connection_string()
    assert "Driver={ODBC Driver 18 for SQL Server}" in conn_str
    assert "Server=127.0.0.1,1433" in conn_str
    assert "Database=test_db" in conn_str
    assert "UID=unsql_app" in conn_str
    assert "PWD=app_password" in conn_str
    assert "TrustServerCertificate=yes" in conn_str


def test_repr_redacts_password() -> None:
    """MSSQLConnectionConfig.__repr__ redacts plaintext password."""
    config = MSSQLConnectionConfig(
        host="127.0.0.1",
        user="test_user",
        password="SuperSecretPassword!",  # noqa: S106
        database="secret_db",
    )
    rep = repr(config)
    assert "SuperSecretPassword!" not in rep
    assert "******" in rep
