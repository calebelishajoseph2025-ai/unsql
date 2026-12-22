"""Scoped Persistent Memory Store with YAML Frontmatter (D-103, D-144).

Human-readable Markdown storage with schema fingerprint binding and drift detection.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from unsql.domain.errors import ErrorCode, ValidationError
from unsql.memory.contracts import MemoryEntry, MemoryScope

try:
    import yaml
except ImportError:
    yaml = None

_MIN_FRONTMATTER_PARTS = 3


def _serialize_frontmatter(metadata: dict[str, Any], content: str) -> str:
    """Serialize dictionary metadata and content into Markdown with YAML frontmatter."""
    if yaml is not None:
        front_yaml = yaml.safe_dump(metadata, sort_keys=False).strip()
    else:
        lines = []
        for k, v in metadata.items():
            if isinstance(v, list):
                lines.append(f"{k}:")
                for item in v:
                    lines.append(f"  - {item}")
            elif v is None:
                lines.append(f"{k}: null")
            else:
                lines.append(f"{k}: {v}")
        front_yaml = "\n".join(lines)

    return f"---\n{front_yaml}\n---\n{content}\n"


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter and Markdown content from text."""
    if not raw_text.startswith("---"):
        return {}, raw_text

    parts = raw_text.split("---", 2)
    if len(parts) < _MIN_FRONTMATTER_PARTS:
        return {}, raw_text

    raw_yaml = parts[1].strip()
    content = parts[2].strip()

    if yaml is not None:
        try:
            metadata = yaml.safe_load(raw_yaml) or {}
        except Exception:
            metadata = {}
    else:
        metadata = {}
        for raw_line in raw_yaml.splitlines():
            line_str = raw_line.strip()
            if not line_str or line_str.startswith("#"):
                continue
            if ":" in line_str:
                k, v = line_str.split(":", 1)
                k = k.strip()
                v = v.strip()
                if v == "null":
                    metadata[k] = None
                elif v.startswith("[") and v.endswith("]"):
                    metadata[k] = [x.strip() for x in v[1:-1].split(",") if x.strip()]
                else:
                    metadata[k] = v

    return metadata, content


