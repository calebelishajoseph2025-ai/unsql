"""Contracts and interfaces for Lifecycle Hooks (Packet 12.6, D-103)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class LifecycleEvent(StrEnum):
    """Supported lifecycle execution points."""

    PRE_TURN = "pre_turn"
    POST_ANALYSIS = "post_analysis"
    PRE_APPROVAL = "pre_approval"
    POST_EXECUTION = "post_execution"
    POST_TURN = "post_turn"


@dataclass
class HookDefinition:
    """Configuration for an external lifecycle hook process."""

    name: str
    event: LifecycleEvent
    command: list[str]
    timeout_seconds: float = 5.0
    enabled: bool = True


@dataclass
class HookDecision:
    """Aggregated evaluation of lifecycle hooks."""

    allowed: bool
    blocked_by_hook: str | None = None
    reason: str | None = None
    exit_code: int = 0
    timed_out: bool = False


class HookRunner(ABC):
    """Abstract interface for executing hook commands."""

    @abstractmethod
    def run_hook(
        self,
        hook: HookDefinition,
        payload_json: str,
        timeout_seconds: float = 5.0,
    ) -> tuple[int, str]:
        """Run hook process, returning (exit_code, output/error message)."""
