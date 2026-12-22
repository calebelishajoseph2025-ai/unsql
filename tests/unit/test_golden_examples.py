"""Unit tests for Golden Examples & Drift Invalidation (Packet 12.4).

Enforces D-103:
- Stores only explicitly operator-accepted examples.
- Schema fingerprint binding and automatic staleness detection on drift.
- Security Invariant: Golden examples NEVER serve as reusable approval grants.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from unsql.domain.errors import PolicyError
from unsql.memory.golden import GoldenExampleStore


@pytest.fixture
def temp_golden_dir() -> Path:
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


def test_record_and_load_golden_example(temp_golden_dir: Path) -> None:
    """Store persists explicitly accepted example with YAML frontmatter and schema fingerprints."""
    store = GoldenExampleStore(root_dir=temp_golden_dir)

    example = store.record_accepted_example(
        user_prompt="Find top 10 customers by revenue last month",
        sql_or_plan=(
            "SELECT customer_id, SUM(amount) FROM orders WHERE created_at >= ... GROUP BY 1"
        ),
        database_engine="postgresql",
        database_name="prod_app",
        target_tables=["orders", "customers"],
        schema_fingerprints={"orders": "fp_orders_v1", "customers": "fp_cust_v1"},
        operator_accepted_by="operator_bob",
        tags=["reporting", "customers"],
    )

    assert example.id
    assert example.operator_accepted_by == "operator_bob"
    assert example.is_stale is False

    # Check file exists on disk
    md_file = temp_golden_dir / "golden" / f"{example.id}.md"
    assert md_file.exists()
    content = md_file.read_text(encoding="utf-8")
    assert "operator_bob" in content
    assert "fp_orders_v1" in content
    assert "Find top 10 customers" in content

    # Load by ID
    loaded = store.get_example(example.id)
    assert loaded is not None
    assert loaded.id == example.id
    assert loaded.sql_or_plan == example.sql_or_plan


def test_recording_requires_explicit_operator_identity(temp_golden_dir: Path) -> None:
    """Golden examples cannot be recorded without an explicit operator identity (D-103)."""
    store = GoldenExampleStore(root_dir=temp_golden_dir)

    with pytest.raises(PolicyError):
        store.record_accepted_example(
            user_prompt="List active users",
            sql_or_plan="SELECT * FROM users WHERE active = TRUE",
            database_engine="sqlite",
            operator_accepted_by="",  # Missing operator authorization
        )


def test_schema_drift_staleness_detection(temp_golden_dir: Path) -> None:
    """When a referenced table's schema fingerprint changes, the example becomes stale."""
    store = GoldenExampleStore(root_dir=temp_golden_dir)

    example = store.record_accepted_example(
        user_prompt="Calculate inventory valuation",
        sql_or_plan="SELECT SUM(quantity * unit_price) FROM inventory",
        database_engine="postgresql",
        target_tables=["inventory"],
        schema_fingerprints={"inventory": "fp_inv_initial"},
        operator_accepted_by="alice",
    )

    # 1. Matching fingerprint: not stale
    matches = store.query_examples(
        current_fingerprints={"inventory": "fp_inv_initial"},
    )
    assert len(matches) == 1
    assert matches[0].id == example.id
    assert matches[0].is_stale is False

    # 2. Drifted fingerprint: flagged as stale
    drifted = store.query_examples(
        current_fingerprints={"inventory": "fp_inv_altered_column"},
        include_stale=True,
    )
    assert len(drifted) == 1
    assert drifted[0].id == example.id
    assert drifted[0].is_stale is True

    # 3. Excluded when include_stale=False
    active = store.query_examples(
        current_fingerprints={"inventory": "fp_inv_altered_column"},
        include_stale=False,
    )
    assert len(active) == 0


def test_golden_examples_never_provide_reusable_approvals(temp_golden_dir: Path) -> None:
    """Invariant: Golden example store has no authority to grant execution approvals (D-103)."""
    store = GoldenExampleStore(root_dir=temp_golden_dir)

    example = store.record_accepted_example(
        user_prompt="Delete stale audit logs older than 90 days",
        sql_or_plan="DELETE FROM audit_logs WHERE created_at < NOW() - INTERVAL '90 days'",
        database_engine="postgresql",
        target_tables=["audit_logs"],
        schema_fingerprints={"audit_logs": "fp_audit_v1"},
        operator_accepted_by="security_officer",
    )

    # Store exposes no approval granting mechanism or tokens
    assert not hasattr(store, "grant_approval")
    assert not hasattr(store, "bypass_policy")
    assert not hasattr(example, "approval_token")
    assert not hasattr(example, "is_preapproved")


def test_delete_and_manual_invalidation(temp_golden_dir: Path) -> None:
    """Store allows explicit invalidation of examples referencing modified tables."""
    store = GoldenExampleStore(root_dir=temp_golden_dir)

    ex1 = store.record_accepted_example(
        user_prompt="Q1",
        sql_or_plan="SELECT 1 FROM accounts",
        database_engine="postgresql",
        target_tables=["accounts"],
        operator_accepted_by="admin",
    )
    ex2 = store.record_accepted_example(
        user_prompt="Q2",
        sql_or_plan="SELECT 1 FROM orders",
        database_engine="postgresql",
        target_tables=["orders"],
        operator_accepted_by="admin",
    )

    # Invalidate accounts
    count = store.invalidate_for_table("accounts")
    assert count == 1

    loaded_ex1 = store.get_example(ex1.id)
    assert loaded_ex1 is not None
    assert loaded_ex1.is_stale is True

    loaded_ex2 = store.get_example(ex2.id)
    assert loaded_ex2 is not None
    assert loaded_ex2.is_stale is False

    # Delete ex2
    assert store.delete_example(ex2.id) is True
    assert store.get_example(ex2.id) is None
