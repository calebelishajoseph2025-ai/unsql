"""Unit tests for function pinning and /trust-function (Packet 17.9, D-124, D-133).

Verifies:
1. /trust-function records schema, name, argument types, and source SHA-256
   in user-global config only.
2. Oracle functions are never pinned (D-133).
3. Project config cannot pin functions (fails closed).
4. Pinned function is classified as Read.
5. Function loses its pin immediately when live source hash drifts/changes.
6. Approval event required before pinning.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from unsql.domain.contracts import RoutineMetadata, SchemaSnapshot
from unsql.domain.errors import PolicyError
from unsql.engines.introspection import compute_sha256
from unsql.policy.broker import ApprovalResponse
from unsql.policy.trust_function import (
    PinnedFunction,
    TrustFunctionManager,
)
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement

_VALID_CONN_ID = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV"
_VALID_FP = "1" * 64


@pytest.fixture
def temp_global_config(tmp_path: Path) -> Path:
    config_file = tmp_path / "global_config.toml"
    config_file.write_text("# User global config\n", encoding="utf-8")
    return config_file


def test_project_config_pinning_strictly_rejected() -> None:
    """Test 1: Project config (unsql.toml) cannot pin functions (D-124)."""
    manager = TrustFunctionManager()
    project_cfg: dict[str, Any] = {
        "trusted_functions": {
            "public.sneaky": {
                "schema": "public",
                "name": "sneaky",
                "source_sha256": "abc",
            }
        }
    }

    with pytest.raises(PolicyError) as exc_info:
        manager.validate_no_project_pins(project_cfg)
    assert "project config cannot pin functions" in str(exc_info.value).lower()


def test_oracle_function_pinning_rejected() -> None:
    """Test 2: Oracle functions are never pinned in the first release (D-133, D-124)."""
    manager = TrustFunctionManager()

    class FakeOracleAdapter:
        dialect = "oracle"

    snapshot = SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=[],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    with pytest.raises(PolicyError) as exc_info:
        manager.pin_function(
            adapter=FakeOracleAdapter(),  # type: ignore[arg-type]
            function_signature="app.calc_risk",
            approval_response=ApprovalResponse(approved=True, approval_id="app_ora"),
            snapshot=snapshot,
        )
    assert "oracle functions are never pinned" in str(exc_info.value).lower()


def test_pin_function_saves_to_user_global_config(temp_global_config: Path) -> None:
    """Test 3: Pinning a routine records exact metadata in user-global config (D-124)."""
    manager = TrustFunctionManager(user_config_path=temp_global_config)

    dummy_src = (
        "CREATE FUNCTION calc_score(x int) RETURNS int AS $$ BEGIN RETURN x * 2; END; $$ "
        "LANGUAGE plpgsql;"
    )
    dummy_hash = compute_sha256(dummy_src)

    routine = RoutineMetadata(
        name="calc_score",
        kind="function",
        language="plpgsql",
        compile_status="valid",
        volatility="stable",
        security_definer=False,
        source_hash=dummy_hash,
        object_fingerprint=dummy_hash,
    )

    snapshot = SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=[routine],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    class FakePgAdapter:
        dialect = "postgres"

    pinned = manager.pin_function(
        adapter=FakePgAdapter(),  # type: ignore[arg-type]
        function_signature="public.calc_score",
        approval_response=ApprovalResponse(approved=True, approval_id="app_pin_01"),
        snapshot=snapshot,
    )

    assert pinned.schema_name == "public"
    assert pinned.function_name == "calc_score"
    assert pinned.source_sha256 == dummy_hash

    # Verify saved to global config file
    loaded_pins = manager.load_pinned_functions()
    assert len(loaded_pins) == 1
    assert loaded_pins[0].function_name == "calc_score"
    assert loaded_pins[0].source_sha256 == dummy_hash


def test_pin_lost_when_source_hash_drifts(temp_global_config: Path) -> None:
    """Test 4: Function loses its pin immediately when stored source hash drifts (D-124)."""
    manager = TrustFunctionManager(user_config_path=temp_global_config)

    orig_src = (
        "CREATE FUNCTION get_rate() RETURNS int AS $$ BEGIN RETURN 5; END; $$ LANGUAGE plpgsql;"
    )
    orig_hash = compute_sha256(orig_src)

    # Pre-populate global config with pinned function
    manager.save_pinned_functions(
        [
            PinnedFunction(
                schema_name="public",
                function_name="get_rate",
                argument_types=[],
                source_sha256=orig_hash,
            )
        ]
    )

    # 1. Matching snapshot: function IS in active pinned set
    good_routine = RoutineMetadata(
        name="get_rate",
        kind="function",
        language="plpgsql",
        compile_status="valid",
        volatility="stable",
        security_definer=False,
        source_hash=orig_hash,
        object_fingerprint=orig_hash,
    )
    snap_good = SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=[good_routine],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    active_good = manager.get_active_pinned_set(snap_good)
    assert "public.get_rate" in active_good
    assert "get_rate" in active_good

    # 2. Drifted snapshot: source has changed on database!
    drifted_src = (
        "CREATE FUNCTION get_rate() RETURNS int AS $$ BEGIN RETURN 10; END; $$ LANGUAGE plpgsql;"
    )
    drifted_hash = compute_sha256(drifted_src)

    drifted_routine = RoutineMetadata(
        name="get_rate",
        kind="function",
        language="plpgsql",
        compile_status="valid",
        volatility="stable",
        security_definer=False,
        source_hash=drifted_hash,
        object_fingerprint=drifted_hash,
    )
    snap_drifted = SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=[drifted_routine],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    active_drifted = manager.get_active_pinned_set(snap_drifted)
    # PIN LOST!
    assert "public.get_rate" not in active_drifted
    assert "get_rate" not in active_drifted


def test_analyzer_classification_with_pinned_function(temp_global_config: Path) -> None:
    """Test 5: Query with pinned function classifies as Read; unpinned as Programmable."""
    manager = TrustFunctionManager(user_config_path=temp_global_config)

    src = "CREATE FUNCTION my_read_fn() RETURNS int AS $$ BEGIN RETURN 42; END; $$;"
    fn_hash = compute_sha256(src)

    routine = RoutineMetadata(
        name="my_read_fn",
        kind="function",
        language="plpgsql",
        compile_status="valid",
        volatility="stable",
        security_definer=False,
        source_hash=fn_hash,
        object_fingerprint=fn_hash,
    )
    snapshot = SchemaSnapshot(
        connection_id=_VALID_CONN_ID,
        capture_time="2026-11-07T00:00:00Z",
        schema_fingerprint=_VALID_FP,
        tables=[],
        views=[],
        triggers=[],
        routines=[routine],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    parsed = parse_statement("SELECT my_read_fn();", dialect="postgres")

    # Case A: Unpinned -> ProgrammableExecution
    analyzed_unpinned = analyze_statement(
        parsed,
        schema_snapshot=snapshot,
        pinned_functions=set(),
    )
    assert analyzed_unpinned.risk_class == "programmable_execution"

    # Case B: Pinned -> Read
    manager.save_pinned_functions(
        [
            PinnedFunction(
                schema_name="public",
                function_name="my_read_fn",
                argument_types=[],
                source_sha256=fn_hash,
            )
        ]
    )
    active_pinned = manager.get_active_pinned_set(snapshot)

    analyzed_pinned = analyze_statement(
        parsed,
        schema_snapshot=snapshot,
        pinned_functions=active_pinned,
    )
    assert analyzed_pinned.risk_class == "read"


def test_unapproved_pinning_fails() -> None:
    """Test 6: Pinning without user approval fails closed."""
    manager = TrustFunctionManager()
    with pytest.raises(PolicyError) as exc_info:
        manager.pin_function(
            adapter=None,  # type: ignore[arg-type]
            function_signature="public.fn",
            approval_response=ApprovalResponse(approved=False, approval_id="app_rej"),
            snapshot=None,  # type: ignore[arg-type]
        )
    assert "approval" in str(exc_info.value).lower()
