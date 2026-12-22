"""Contracts for Plugin Boundary and Manifest Verification (Packet 12.9, D-103)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PluginManifest:
    """Plugin declaration and cryptographic manifest."""

    id: str
    name: str
    version: str
    entrypoint: list[str]
    sha256: str
    declared_capabilities: list[str] = field(default_factory=list)
    compatible_unsql_version: str = ">=0.1.0"
    enabled: bool = True


class PluginRunner(ABC):
    """Abstract execution harness for out-of-process plugins."""

    @abstractmethod
    def run_rpc(
        self,
        manifest: PluginManifest,
        method: str,
        params: dict[str, Any],
        clean_env: dict[str, str],
        timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """Send JSON-RPC request to isolated plugin process."""
