"""Contracts and constants for Contextual Skills (Packet 12.7, D-103)."""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_SKILLS_PER_TURN = 3
MAX_SKILL_SIZE_BYTES = 4096


@dataclass
class SkillManifest:
    """Bounded, provenance-tracked skill instructions."""

    name: str
    description: str
    body: str
    tags: list[str] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    provenance: str = ""
