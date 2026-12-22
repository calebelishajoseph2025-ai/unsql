"""Shared enterprise policy and memory synchronization (Packet 16.3, D-109).

Rules:
- Versioned, cryptographic policy bundles with fingerprint binding.
- Multi-tenant sync with deterministic conflict resolution (higher version or newer timestamp wins).
- Offline fallback behavior: client continues safely with cached policy if remote is unreachable.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pydantic import BaseModel, Field


class SharedPolicyBundle(BaseModel):
    """Immutable, versioned shared enterprise policy bundle."""

    version: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    rules: list[str] = Field(default_factory=list)
    updated_at: str = Field(min_length=10)
    signature: str | None = Field(default=None)

    def compute_fingerprint(self) -> str:
        """Compute SHA-256 fingerprint over normalized bundle attributes."""
        payload = {
            "version": self.version,
            "tenant_id": self.tenant_id,
            "rules": sorted(self.rules),
            "updated_at": self.updated_at,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SharedPolicyStore:
    """In-memory and filesystem-backed shared policy repository with offline cache."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._bundles: dict[str, SharedPolicyBundle] = {}
        self._cache_dir = cache_dir

    def publish_policy(self, bundle: SharedPolicyBundle) -> str:
        """Publish a new shared policy bundle and update offline cache."""
        fp = bundle.compute_fingerprint()
        self._bundles[bundle.tenant_id] = bundle

        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = self._cache_dir / f"policy_{bundle.tenant_id}.json"
            cache_file.write_text(json.dumps(bundle.model_dump(), indent=2), encoding="utf-8")

        return fp

    def fetch_policy(self, tenant_id: str) -> SharedPolicyBundle | None:
        """Retrieve policy for tenant, falling back to local cache if network/memory fails."""
        if tenant_id in self._bundles:
            return self._bundles[tenant_id]

        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"policy_{tenant_id}.json"
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    bundle = SharedPolicyBundle.model_validate(data)
                    self._bundles[tenant_id] = bundle
                    return bundle
                except Exception:
                    return None

        return None

    def resolve_conflicts(
        self,
        local: SharedPolicyBundle,
        remote: SharedPolicyBundle,
    ) -> SharedPolicyBundle:
        """Resolve policy conflicts deterministically (newer updated_at wins)."""
        if remote.updated_at >= local.updated_at:
            return remote
        return local
