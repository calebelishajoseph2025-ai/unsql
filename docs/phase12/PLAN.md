# Phase 12 Implementation Plan: MCP Client, Memory, and Extensibility

## 1. Objectives & Architectural Context
Phase 12 builds UNSQL's optional extensibility track, enabling:
- Outbound MCP tool invocation (MCP Client) with strict capability classification and untrusted output sanitization.
- Scoped, human-readable persistent memory with schema drift detection.
- Context compaction preserving active commitments and recent turns.
- Deterministic lifecycle hooks with fail-closed exit codes.
- Contextual skills loaded with size and count caps.
- Custom agents and subagents contained strictly within the parent execution gateway.
- Out-of-process plugins running in scrubbed environments with pinned manifest hashes.

All components adhere strictly to D-101, D-102, D-103, D-141, D-144, and D-87.

## 2. Invariants & Security Boundaries
1. **D-102 (MCP Client & Data Boundary):** MCP client tools default to `ask`. Outputs are capped at 32 KiB, wrapped as untrusted data (`untrusted_content`), and can never become direct SQL or bypass the execution gateway.
2. **D-102 (Memory & Schema Grounding):** Memory entries are human-readable Markdown with frontmatter under `<data_dir>/memory/<scope>/`, bound to the schema fingerprint at write time and flagged stale on schema drift.
3. **D-102 (Compaction Hierarchy):** Triggered at $\ge 70\%$ token budget. Prunes large tool outputs first, then summarizes oldest turns. The active plan, last 3 turns, and system rules are never compacted.
4. **D-103 (Hook Determinism):** Lifecycle hooks run from user config only, receive scrubbed JSON on stdin, timeout at 5.0s, and use exit codes: 0 = allow, 2 = block, non-zero/timeout = block (fail-closed).
5. **D-103 (Skill Limits):** Maximum 3 skills of at most 4 KiB each loaded per turn. Skills have zero policy authority.
6. **D-103 & D-141 (Agent & Subagent Containment):** Custom agents and subagents execute only through `AppService` / `ExecutionGateway`, inherit parent policies and modes, and emit into the parent cryptographic audit trail.
7. **D-103 (Plugin Sandbox):** Out-of-process JSON-RPC over stdio with scrubbed environment (`ENV` stripped of credentials/passwords/keys) and activation gated on pinned manifest SHA-256.

## 3. Work Packet Sequence

### Packet 12.1 — MCP Client Policy & Untrusted Data Sanitization
- Configured server discovery from user configuration.
- Tool capability classification: read-only, side-effect, sensitive.
- Evaluation policy: default `ask`, independent allow/deny rules.
- Untrusted content wrapping: 32 KiB cap, provenance tagging, protection against indirect prompt injection.
- Tests: `tests/unit/test_mcp_client_policy.py`.

### Packet 12.2 — MCP Client Lifecycle & Transport
- Stdio transport manager connecting to external MCP servers.
- Server ping, tool discovery, and capability negotiation.
- Tool execution wrapper enforcing rate limits, timeouts, and audit events (`mcp_client.call`, `mcp_client.result`).
- Enable/disable server controls.
- Tests: `tests/integration/test_mcp_client_lifecycle.py`.

### Packet 12.3 — Scoped Persistent Memory
- Memory scopes: `global`, `engine`, `database`, `schema`, `table`.
- Markdown storage with YAML frontmatter under `memory/<scope>/`.
- Schema fingerprint binding and drift invalidation.
- CRUD API: search, get, add, update, delete with validation.
- Tests: `tests/unit/test_scoped_memory.py`.

### Packet 12.4 — Golden Examples & Drift Invalidation
- Storage of explicitly operator-accepted query/plan pairs.
- Schema fingerprint binding; automatic staleness detection on table/column alterations.
- Invariant: golden examples never serve as reusable approval grants.
- Tests: `tests/unit/test_golden_examples.py`.

### Packet 12.5 — Context Compaction & Budget Preservation
- Budget monitoring ($\ge 70\%$ ceiling threshold).
- Two-stage compaction: large tool output truncation followed by oldest-turn summarization.
- Hard protection: active plan, system rules, and last 3 turns are immutable against compaction.
- Retrieval testing after compaction.
- Tests: `tests/unit/test_context_compaction.py`.

### Packet 12.6 — Lifecycle Hooks
- Lifecycle events: `pre_turn`, `post_analysis`, `pre_approval`, `post_execution`, `post_turn`.
- Subprocess execution with 5s timeout and scrubbed JSON payload.
- Exit code evaluation: 0 = pass, 2 = block, other = fail-closed block.
- Tests: `tests/unit/test_lifecycle_hooks.py`.

### Packet 12.7 — Contextual Skills
- Skill manifests (`name`, `description`, `tags`, `engines`, `body`).
- Semantic matching and relevance scoring.
- Enforcement of caps: max 3 skills, max 4 KiB per skill.
- Proof that skills cannot override policy decisions.
- Tests: `tests/unit/test_skills_runtime.py`.

### Packet 12.8 — Custom Agents & Subagent Containment (D-141)
- Declarative TOML agent definitions.
- Dispatch through `AppService`.
- Subagent boundary verification: cannot escalate mode or access undeclared connections.
- Cryptographic audit trail binding.
- Tests: `tests/integration/test_custom_agents.py`.

### Packet 12.9 — Plugin Sandbox & Manifest Verification
- JSON-RPC stdio subprocess runner.
- Scrubbed environment (zero credentials/DSNs).
- Manifest SHA-256 verification and user-pin enforcement.
- Reference test plugin demonstrating clean lifecycle and fail-closed behavior on hash mismatch.
- Tests: `tests/integration/test_plugin_sandbox.py`.

### Exit Gate & Integration Test
- Combined integration test: Custom Agent + Contextual Skill + Blocking Lifecycle Hook + Outbound MCP tool.
- Full regression pass across SQLite, Postgres, Oracle, and MCP server.
