# Operations Guide: Self-Hosted UNSQL MCP Server Deployment (Packet 16.5, D-109)

## 1. Overview
The UNSQL Model Context Protocol (MCP) server provides AI agents and workflow orchestration platforms with structured database introspection, execution, and verification tools under strict execution gateway and safety controls.

In team and enterprise deployments, the MCP server can be deployed as an isolated container service communicating via standard JSON-RPC over HTTP (`/mcp/v1/rpc`) or standard I/O (stdio).

---

## 2. Architectural Boundaries & Security Posture

### 2.1 Network Boundaries
- **Egress:** The MCP server container requires outbound network access *only* to configured database endpoints (e.g., PostgreSQL port 5432, MySQL port 3306, SQLite local volume). Egress to the public internet should be denied by firewall or container network policy unless external AI provider endpoints are routed directly.
- **Ingress:** All inbound traffic to `/mcp/v1/rpc` must be routed over TLS (HTTPS) through an edge reverse proxy (e.g., Envoy, Traefik, NGINX) or service mesh (e.g., Istio).
- **Binding:** By default, the local HTTP listener binds strictly to `127.0.0.1`. In container environments, set `UNSQL_MCP_HOST=0.0.0.0` only when ingress is guarded by authenticated network boundaries.

### 2.2 Authentication & Authorization
- **Bearer Token Auth:** In HTTP transport mode, requests to `/mcp/v1/rpc` must present a valid Bearer token (`Authorization: Bearer <token>`). Requests lacking or presenting an invalid token are rejected with HTTP 401 Unauthorized.
- **Health Probe:** The `/healthz` endpoint responds with HTTP 200 `{"status": "ok", "mcp_enabled": true}` without requiring authentication and without leaking credentials, connection strings, or system paths.

### 2.3 Secret Handling & Credential Indirection (D-33)
- Database credentials and API keys are **never** passed in RPC payloads or tool arguments.
- Passwords and connection secrets must be provided via container environment variables (e.g., `UNSQL_TEST_PG_DSN`, `PGPASSWORD`) or mounted secret files (`/run/secrets/...`).
- Logs and error outputs are automatically scrubbed by the UNSQL redactor before emission.

---

## 3. Deployment Configuration

### 3.1 Environment Variables
| Variable | Default | Purpose |
|---|---|---|
| `UNSQL_MCP_ENABLED` | `false` | Explicit opt-in flag required to enable self-hosted MCP listener |
| `UNSQL_MCP_HOST` | `127.0.0.1` | Network interface to bind HTTP listener |
| `UNSQL_MCP_PORT` | `8080` | Port for HTTP JSON-RPC and health endpoints |
| `UNSQL_MCP_AUTH_TOKEN` | *None* | Shared secret or service bearer token for `/mcp/v1/rpc` |
| `UNSQL_DATA_DIR` | `/var/lib/unsql` | Root directory for configuration, cached schemas, and audit logs |

### 3.2 Health Check Configuration
In Kubernetes or Docker Compose, configure liveness and readiness probes against `/healthz`:

```yaml
livenessProbe:
  httpGet:
    path: /healthz
    port: 8080
  initialDelaySeconds: 5
  periodSeconds: 10
readinessProbe:
  httpGet:
    path: /healthz
    port: 8080
  initialDelaySeconds: 2
  periodSeconds: 5
```

---

## 4. Scaling, Resilience, and High Availability

### 4.1 Stateless Execution Gateway
The UNSQL MCP execution gateway is fundamentally stateless per request:
- Schema fingerprints and connection pools are managed per target connection.
- Multiple container replicas can run behind a standard load balancer with round-robin or least-connections distribution.

### 4.2 Centralized Audit Storage
- In multi-instance deployments, local audit sessions written to container storage (`$UNSQL_DATA_DIR/audit`) should either:
  1. Be stored on a shared persistent volume claim (PVC); or
  2. Streamed to the central audit ingest service (`CentralAuditStore` / `/api/v1/audit/ingest`) via bearer authentication.

### 4.3 Graceful Shutdown & Recovery
- Upon receiving `SIGTERM` or `SIGINT`, active read-only transactions are cleanly closed.
- If a write operation is in-flight when a container terminates, the transaction rolls back database-natively, recorded in audit logs as an unknown outcome. Upon restart, UNSQL does not automatically retry unobserved transactions (D-168).

---

## 5. Operational Verification Checklist
1. Verify `/healthz` returns HTTP 200 without headers.
2. Verify unauthorized POST to `/mcp/v1/rpc` returns HTTP 401.
3. Verify authorized POST with valid JSON-RPC returns valid protocol response.
4. Verify database driver availability via `unsql doctor`.
5. Verify audit logs record all interactions with zero plaintext credential leakage.
