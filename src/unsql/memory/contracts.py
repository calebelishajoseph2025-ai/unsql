"""Contracts and domain types for Scoped Persistent Memory (D-103, D-144)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class MemoryScope(StrEnum):
    """Hierarchical memory scopes."""

    GLOBAL = "global"
    ENGINE = "engine"
    DATABASE = "database"
    SCHEMA = "schema"
    TABLE = "table"


@dataclass
class MemoryEntry:
    """An individual persistent memory record."""

    id: str
    scope: MemoryScope
    target: str
    title: str
    content: str
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    schema_fingerprint: str | None = None
    tags: list[str] = field(default_factory=list)
    is_stale: bool = False
