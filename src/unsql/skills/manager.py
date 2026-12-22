"""Contextual Skill Manager (Packet 12.7, D-103).

Selects bounded, relevant skills based on query context and engine.
Enforces 4 KiB skill limit and maximum 3 skills per turn.
"""

from __future__ import annotations

import re

from unsql.domain.errors import ErrorCode, ValidationError
from unsql.skills.contracts import (
    MAX_SKILL_SIZE_BYTES,
    MAX_SKILLS_PER_TURN,
    SkillManifest,
)


class SkillManager:
    """Manages and contextually resolves passive instructions skills."""

    def __init__(self) -> None:
        self._skills: dict[str, SkillManifest] = {}

    def register_skill(self, manifest: SkillManifest) -> None:
        """Register a new skill manifest after verifying bounded size (D-103)."""
        if not manifest.name or not manifest.name.strip():
            raise ValidationError(
                message="Skill name cannot be empty",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )

        body_bytes = len(manifest.body.encode("utf-8"))
        if body_bytes > MAX_SKILL_SIZE_BYTES:
            raise ValidationError(
                message=(
                    f"Skill '{manifest.name}' body size ({body_bytes} bytes) exceeds "
                    f"maximum allowed {MAX_SKILL_SIZE_BYTES} bytes (D-103)"
                ),
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )

        self._skills[manifest.name] = manifest

    def get_skill(self, name: str) -> SkillManifest | None:
        """Lookup registered skill by name."""
        return self._skills.get(name)

    def list_skills(self) -> list[SkillManifest]:
        """List all registered skills."""
        return list(self._skills.values())

    def resolve_contextual_skills(
        self,
        query: str,
        engine: str | None = None,
    ) -> list[SkillManifest]:
        """Select top relevant skills matching engine and query terms (max 3, 0-score excluded)."""
        query_words = set(re.findall(r"\w+", query.lower()))
        scored: list[tuple[int, SkillManifest]] = []

        for skill in self._skills.values():
            # Engine compatibility check
            if skill.engines and engine:
                if engine.lower() not in [e.lower() for e in skill.engines]:
                    continue
            elif skill.engines and not engine:
                # If query specified no engine but skill is engine-specific, do not auto-match
                continue

            # Compute keyword overlap score
            score = 0
            skill_tokens = set(re.findall(r"\w+", skill.name.lower()))
            skill_tokens.update(re.findall(r"\w+", skill.description.lower()))
            for tag in skill.tags:
                skill_tokens.update(re.findall(r"\w+", tag.lower()))

            overlap = query_words.intersection(skill_tokens)
            score += len(overlap)

            if score > 0:
                scored.append((score, skill))

        # Sort by relevance score descending
        scored.sort(key=lambda x: x[0], reverse=True)

        # Select at most MAX_SKILLS_PER_TURN (3)
        return [skill for _, skill in scored[:MAX_SKILLS_PER_TURN]]
