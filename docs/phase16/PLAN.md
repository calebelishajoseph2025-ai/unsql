# Phase 16 Plan: Team, Enterprise, and Go-to-Market Surfaces

## Overview
Phase 16 adds enterprise and commercial capabilities as clean edge components outside the core safety runtime per D-71, D-109, D-113, and `ROADMAP.md`.

## Work Packets

### 16.1 Entitlements Edge Service
- `src/unsql/enterprise/entitlements.py`:
  - `EntitlementProvider` protocol with `is_feature_enabled(tenant_id: str, feature: str) -> bool`.
  - `AllFeaturesEntitlementProvider` (default: all open-source & enterprise features enabled).
  - `DenyAllEntitlementProvider` (test double: enterprise features denied, core open-source functions work identically).
  - Enforce D-71 invariant: `entitlements` is strictly at the edge and never imported by `runtime`, `policy`, `sql`, or `engines`.

### 16.2 Organizational Identity & Roles
- `src/unsql/enterprise/identity.py`:
  - `IdentityProvider` protocol: `authenticate(token: str) -> IdentityContext | None`.
  - `StaticTokenIdentityProvider`: maps static bearer tokens to organizational identity (tenant, role, permissions).
  - `HMACIdentityProvider`: verifies HS256 JWT tokens with stdlib `hmac` and `hashlib` (zero extra external dependencies).
  - Role-based connection mapping and permission revocation.

### 16.3 Shared Policy and Memory Sync
- `src/unsql/enterprise/shared_policy.py`:
  - Shared policy repository with versioning and cryptographic digest.
  - Multi-tenant sync and conflict resolution.
  - Offline fallback behavior: client uses cached verified policies when offline.

### 16.4 Centralized Audit Ingest & Store
- `src/unsql/enterprise/central_audit.py`:
  - Reference HTTP ingest server built on stdlib `http.server`.
  - Bearer-token authentication with tenant isolation.
  - Ingestion of Phase 1 audit events with per-session hash-chain verification into an SQLite central store.
  - Query, export, and search endpoints with strict tenant scoping.

### 16.5 Self-Hosted MCP Deployment & Ops Guide
- `src/unsql/enterprise/mcp_deployment.py`:
  - HTTP-based streamable MCP server runner with bearer token authorization (disabled by default).
- `docs/phase16/self_hosted_mcp.md`:
  - Operations guide for running UNSQL MCP in self-hosted container environments (network boundaries, secrets, scaling, health probes).

### 16.6 Bring-Your-Own-Key & Inference Proxy Architecture
- D-109 architecture: Hosted inference proxy is not built; the OpenAI-compatible adapter with custom `base_url` is the standard integration.
- Tests prove bring-your-own-key path functions identically with entitlements on or off.

### 16.7 Claims & Positioning Verification
- `docs/CLAIMS.md`: Exhaustive index linking every capability, safety, and benchmark claim to verified evidence files in `docs/evidence/`.
- `scripts/check_claims.py`: CI script verifying every claim links to an existing, verified evidence file.

## Exit Criteria
- [ ] Multi-user scenario proves identity → policy → approval → execution → centralized audit end to end.
- [ ] Tenant and role isolation pass adversarial tests.
- [ ] Core execution behaves identically without paid entitlements.
- [ ] Bring-your-own-key remains fully supported.
- [ ] Published documentation passes a clean-room follow-through with no undocumented steps.
- [ ] Public benchmark and safety claims match retained artifacts exactly.
