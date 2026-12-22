"""Centralized entitlements edge service (Packet 16.1, D-71, D-109).

Rules:
- Lives strictly at the edge; core safety, parser, and runtime never import entitlements (D-71).
- Provides an `EntitlementProvider` protocol with `AllFeatures` default and `DenyAll` test double.
- Core local execution behaves identically whether entitlements are allowed or denied.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from unsql.domain.errors import ErrorCode, PolicyError


class FeatureKey(StrEnum):
    """Catalog of enterprise capability feature keys."""

    SHARED_POLICY = "shared_policy"
    CENTRAL_AUDIT = "central_audit"
    TEAM_ROLES = "team_roles"
    SELF_HOSTED_MCP = "self_hosted_mcp"


class EntitlementProvider(Protocol):
    """Protocol for edge entitlement checks outside core runtime."""

    def is_feature_enabled(self, tenant_id: str, feature: str) -> bool:
        """Return True if feature is enabled for the specified tenant."""
        ...


class AllFeaturesEntitlementProvider:
    """Default provider: all enterprise features are enabled."""

    def is_feature_enabled(self, tenant_id: str, feature: str) -> bool:
        return True


class DenyAllEntitlementProvider:
    """Test double provider: all enterprise features are denied."""

    def is_feature_enabled(self, tenant_id: str, feature: str) -> bool:
        return False


class StaticEntitlementProvider:
    """In-memory map-based entitlement provider for tests and fixtures."""

    def __init__(self, tenant_features: dict[str, set[str]] | None = None) -> None:
        self._tenant_features = tenant_features or {}

    def is_feature_enabled(self, tenant_id: str, feature: str) -> bool:
        features = self._tenant_features.get(tenant_id, set())
        return feature in features or "*" in features


def check_entitlement(
    provider: EntitlementProvider,
    tenant_id: str,
    feature: str,
) -> None:
    """Assert feature entitlement, raising PolicyError on denial."""
    if not provider.is_feature_enabled(tenant_id, feature):
        msg = f"Tenant '{tenant_id}' is not entitled to enterprise feature '{feature}' (D-109)"
        raise PolicyError(
            message=msg,
            error_code=ErrorCode.POLICY_DENIED,
        )
