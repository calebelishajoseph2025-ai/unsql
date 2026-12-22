# Contract: Model Context Protocol (MCP) Server

**Version:** 1.0  
**Transport:** Stdio (`unsql mcp-server`)  
**Architecture:** Shared `unsql.workflow.app_service.AppService` (Rank 7)  
**Decisions:** `D-44`, `D-64`, `D-87`, `D-101`, `D-117`, `D-144`, `D-154`

---

## 1. Overview & Trust Invariants

The UNSQL MCP server exposes the deterministic, safety-enforced SQL runtime to external agentic clients (e.g., Claude Desktop, Cursor, OpenCode, Codex) via standard MCP stdio transport without introducing a secondary execution path.

### Core Security Invariants:
1. **Shared Application Service (D-144):** The MCP server is a thin transport adapter over `AppService`. It has no direct access to engine adapters, raw connections, or execution drivers.
2. **Actor Attribution (D-62):** All actions are evaluated with `Actor(kind="mcp", identifier="mcp:<client_name>")`.
3. **Headless Approval Enforcement (D-117):** In the absence of an interactive human approver, actions requiring approval fail closed (`approval.denied` / `approval.required_but_unavailable`).
4. **Programmable SQL Ban (D-117):** All programmable objects (`CREATE TRIGGER`, `CREATE PROCEDURE`, `CREATE FUNCTION`, `PACKAGE`, `CURSOR`) and privileged statements (`GRANT`, `REVOKE`, `SET`) are unconditionally denied for MCP callers.
5. **Result & Rate Bounds (D-87):** Query outputs returned to external agents are capped (default 50 rows, 2,000 characters per cell) with secrets redacted (D-32). Rate limiting throttles excessive requests (60 calls/minute).
6. **No Raw Secrets (D-33):** The MCP server never returns raw database credentials, connection strings, or provider API keys.

---

## 2. MCP Tools Exposed

The server publishes four focused tools:

### 2.1 `inspect_schema`
Retrieves database schema information for grounding.
- **Parameters:**
  - `table_name` (optional, string): Specific table to inspect. If omitted, lists all visible tables.
- **Output:**
  JSON structure containing table names, columns, datatypes, nullable flags, primary keys, and foreign key relationships.

### 2.2 `plan_query`
Analyzes a natural language prompt or proposed SQL statement, classifying risk and generating a multi-step plan without executing writes.
- **Parameters:**
  - `prompt` (required, string): Natural prompt or SQL query.
- **Output:**
  JSON object containing statement analysis, detected risk class (`read_only`, `data_mutation`, `schema_mutation`, `destructive`), affected targets, and sequential plan steps.

### 2.3 `explain_query`
Retrieves the database engine's native query execution plan for performance analysis.
- **Parameters:**
  - `sql` (required, string): Read-only SELECT query to explain.
- **Output:**
  Textual execution plan from `EXPLAIN` / `EXPLAIN QUERY PLAN`.

### 2.4 `execute_statement`
Executes a single validated SQL statement through the enforced Execution Gateway.
- **Parameters:**
  - `sql` (required, string): The SQL statement to execute.
- **Output:**
  JSON object with execution outcome (`ok`, `denied`, `error`), rows returned (capped and redacted), rows affected, and verification details.
- **Safety Policy:**
  - Reads (`SELECT`) execute cleanly if allowed by policy.
  - Mutations requiring approval (`DROP`, `DELETE`, `ALTER`, etc.) fail closed with `policy.denied` when headless.
  - Programmable objects fail closed with `policy.denied` (D-117).

---

## 3. Actor-Aware Audit Contract

Every MCP interaction generates an audit event containing:
```json
{
  "actor": {
    "kind": "mcp",
    "identifier": "mcp:<client_name>"
  },
  "connection_id": "<con_id>",
  "database": "<db_name>",
  "action": "<tool_name>",
  "parameters": { ... },
  "outcome": "Success | Denied | Error",
  "statement_fingerprint": "<sha256>"
}
```