class ScopedMemoryStore:
    """Local-first scoped persistent memory store enforcing schema drift detection."""

    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        for scope in MemoryScope:
            (self.root_dir / scope.value).mkdir(parents=True, exist_ok=True)

    def _scope_dir(self, scope: MemoryScope) -> Path:
        p = self.root_dir / scope.value
        p.mkdir(parents=True, exist_ok=True)
        return p

    def create_entry(  # noqa: PLR0913, PLR0917
        self,
        scope: MemoryScope,
        target: str,
        title: str,
        content: str,
        schema_fingerprint: str | None = None,
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        """Create and persist a new scoped memory entry."""
        if not target or not target.strip():
            raise ValidationError(
                message="Memory target cannot be empty",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
        if not title or not title.strip():
            raise ValidationError(
                message="Memory title cannot be empty",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )

        now_iso = datetime.now(UTC).isoformat()
        slug = re.sub(r"[^a-zA-Z0-9_-]", "_", title.strip().lower())[:24].strip("_")
        entry_id = f"{slug}_{uuid.uuid4().hex[:8]}"

        entry = MemoryEntry(
            id=entry_id,
            scope=scope,
            target=target.strip(),
            title=title.strip(),
            content=content.strip(),
            created_at=now_iso,
            updated_at=now_iso,
            schema_fingerprint=schema_fingerprint,
            tags=list(tags) if tags else [],
            is_stale=False,
        )

        metadata = {
            "id": entry.id,
            "scope": entry.scope.value,
            "target": entry.target,
            "title": entry.title,
            "created_at": entry.created_at,
            "updated_at": entry.updated_at,
            "schema_fingerprint": entry.schema_fingerprint,
            "tags": entry.tags,
        }

        serialized = _serialize_frontmatter(metadata, entry.content)
        file_path = self._scope_dir(scope) / f"{entry.id}.md"
        file_path.write_text(serialized, encoding="utf-8")

        return entry

    def get_entry(self, entry_id: str) -> MemoryEntry | None:
        """Retrieve a memory entry by ID across all scope directories."""
        for scope in MemoryScope:
            path = self.root_dir / scope.value / f"{entry_id}.md"
            if path.exists():
                return self._load_entry_from_file(path)
        return None

    def update_entry(
        self,
        entry_id: str,
        title: str | None = None,
        content: str | None = None,
        schema_fingerprint: str | None = None,
        tags: list[str] | None = None,
    ) -> MemoryEntry:
        """Update an existing memory entry."""
        entry = self.get_entry(entry_id)
        if entry is None:
            raise ValidationError(
                message=f"Memory entry '{entry_id}' not found",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )

        if title is not None:
            if not title.strip():
                raise ValidationError("Memory title cannot be empty")
            entry.title = title.strip()
        if content is not None:
            entry.content = content.strip()
        if schema_fingerprint is not None:
            entry.schema_fingerprint = schema_fingerprint
        if tags is not None:
            entry.tags = list(tags)

        entry.updated_at = datetime.now(UTC).isoformat()

        metadata = {
            "id": entry.id,
            "scope": entry.scope.value,
            "target": entry.target,
            "title": entry.title,
            "created_at": entry.created_at,
            "updated_at": entry.updated_at,
            "schema_fingerprint": entry.schema_fingerprint,
            "tags": entry.tags,
        }
        serialized = _serialize_frontmatter(metadata, entry.content)
        file_path = self.root_dir / entry.scope.value / f"{entry.id}.md"
        file_path.write_text(serialized, encoding="utf-8")

        return entry

    def delete_entry(self, entry_id: str) -> bool:
        """Delete a memory entry from disk."""
        for scope in MemoryScope:
            path = self.root_dir / scope.value / f"{entry_id}.md"
            if path.exists():
                path.unlink()
                return True
        return False

    def query_entries(
        self,
        scope: MemoryScope | None = None,
        target: str | None = None,
        tag: str | None = None,
        current_fingerprint: str | None = None,
        include_stale: bool = True,
    ) -> list[MemoryEntry]:
        """Query memory entries with optional filtering and drift invalidation."""
        scopes_to_search = [scope] if scope else list(MemoryScope)
        results: list[MemoryEntry] = []

        for s in scopes_to_search:
            scope_dir = self.root_dir / s.value
            if not scope_dir.exists():
                continue
            for file_path in scope_dir.glob("*.md"):
                entry = self._load_entry_from_file(file_path)
                if entry is None:
                    continue

                if target is not None and entry.target != target:
                    continue

                if tag is not None and tag not in entry.tags:
                    continue

                # Drift detection
                if (
                    current_fingerprint
                    and entry.schema_fingerprint
                    and entry.schema_fingerprint != current_fingerprint
                ):
                    entry.is_stale = True

                if not include_stale and entry.is_stale:
                    continue

                results.append(entry)

        return results

    def resolve_hierarchical_context(  # noqa: PLR0913, PLR0917
        self,
        engine: str | None = None,
        database: str | None = None,
        schema: str | None = None,
        table: str | None = None,
        current_fingerprints: dict[str, str] | None = None,
        include_stale: bool = False,
    ) -> list[MemoryEntry]:
        """Resolve relevant memory hierarchically from global down to table."""
        fingerprints = current_fingerprints or {}
        entries: list[MemoryEntry] = []

        # 1. Global
        entries.extend(self.query_entries(scope=MemoryScope.GLOBAL, include_stale=include_stale))

        # 2. Engine
        if engine:
            entries.extend(
                self.query_entries(
                    scope=MemoryScope.ENGINE,
                    target=engine,
                    include_stale=include_stale,
                )
            )

        # 3. Database
        if database:
            entries.extend(
                self.query_entries(
                    scope=MemoryScope.DATABASE,
                    target=database,
                    include_stale=include_stale,
                )
            )

        # 4. Schema
        if schema:
            entries.extend(
                self.query_entries(
                    scope=MemoryScope.SCHEMA,
                    target=schema,
                    include_stale=include_stale,
                )
            )

        # 5. Table
        if table:
            tbl_fp = fingerprints.get(table)
            entries.extend(
                self.query_entries(
                    scope=MemoryScope.TABLE,
                    target=table,
                    current_fingerprint=tbl_fp,
                    include_stale=include_stale,
                )
            )

        return entries

    def _load_entry_from_file(self, file_path: Path) -> MemoryEntry | None:
        """Safely load and parse an entry from file."""
        try:
            raw_text = file_path.read_text(encoding="utf-8")
            meta, content = _parse_frontmatter(raw_text)
            if not meta or "id" not in meta or "scope" not in meta:
                return None
            return MemoryEntry(
                id=meta["id"],
                scope=MemoryScope(meta["scope"]),
                target=meta.get("target", "*"),
                title=meta.get("title", ""),
                content=content,
                created_at=meta.get("created_at", ""),
                updated_at=meta.get("updated_at", ""),
                schema_fingerprint=meta.get("schema_fingerprint"),
                tags=meta.get("tags", []),
                is_stale=False,
            )
        except Exception:
            return None
