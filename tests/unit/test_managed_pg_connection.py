"""Unit tests for Managed PostgreSQL connection parsing and validation (Packet 23.4, D-165)."""

from __future__ import annotations

import pytest

from unsql.domain.errors import ConfigurationError, ErrorCode, PolicyError
from unsql.engines.postgres import ManagedPostgresConnectionConfig, parse_managed_pg_dsn


def test_parse_valid_managed_pg_dsn() -> None:
    """Valid managed PostgreSQL DSN parses correctly with expected parameters."""
    dsn = "postgresql://unsql_app:Secret123!@ep-demo.us-east-2.aws.neon.tech:5432/unsql_test_db?sslmode=require"
    config = parse_managed_pg_dsn(dsn)

    assert config.host == "ep-demo.us-east-2.aws.neon.tech"
    assert config.port == 5432
    assert config.user == "unsql_app"
    assert config.password == "Secret123!"  # noqa: S105
    assert config.database == "unsql_test_db"
    assert config.sslmode == "require"


def test_password_redaction_in_repr() -> None:
    """Connection config masks password in __repr__ output."""
    config = ManagedPostgresConnectionConfig(
        host="ep-demo.neon.tech",
        port=5432,
        user="unsql_app",
        password="VerySecretPassword!",  # noqa: S106
        database="unsql_test_db",
    )
    repr_str = repr(config)
    assert "VerySecretPassword!" not in repr_str
    assert "******" in repr_str


def test_resolve_secret_reference_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Secret references in password (env:) resolve dynamically."""
    monkeypatch.setenv("MANAGED_PG_SECRET", "resolved_db_token_xyz")
    dsn = "postgresql://unsql_app:env:MANAGED_PG_SECRET@ep-demo.neon.tech:5432/unsql_test_db?sslmode=require"

    config = parse_managed_pg_dsn(dsn)
    assert config.password == "resolved_db_token_xyz"  # noqa: S105


def test_refuse_unencrypted_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Managed PostgreSQL requires TLS; sslmode=disable or allow is refused per D-165."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_UNENCRYPTED", raising=False)

    for bad_mode in ("disable", "allow"):
        dsn = f"postgresql://unsql_app:Secret123!@ep-demo.neon.tech:5432/unsql_test_db?sslmode={bad_mode}"
        with pytest.raises(PolicyError) as exc_info:
            parse_managed_pg_dsn(dsn)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "requires encrypted connection" in exc_info.value.message


def test_refuse_superuser_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as superuser (postgres, root, superuser) is refused per D-165."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_SUPERUSER", raising=False)

    for super_user in ("postgres", "root", "superuser"):
        dsn = f"postgresql://{super_user}:Secret123!@ep-demo.neon.tech:5432/unsql_test_db?sslmode=require"
        with pytest.raises(PolicyError) as exc_info:
            parse_managed_pg_dsn(dsn)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "Refused superuser role" in exc_info.value.message


def test_refuse_non_test_or_production_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting to default or production database is refused per D-165."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_NON_TEST_DB", raising=False)

    for prod_db in ("postgres", "template1", "prod", "production", "live"):
        dsn = f"postgresql://unsql_app:Secret123!@ep-demo.neon.tech:5432/{prod_db}?sslmode=require"
        with pytest.raises(PolicyError) as exc_info:
            parse_managed_pg_dsn(dsn)
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "Refused non-test or production database target" in exc_info.value.message


def test_invalid_scheme_raises_configuration_error() -> None:
    """Non-PostgreSQL URL schemes raise ConfigurationError."""
    with pytest.raises(ConfigurationError) as exc_info:
        parse_managed_pg_dsn("mysql://unsql_app:pass@ep-demo.neon.tech:5432/unsql_test_db")
    assert exc_info.value.error_code == ErrorCode.CONFIG_INVALID


def test_to_connection_context_generation() -> None:
    """to_connection_context converts config into valid ConnectionContext contract."""
    dsn = "postgresql://unsql_app:Secret123!@ep-demo.neon.tech:5432/unsql_test_db?sslmode=require"
    config = parse_managed_pg_dsn(dsn)
    ctx = config.to_connection_context()

    assert ctx.engine == "postgres"
    assert ctx.schema_name == "public"
    assert ctx.role_name == "unsql_app"
    assert ctx.capabilities.transactional_ddl is True
    assert ctx.capabilities.savepoints is True
    assert ctx.capabilities.preview_rollback_safe is True
