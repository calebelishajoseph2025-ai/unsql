# Phase 12 Report: MCP Client, Memory, and Extensibility

**Phase Status:** Complete  
**Date:** 2026-11-08  
**Governance & Decisions:** D-87, D-101, D-102, D-103, D-141, D-144, D-156, D-161  

## 1. Executive Summary

Phase 12 delivers the extensible capability expansion track for UNSQL without introducing secondary execution paths or weakening database safety invariants. It integrates outbound MCP tool consumption, scoped persistent memory, operator-accepted golden examples, context compaction, deterministic lifecycle hooks, bounded contextual skills, contained custom subagents, and cryptographically pinned plugin sandboxing.

All components adhere strictly to fail-closed security invariants: external content is treated as untrusted data, subagents cannot escalate modes or connections (D-141), skills and golden examples have zero policy authority, hooks cannot turn denials into approvals, and plugin subprocess environments are stripped of credentials.

---

## 2. Work Packets Delivered

| Packet | Name | Key Delivered Capabilities | Evidence |
|---|---|---|---|
| **12.1** | MCP Client Policy & Untrusted Data | Policy classification (allow/ask/deny, default `ask`), 32 KiB truncation, `<untrusted_external_content>` wrapping, SHA-256 hash provenance, indirect prompt injection defense | `docs/evidence/phase-12/12.1-mcp-client-policy.md` |
| **12.2** | MCP Client Lifecycle & Transport | Stdio JSON-RPC transport runner, dynamic server enable/disable, timeout fail-closed handling, `mcp_client.call`/`result`/`error` audit events | `docs/evidence/phase-12/12.2-mcp-client-lifecycle.md` |
| **12.3** | Scoped Persistent Memory | Human-readable Markdown storage with YAML frontmatter across `global`, `engine`, `database`, `schema`, `table` scopes; schema fingerprint binding and drift invalidation | `docs/evidence/phase-12/12.3-scoped-memory.md` |
| **12.4** | Golden Examples & Drift Invalidation | Mandatory operator identity check, schema fingerprint binding for target tables, automatic staleness on catalog drift, zero-approval-grant invariant | `docs/evidence/phase-12/12.4-golden-examples.md` |
| **12.5** | Context Compaction | Token budget monitoring with 70% threshold ceiling, two-stage compaction (tool output truncation first, turn summarization second), hard protection for system prompt and active plan | `docs/evidence/phase-12/12.5-context-compaction.md` |
| **12.6** | Lifecycle Hooks | Versioned lifecycle events (`pre_turn`, `post_analysis`, `pre_approval`, `post_execution`, `post_turn`), 5s timeout, payload secret scrubbing, exit contract (0=allow, 2=block, others=fail-closed) | `docs/evidence/phase-12/12.6-lifecycle-hooks.md` |
| **12.7** | Contextual Skills | Bounded skill manifests, 4 KiB size limit, max 3 skills per turn, semantic relevance scoring, proof that irrelevant skills are excluded and skills have no policy authority | `docs/evidence/phase-12/12.7-skills.md` |
| **12.8** | Custom Agents & Subagent Containment | D-141 containment: subagent cannot escalate mode (`read-only` cannot become `ask-on-mutation`), cannot escalate workflow mode (`plan` to `build`), cannot access undeclared connections; audit trail attribution | `docs/evidence/phase-12/12.8-custom-agents.md` |
| **12.9** | Plugin Boundary & Sandbox | Subprocess stdio JSON-RPC isolation, scrubbed environment (all keys containing secret/key/token/dsn stripped), manifest SHA-256 operator-pin verification, exit gate combined integration test | `docs/evidence/phase-12/12.9-plugin-sandbox.md` |

---

## 3. Exit Criteria Verification

- [x] **MCP client tool calls independently gated:** Default `ask` policy enforced; untrusted tool responses wrapped in `<untrusted_external_content>` with SHA-256 provenance; indirect prompt injection remains passive data.
- [x] **Knowledge and approved examples survive restart:** Stored as structured Markdown with YAML frontmatter; schema drift alters `is_stale` flag and excludes stale entries when requested.
- [x] **Compaction preserves commitments:** Active plan, system invariants, and last 3 turns remain untouched even under extreme context budget exhaustion.
- [x] **Safety boundaries unbypassed:** No MCP result, memory entry, hook, skill, agent, or plugin can bypass execution gateways or policy evaluations.
- [x] **Irrelevant skills not loaded:** Filtered out by engine compatibility and keyword overlap threshold.
- [x] **Timeouts fail closed:** External tool timeouts, hook timeouts, and plugin timeouts cleanly terminate and record audit errors.
- [x] **Combined integration test:** Proves custom subagent in read-only mode + contextual skill + blocking hook + outbound MCP tool execution under strict policy.
- [x] **Subagent containment (D-141):** Subagents cannot escalate execution mode or workflow mode, cannot access undeclared connections, and inherit parent deny rules and audit attribution.

---

## 4. Test Suite Summary

- Phase 12 Test Suite: **47 passed in 1.74s**
- Full Unit Regression Suite: **899 passed, 1 skipped in 26.24s**
- Lint & Type Checking: `uv run ruff check .` passed with 0 errors.
- Contract Invariant Checker: `python scripts/check_docs.py` passed with 0 errors.
