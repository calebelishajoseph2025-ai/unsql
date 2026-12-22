"""Unit tests for Scoped Persistent Memory (Packet 12.3).

Enforces D-103, D-144, human-readable Markdown storage with YAML frontmatter,
scoped hierarchical resolution, and schema drift detection.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from unsql.domain.errors import ValidationError
from unsql.memory.contracts import MemoryScope
from unsql.memory.store import ScopedMemoryStore


@pytest.fixture
def temp_memory_dir() -> Path:
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


def test_create_and_retrieve_memory_across_scopes(temp_memory_dir: Path) -> None:
    """Memory entries are persisted as Markdown files with YAML frontmatter across scopes."""
    store = ScopedMemoryStore(root_dir=temp_memory_dir)

    # 1. Global entry
    global_entry = store.create_entry(
        scope=MemoryScope.GLOBAL,
        target="*",
        title="Global Security Rule",
        content="Always filter soft-deleted rows using is_deleted = FALSE.",
        tags=["security", "best-practice"],
    )
    assert global_entry.id
    assert global_entry.scope == MemoryScope.GLOBAL
    assert global_entry.target == "*"

    # 2. Engine entry
    engine_entry = store.create_entry(
        scope=MemoryScope.ENGINE,
        target="postgresql",
        title="Postgres JSONB Indexing",
        content="Use GIN indexes on jsonb columns for containment queries.",
        tags=["indexing", "performance"],
    )
    assert engine_entry.scope == MemoryScope.ENGINE

    # 3. Table entry with schema fingerprint
    table_entry = store.create_entry(
        scope=MemoryScope.TABLE,
        target="public.orders",
        title="Order Status Transitions",
        content="Orders cannot transition directly from pending to delivered without shipped.",
        schema_fingerprint="sha256:abc123orders",
        tags=["workflow", "orders"],
    )
    assert table_entry.schema_fingerprint == "sha256:abc123orders"

    # Verify files created on disk
    entry_path = temp_memory_dir / "table" / f"{table_entry.id}.md"
    assert entry_path.exists()
    disk_text = entry_path.read_text(encoding="utf-8")
    assert "schema_fingerprint: sha256:abc123orders" in disk_text
    assert "Orders cannot transition directly" in disk_text

    # Retrieve by ID
    loaded = store.get_entry(table_entry.id)
    assert loaded is not None
    assert loaded.id == table_entry.id
    assert loaded.title == "Order Status Transitions"
    assert loaded.content == table_entry.content


def test_schema_fingerprint_drift_detection(temp_memory_dir: Path) -> None:
    """Entries bound to a schema fingerprint are flagged as stale when schema drifts."""
    store = ScopedMemoryStore(root_dir=temp_memory_dir)

    entry = store.create_entry(
        scope=MemoryScope.TABLE,
        target="public.users",
        title="Email uniqueness invariant",
        content="Users table enforces lower(email) unique constraint.",
        schema_fingerprint="fp_v1_initial",
    )

    # When fingerprint matches
    entries = store.query_entries(
        target="public.users",
        current_fingerprint="fp_v1_initial",
    )
    assert len(entries) == 1
    assert entries[0].id == entry.id
    assert entries[0].is_stale is False

    # When schema has drifted to a new fingerprint
    drifted_entries = store.query_entries(
        target="public.users",
        current_fingerprint="fp_v2_migrated",
        include_stale=True,
    )
    assert len(drifted_entries) == 1
    assert drifted_entries[0].is_stale is True

    # When filtering out stale entries
    active_only = store.query_entries(
        target="public.users",
        current_fingerprint="fp_v2_migrated",
        include_stale=False,
    )
    assert len(active_only) == 0


def test_update_and_delete_entry(temp_memory_dir: Path) -> None:
    """Store supports updating content and tags, and cleanly deleting entries from disk."""
    store = ScopedMemoryStore(root_dir=temp_memory_dir)

    entry = store.create_entry(
        scope=MemoryScope.DATABASE,
        target="analytics_prod",
        title="Nightly Batch Window",
        content="ETL jobs run between 02:00 and 04:00 UTC.",
        tags=["etl"],
    )

    # Update
    updated = store.update_entry(
        entry_id=entry.id,
        content="ETL jobs now run between 01:00 and 03:00 UTC.",
        tags=["etl", "maintenance"],
    )
    assert updated.content == "ETL jobs now run between 01:00 and 03:00 UTC."
    assert "maintenance" in updated.tags

    # Read back from store
    fetched = store.get_entry(entry.id)
    assert fetched is not None
    assert fetched.content == "ETL jobs now run between 01:00 and 03:00 UTC."

    # Delete
    deleted = store.delete_entry(entry.id)
    assert deleted is True
    assert store.get_entry(entry.id) is None
    entry_path = temp_memory_dir / "database" / f"{entry.id}.md"
    assert not entry_path.exists()


def test_hierarchical_context_resolution(temp_memory_dir: Path) -> None:
    """Resolve relevant memory hierarchically: table -> schema -> database -> engine -> global."""
    store = ScopedMemoryStore(root_dir=temp_memory_dir)

    store.create_entry(scope=MemoryScope.GLOBAL, target="*", title="G1", content="Global context")
    store.create_entry(
        scope=MemoryScope.ENGINE, target="postgresql", title="E1", content="Postgres engine context"
    )
    store.create_entry(
        scope=MemoryScope.DATABASE, target="sales_db", title="D1", content="Sales DB context"
    )
    store.create_entry(
        scope=MemoryScope.SCHEMA, target="public", title="S1", content="Public schema context"
    )
    store.create_entry(
        scope=MemoryScope.TABLE,
        target="public.customers",
        title="T1",
        content="Customer table context",
    )
    store.create_entry(
        scope=MemoryScope.TABLE,
        target="public.invoices",
        title="T2",
        content="Invoices table context",
    )

    resolved = store.resolve_hierarchical_context(
        engine="postgresql",
        database="sales_db",
        schema="public",
        table="public.customers",
    )

    titles = [item.title for item in resolved]
    assert "G1" in titles
    assert "E1" in titles
    assert "D1" in titles
    assert "S1" in titles
    assert "T1" in titles
    assert "T2" not in titles  # Unrelated table excluded


def test_invalid_scope_or_target_validation(temp_memory_dir: Path) -> None:
    """Store strictly validates scope and target parameters."""
    store = ScopedMemoryStore(root_dir=temp_memory_dir)

    with pytest.raises(ValidationError):
        store.create_entry(
            scope=MemoryScope.TABLE,
            target="",  # Empty target invalid
            title="Empty target",
            content="Some text",
        )
