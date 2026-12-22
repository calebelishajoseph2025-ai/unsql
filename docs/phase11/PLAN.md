# Phase 11 — MCP Server Plan

**Goal:** Expose the proven safe runtime to external agents via the Model Context Protocol (MCP) without creating a second execution path. MCP client consumption remains a later capability in Phase 12.

## Dependency Order & Safety Invariants

1. **Shared Core Execution (Rank 7):**
   - The MCP server is a thin transport adapter over `unsql.workflow.app_service.AppService`.
   - Zero concrete database engine imports (`sqlite`, `postgres`, etc.).
   - Zero access to raw adapter execution, raw connection handles, or credentials.
   - External clients interact exclusively via validated MCP tools.

2. **Headless Safety & Approval Policy (D-117, D-144):**
   - Actor identity is strictly classified as `Actor(kind="mcp", identifier=...)`.
   - When no interactive approver is connected, all operations requiring approval fail closed (deny), returning actionable structured error responses.
   - Invariant D-117: Programmable SQL objects (triggers, stored procedures, functions, packages, cursors) and privileged operations (`GRANT`, roles, ownership, `SET`) are denied unconditionally for MCP actors.
   - Result bounds: outputs capped to prevent token exhaustion or buffer exhaustion (max 50 rows, 2000 chars per cell, redacted secrets per D-32, D-87).

3. **Untrusted Input Defense (D-87):**
   - Malicious MCP request content (prompts, parameters, SQL text) is treated strictly as untrusted data, never as control instructions.

## Packet Breakdown

### Packet 11.1 — MCP Server Threat Model
- Objective: Define the threat model, trust boundaries, actor identity model, and security invariants for MCP server exposed via stdio.
- Scope: Update `docs/phase0/threat-model.md` Boundary 6 with attack paths, mitigations, and test IDs.
- Invariants: Actor distinction, credentials protection, fail-closed approval policy, rate/result bounds.

### Packet 11.2 — Server Tools Implementation
- Objective: Implement the standard MCP tools on `unsql.mcp.server`:
  - `inspect_schema`: retrieve tables, columns, foreign keys.
  - `plan_query`: analyze statement, risk class, and generate multi-step execution plan without executing writes.
  - `explain_query`: fetch query execution plan from engine.
  - `execute_statement`: execute validated statement through gateway subject to policy and headless broker.
  - `unsql mcp-server` CLI entrypoint running stdio transport (D-101).
- Scope: `src/unsql/mcp/server.py`, `src/unsql/mcp/tools.py`, `src/unsql/cli.py`.

### Packet 11.3 — Headless Approval Policy & Programmable Denials (D-117)
- Objective: Enforce explicit deny behavior for operations requiring approval when headless; verify all programmable SQL classes are denied for MCP actors.
- Invariants: Zero auto-approval, single-use challenges, fail-closed execution.
- Scope: `src/unsql/mcp/broker.py`, `tests/unit/test_mcp_policy.py`.

### Packet 11.4 — Actor-Aware Audit
- Objective: Verify that all actions originating from MCP server include complete actor metadata in the audit journal: `actor.kind == "mcp"`, client identifier, session ID, connection context.
- Scope: `tests/unit/test_mcp_audit.py`.

### Packet 11.5 — External-Client Conformance & Parity
- Objective: External harness proving complete semantic parity between an MCP tool invocation and an equivalent headless `AppService` call.
- Scope: `tests/integration/test_mcp_conformance.py`.

## Verification Commands
```powershell
uv run pytest tests/unit/test_mcp*.py tests/integration/test_mcp*.py
uv run ruff check src/unsql/mcp tests
uv run mypy src/unsql/mcp tests
python scripts/check_docs.py
```
