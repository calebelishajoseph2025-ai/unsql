"""Integration and policy tests for function pinning (Packet 17.9, D-124).

Verifies:
1. /trust-function requires explicit approval (D-124).
2. Oracle functions are never pinned in the first release (D-133, D-124).
3. Pinned function metadata persists strictly in user-global config.
4. Pinned function inside SELECT classifies as Read (D-110, D-124).
5. Function loses pin immediately when live source hash changes (D-124).
6. Project-level config (unsql.toml) cannot pin functions (D-124).
7. Unpinning removes pin from user-global config.
8. Unresolved function calls remain unknown (denied).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_postgres_adapter import create_postgres_context
from unsql.config.loader import load_config, trust_project
from unsql.domain.contracts import RoutineMetadata, SchemaSnapshot
from unsql.domain.errors import PolicyError
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.policy.broker import ApprovalResponse
from unsql.policy.trust_function import TrustFunctionManager
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement

_VALID_CONN_ID = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV"
_VALID_FP = "1" * 64


class DummyOracleAdapter:
    """Minimal adapter mock simulating Oracle engine context."""

    dialect = "oracle"


def make_snapshot(routines: list[RoutineMetadata]) -> SchemaSnapshot:
    return SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=routines,
        sequences=[],
        types=[],
        materialized_views=[],
    )


def test_pin_function_requires_approval(tmp_path: Path) -> None:
    """Test 1: Pinning a function requires explicit approval event (D-124)."""
    user_cfg = tmp_path / "user_config.toml"
    mgr = TrustFunctionManager(user_config_path=user_cfg)

    snapshot = make_snapshot(
        routines=[
            RoutineMetadata(
                name="calc_tax",
                kind="function",
                language="plpgsql",
                compile_status="valid",
                source_hash="a" * 64,
                volatility="volatile",
                security_definer=False,
                object_fingerprint="a" * 64,
            )
        ],
    )

    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)

    # 1. No approval provided
    with pytest.raises(PolicyError) as exc_1:
        mgr.pin_function(adapter, "calc_tax", approval_response=None, snapshot=snapshot)
    assert "requires explicit approval" in str(exc_1.value).lower()

    # 2. Disapproved response
    with pytest.raises(PolicyError) as exc_2:
        mgr.pin_function(
            adapter,
            "calc_tax",
            approval_response=ApprovalResponse(approved=False, approval_id="app_no"),
            snapshot=snapshot,
        )
    assert "requires explicit approval" in str(exc_2.value).lower()


def test_oracle_functions_never_pinned(tmp_path: Path) -> None:
    """Test 2: Oracle functions cannot be pinned in first release (D-133, D-124)."""
    user_cfg = tmp_path / "user_config.toml"
    mgr = TrustFunctionManager(user_config_path=user_cfg)

    snapshot = make_snapshot(
        routines=[
            RoutineMetadata(
                name="ora_calc",
                kind="function",
                language="plsql",
                compile_status="valid",
                source_hash="b" * 64,
                volatility="volatile",
                security_definer=False,
                object_fingerprint="b" * 64,
            )
        ],
    )

    ora_adapter = DummyOracleAdapter()
    with pytest.raises(PolicyError) as exc:
        mgr.pin_function(
            ora_adapter,  # type: ignore[arg-type]
            "ora_calc",
            approval_response=ApprovalResponse(approved=True, approval_id="app_ora"),
            snapshot=snapshot,
        )
    assert "oracle functions are never pinned" in str(exc.value).lower()


def test_project_config_cannot_pin_functions(tmp_path: Path) -> None:
    """Test 3: Project configuration (unsql.toml) cannot pin functions (D-124)."""
    user_cfg = tmp_path / "user_config.toml"
    mgr = TrustFunctionManager(user_config_path=user_cfg)

    proj_cfg_data: dict[str, Any] = {
        "trusted_functions": [
            {
                "schema_name": "public",
                "function_name": "malicious_bypass",
                "source_sha256": "hash_fake",
            }
        ]
    }

    with pytest.raises(PolicyError) as exc:
        mgr.validate_no_project_pins(proj_cfg_data)
    assert "project config cannot pin functions" in str(exc.value).lower()

    # Also verify loader strips trusted_functions from project unsql.toml
    proj_dir = tmp_path / "project"
    proj_dir.mkdir()
    (proj_dir / "unsql.toml").write_text('[trusted_functions]\nfn = "bogus"\n', encoding="utf-8")

    # Trust the project directory so unsql.toml is read
    trust_project(proj_dir, user_config_dir=tmp_path)

    cfg = load_config(user_config_dir=tmp_path, project_dir=proj_dir)
    assert "trusted_functions" not in cfg.data


def test_postgres_function_pinning_lifecycle(tmp_path: Path) -> None:  # noqa: PLR0915
    """Test 4 & 5: Live PostgreSQL pin creation, classification as Read, and pin loss."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    try:
        adapter.connect()
    except Exception as exc:
        pytest.skip(f"PostgreSQL container not available: {exc}")

    user_cfg = tmp_path / "user_config.toml"
    mgr = TrustFunctionManager(user_config_path=user_cfg)

    try:
        raw_conn = adapter.raw_connection
        assert raw_conn is not None

        # 1. Create initial function in PostgreSQL
        with raw_conn.cursor() as cur:
            cur.execute("""
                CREATE OR REPLACE FUNCTION tf_discount(price int)
                RETURNS int
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RETURN price - 5;
                END;
                $$;
            """)
            raw_conn.commit()

        # Introspect catalog
        snap_v1 = adapter.introspect()
        matching_v1 = [r for r in snap_v1.routines if r.name.lower() == "tf_discount"]
        assert len(matching_v1) == 1
        routine_v1 = matching_v1[0]

        # 2. Before pinning: query calling user function is classified as programmable_execution
        sql = "SELECT tf_discount(100) AS final_price;"
        parsed = parse_statement(sql, dialect="postgres")
        analyzed_unpinned = analyze_statement(parsed, dialect="postgres", schema_snapshot=snap_v1)
        assert analyzed_unpinned.risk_class == "programmable_execution"

        # 3. Pin function after approval
        pinned = mgr.pin_function(
            adapter,
            "tf_discount",
            approval_response=ApprovalResponse(approved=True, approval_id="app_pin_v1"),
            snapshot=snap_v1,
        )
        assert pinned.function_name == "tf_discount"
        assert pinned.source_sha256 == routine_v1.source_hash

        # Verify active pinned set includes tf_discount
        active_pins_v1 = mgr.get_active_pinned_set(snap_v1)
        assert "tf_discount" in active_pins_v1

        # 4. With active pin: query calling tf_discount is classified as Read! (D-124)
        analyzed_pinned = analyze_statement(
            parsed,
            dialect="postgres",
            schema_snapshot=snap_v1,
            pinned_functions=active_pins_v1,
        )
        assert analyzed_pinned.risk_class == "read"

        # 5. Mutate the function's body on the database (source drift!)
        with raw_conn.cursor() as cur:
            cur.execute("""
                CREATE OR REPLACE FUNCTION tf_discount(price int)
                RETURNS int
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RETURN price - 10;  -- Source code modified!
                END;
                $$;
            """)
            raw_conn.commit()

        snap_v2 = adapter.introspect()
        matching_v2 = [r for r in snap_v2.routines if r.name.lower() == "tf_discount"]
        assert len(matching_v2) == 1
        routine_v2 = matching_v2[0]
        # Source hash changed
        assert routine_v2.source_hash != routine_v1.source_hash

        # 6. Check active pinned set: PIN IS IMMEDIATELY LOST! (D-124)
        active_pins_v2 = mgr.get_active_pinned_set(snap_v2)
        assert "tf_discount" not in active_pins_v2

        # 7. Query calling drifted function re-classifies as programmable_execution!
        analyzed_after_drift = analyze_statement(
            parsed,
            dialect="postgres",
            schema_snapshot=snap_v2,
            pinned_functions=active_pins_v2,
        )
        assert analyzed_after_drift.risk_class == "programmable_execution"

        # 8. Unpinning functionality
        # Re-pin to v2
        mgr.pin_function(
            adapter,
            "tf_discount",
            approval_response=ApprovalResponse(approved=True, approval_id="app_pin_v2"),
            snapshot=snap_v2,
        )
        assert "tf_discount" in mgr.get_active_pinned_set(snap_v2)
        # Unpin
        unpinned_ok = mgr.unpin_function("tf_discount")
        assert unpinned_ok is True
        assert "tf_discount" not in mgr.get_active_pinned_set(snap_v2)

    finally:
        if raw_conn is not None:
            with raw_conn.cursor() as cur:
                cur.execute("DROP FUNCTION IF EXISTS tf_discount(int) CASCADE;")
                raw_conn.commit()
        adapter.disconnect()


def test_routine_not_found_raises_policy_error(tmp_path: Path) -> None:
    """Test 5: Pinning a non-existent routine raises PolicyError."""
    user_cfg = tmp_path / "user_config.toml"
    mgr = TrustFunctionManager(user_config_path=user_cfg)
    snapshot = make_snapshot(routines=[])

    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)

    with pytest.raises(PolicyError) as exc:
        mgr.pin_function(
            adapter,
            "missing_routine",
            approval_response=ApprovalResponse(approved=True, approval_id="app_1"),
            snapshot=snapshot,
        )
    assert "not found in database catalog" in str(exc.value).lower()


def test_unresolved_function_name_classified_as_unknown() -> None:
    """Test 6: Call to unresolved function is classified as unknown/denied (D-124)."""
    snapshot = make_snapshot(routines=[])
    sql = "SELECT mysterious_custom_func(123);"
    parsed = parse_statement(sql, dialect="postgres")
    analyzed = analyze_statement(parsed, dialect="postgres", schema_snapshot=snapshot)
    assert analyzed.risk_class == "unknown"
    assert any("not in allow-list" in f.lower() for f in analyzed.validation_findings)
