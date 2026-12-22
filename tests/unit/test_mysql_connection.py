"""Unit tests for MySQL & MariaDB Connection and Secret Contract (Packet 13.1).

Enforces D-104, D-165:
- DSN parsing for mysql:// and mariadb://.
- Secret reference resolution (env, keyring) without leaking secrets.
- Default ports (3306).
- Refusal of privileged 'root' user in production contexts.
"""

from __future__ import annotations

import pytest

from unsql.domain.errors import ConfigurationError, PolicyError
from unsql.engines.mysql import (
    parse_mysql_dsn,
)


def test_parse_standard_mysql_dsn() -> None:
    """Parse standard MySQL DSN with host, port, user, pass, database."""
    dsn = "mysql://test_user:mypassword@db.internal.net:3308/analytics_db"
    config = parse_mysql_dsn(dsn)

    assert config.engine_type == "mysql"
    assert config.user == "test_user"
    assert config.password == "mypassword"  # noqa: S105
    assert config.host == "db.internal.net"
    assert config.port == 3308
    assert config.database == "analytics_db"
    assert config.charset == "utf8mb4"


def test_parse_mariadb_scheme_and_default_port() -> None:
    """mariadb:// scheme is recognized and defaults to port 3306 when omitted."""
    dsn = "mariadb://app_user:secret@127.0.0.1/production"
    config = parse_mysql_dsn(dsn)

    assert config.engine_type == "mariadb"
    assert config.user == "app_user"
    assert config.host == "127.0.0.1"
    assert config.port == 3306
    assert config.database == "production"


def test_resolve_secret_reference_in_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Secret references (env:VAR_NAME) are resolved without storing plaintext in config string."""
    monkeypatch.setenv("TEST_MYSQL_PASS", "resolved_secret_pass_123")
    dsn = "mysql://app_user:env:TEST_MYSQL_PASS@127.0.0.1:3306/app_db"

    config = parse_mysql_dsn(dsn)
    assert config.password == "resolved_secret_pass_123"  # noqa: S105


def test_refuse_root_user_in_safe_mode() -> None:
    """Refuse connections as root to protect host systems (D-165)."""
    dsn = "mysql://root:password@127.0.0.1:3306/test_db"

    with pytest.raises(PolicyError) as exc_info:
        parse_mysql_dsn(dsn, allow_root=False)

    assert "privileged role 'root'" in str(exc_info.value).lower()


def test_allow_root_when_explicitly_flagged_for_test() -> None:
    """Root user permitted when allow_root=True (for isolated container harnesses)."""
    dsn = "mysql://root:secret@127.0.0.1:3306/test_db"
    config = parse_mysql_dsn(dsn, allow_root=True)
    assert config.user == "root"


def test_invalid_scheme_raises_configuration_error() -> None:
    """Non-mysql/mariadb schemes raise ConfigurationError."""
    dsn = "postgres://usr:pwd@localhost/db"
    with pytest.raises(ConfigurationError):
        parse_mysql_dsn(dsn)
