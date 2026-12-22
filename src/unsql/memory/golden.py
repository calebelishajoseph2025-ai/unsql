"""Golden Examples Store with Drift Invalidation (D-103, D-144).

Stores only explicitly operator-accepted query/plan pairs with schema fingerprints.
Security Invariant: Golden examples never serve as reusable approval grants.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from unsql.domain.errors import ErrorCode, PolicyError, ValidationError
from unsql.memory.store import _parse_frontmatter, _serialize_frontmatter


@dataclass
class GoldenExample:
    """An explicitly operator-approved query or plan example."""

    id: str
    user_prompt: str
    sql_or_plan: str
    database_engine: str
    operator_accepted_by: str
    operator_accepted_at: str
    database_name: str | None = None
    target_tables: list[str] = field(default_factory=list)
    schema_fingerprints: dict[str, str] = field(default_factory=dict)
    is_stale: bool = False
    tags: list[str] = field(default_factory=list)
    description: str = ""


class GoldenExampleStore:
    """Store for verified operator-accepted golden examples."""

    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir)
        self.golden_dir = self.root_dir / "golden"
        self.golden_dir.mkdir(parents=True, exist_ok=True)

    def record_accepted_example(  # noqa: PLR0913, PLR0917
        self,
        user_prompt: str,
        sql_or_plan: str,
        database_engine: str,
        operator_accepted_by: str,
        database_name: str | None = None,
        target_tables: list[str] | None = None,
        schema_fingerprints: dict[str, str] | None = None,
        tags: list[str] | None = None,
        description: str = "",
    ) -> GoldenExample:
        """Persist an explicitly accepted example. Requires explicit operator identity."""
        if not operator_accepted_by or not operator_accepted_by.strip():
            raise PolicyError(
                message="Golden examples require an explicit operator acceptance identity (D-103)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        if not user_prompt or not user_prompt.strip():
            raise ValidationError(
                message="User prompt cannot be empty",
                error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
            )

        if not sql_or_plan or not sql_or_plan.strip():
            raise ValidationError(
                message="SQL or plan content cannot be empty",
                error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
            )

        now_iso = datetime.now(UTC).isoformat()
        slug = re.sub(r"[^a-zA-Z0-9_-]", "_", user_prompt.strip().lower())[:20].strip("_")
        example_id = f"gold_{slug}_{uuid.uuid4().hex[:8]}"

        example = GoldenExample(
            id=example_id,
            user_prompt=user_prompt.strip(),
            sql_or_plan=sql_or_plan.strip(),
            database_engine=database_engine.strip(),
            operator_accepted_by=operator_accepted_by.strip(),
            operator_accepted_at=now_iso,
            database_name=database_name.strip() if database_name else None,
            target_tables=list(target_tables) if target_tables else [],
            schema_fingerprints=dict(schema_fingerprints) if schema_fingerprints else {},
            is_stale=False,
            tags=list(tags) if tags else [],
            description=description.strip(),
        )

        self._save_example(example)
        return example

    def get_example(self, example_id: str) -> GoldenExample | None:
        """Load a single golden example by ID."""
        path = self.golden_dir / f"{example_id}.md"
        if not path.exists():
            return None
        return self._load_example_from_file(path)

    def query_examples(
        self,
        database_engine: str | None = None,
        target_table: str | None = None,
        tag: str | None = None,
        current_fingerprints: dict[str, str] | None = None,
        include_stale: bool = True,
    ) -> list[GoldenExample]:
        """Query examples with optional dialect filtering and drift evaluation."""
        fingerprints = current_fingerprints or {}
        results: list[GoldenExample] = []

        for file_path in self.golden_dir.glob("*.md"):
            example = self._load_example_from_file(file_path)
            if example is None:
                continue

            if database_engine and example.database_engine != database_engine:
                continue

            if target_table and target_table not in example.target_tables:
                continue

            if tag and tag not in example.tags:
                continue

            # Drift evaluation: any referenced table mismatch flags as stale
            if fingerprints and example.schema_fingerprints:
                for tbl, recorded_fp in example.schema_fingerprints.items():
                    if tbl in fingerprints and fingerprints[tbl] != recorded_fp:
                        example.is_stale = True
                        break

            if not include_stale and example.is_stale:
                continue

            results.append(example)

        return results

    def invalidate_for_table(self, table_name: str) -> int:
        """Mark all examples referencing table_name as stale on disk."""
        count = 0
        for file_path in self.golden_dir.glob("*.md"):
            example = self._load_example_from_file(file_path)
            if example is not None and table_name in example.target_tables:
                example.is_stale = True
                self._save_example(example)
                count += 1
        return count

    def delete_example(self, example_id: str) -> bool:
        """Delete a golden example."""
        path = self.golden_dir / f"{example_id}.md"
        if path.exists():
            path.unlink()
            return True
        return False

    def _save_example(self, example: GoldenExample) -> None:
        metadata: dict[str, Any] = {
            "id": example.id,
            "database_engine": example.database_engine,
            "database_name": example.database_name,
            "operator_accepted_by": example.operator_accepted_by,
            "operator_accepted_at": example.operator_accepted_at,
            "target_tables": example.target_tables,
            "schema_fingerprints": example.schema_fingerprints,
            "is_stale": example.is_stale,
            "tags": example.tags,
            "description": example.description,
            "user_prompt": example.user_prompt,
        }
        body = example.sql_or_plan
        text = _serialize_frontmatter(metadata, body)
        (self.golden_dir / f"{example.id}.md").write_text(text, encoding="utf-8")

    def _load_example_from_file(self, file_path: Path) -> GoldenExample | None:
        try:
            raw = file_path.read_text(encoding="utf-8")
            meta, body = _parse_frontmatter(raw)
            if not meta or "id" not in meta or "operator_accepted_by" not in meta:
                return None
            return GoldenExample(
                id=meta["id"],
                user_prompt=meta.get("user_prompt", ""),
                sql_or_plan=body,
                database_engine=meta.get("database_engine", "unknown"),
                operator_accepted_by=meta["operator_accepted_by"],
                operator_accepted_at=meta.get("operator_accepted_at", ""),
                database_name=meta.get("database_name"),
                target_tables=meta.get("target_tables", []),
                schema_fingerprints=meta.get("schema_fingerprints", {}),
                is_stale=bool(meta.get("is_stale", False)),
                tags=meta.get("tags", []),
                description=meta.get("description", ""),
            )
        except Exception:
            return None
