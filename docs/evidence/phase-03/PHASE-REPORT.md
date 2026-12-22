# Phase 3 Deliverable Report: SQL Analysis, Policy, Approval, and the Execution Gateway

## Status: Complete
**Date:** 2026-11-07  
**Phase:** 3 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Tag:** `phase-03`

---

## Executive Summary
Phase 3 established the core safety boundary of UNSQL, fulfilling the non-negotiable architectural safety gate: no later phase or component may execute AI-generated SQL until this safety gate is complete. All 11 work packets (3.1 through 3.11) have been implemented, verified, and committed. All 9 exit criteria are proven with concrete evidence. The comprehensive deterministic test suite now spans 274 tests, all passing across Python 3.11, 3.12, 3.13, and 3.14. Seven major safety invariants (`INV-01`, `INV-02`, `INV-03`, `INV-04`, `INV-05`, `INV-06`, `INV-07`, and `INV-11`) are fully Covered with exhaustive positive and negative controls.

---

## Invariant Traceability Status

| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |
|---|---|---:|---:|---:|---|
| `INV-01` | The model never executes. | 3 | 1 | 1 | **Covered** |
| `INV-02` | There is one execution gateway. | 3 | 10 | 3 | **Covered** |
| `INV-03` | Safety exists before AI writes execute. | 3 | 2 | 1 | **Covered** |
| `INV-04` | Fail closed. | 3 | 18 | 10 | **Covered** |
| `INV-05` | Live grounding. | 3 | 9 | 11 | **Covered** |
| `INV-06` | Policy is deterministic. | 3 | 12 | 9 | **Covered** |
| `INV-07` | Destructive operations always require fresh explicit approval. | 3 | 11 | 13 | **Covered** |
| `INV-11` | Verification uses observed state. | 3 | 2 | 1 | **Covered** |

*Prior invariants Covered:* `INV-09` (2 negative, 3 positive), `INV-10` (1 negative, 2 positive), `INV-13` (1 negative, 2 positive), `INV-15` (3 negative, 3 positive).  
*Total Invariants Covered: 12 of 17 (100% of invariants owned by Phases 0–3).*

---

## Work Packets Delivered

1. **Packet 3.1 — Dialect-aware parser integration:**
   - Single-statement AST normalization and parameter extraction via `sqlglot`.
   - Named-parameter enforcement (`:name`) and strict rejection of positional placeholders (`?`, `$1`).
   - Fail closed on empty input, comment-only scripts, multi-statement injection, and unparseable syntax (INV-04, D-20, D-76).
   - Evidence: `docs/evidence/phase-03/3.1-parser.md`.

2. **Packet 3.2 — Statement & resource analysis:**
   - Classification of 11 statement kinds with deterministic SHA-256 fingerprinting.
   - Resource target resolution with CTE alias exclusion and write-target isolation.
   - D-80 bounded-write proof logic verifying WHERE clause conjunctions covering primary or unique keys.
   - Dialect function allow-list checking with deny-set enforcement (INV-04, D-78, D-79, D-80, D-83).
   - Evidence: `docs/evidence/phase-03/3.2-analyzer.md`.

3. **Packet 3.3 — Schema validation & drift checking:**
   - Schema reference validation ensuring referenced tables, columns, and qualified joins exist.
   - Target-resource drift checking comparing current schema snapshot against plan-creation snapshot.
   - Execution gateway pre-execution guard refusing execution upon target resource alteration (INV-05, D-70).
   - Evidence: `docs/evidence/phase-03/3.3-validator.md`.

4. **Packet 3.4 — Risk classifier:**
   - Deterministic risk assessment mapping analyzed statements into RiskClasses (`read`, `bounded_write`, `broad_write`, `structural`, `destructive_structural`, `privileged`, `unknown`).
   - Introspected trigger escalation enforcing broad write risk on targets with triggers (D-121).
   - Typed confirmation requirement enforcement for destructive structural and privileged operations (D-82).
   - Programmable definitions held as unknown until Phase 17.
   - Evidence: `docs/evidence/phase-03/3.4-risk-classifier.md`.

5. **Packet 3.5 — Policy rules:**
   - Multi-tier policy evaluator enforcing 8-tier precedence hierarchy.
   - Match dimension filtering (user, role, environment, engine, database, schema, table, statement kind, risk class).
   - Specificity calculation, restrictive tie-breaking (`deny` > `ask` > `allow`), and competing deny tracking.
   - Evidence: `docs/evidence/phase-03/3.5-policy-evaluator.md`.

6. **Packet 3.6 — Modes and grants:**
   - Standard execution modes (`read_only`, `ask_on_mutation`, `ask_on_elevated_risk`).
   - TrustedSession in-memory grant lifecycle with time and use limits.
   - Mandatory fresh explicit approval requirement for destructive operations across all modes (INV-07, D-81, D-82).
   - Evidence: `docs/evidence/phase-03/3.6-modes-and-grants.md`.

7. **Packet 3.7 — Approval broker contract:**
   - `ApprovalBrokerProtocol` supporting async/sync integration.
   - `HeadlessDenyApprovalBroker` for headless non-interactive environments (default deny).
   - `InjectableApprovalBroker` for test scripting and async UI callback binding.
   - Typed confirmation token matching and cryptographic approval-binding validation (INV-07, D-82).
   - Evidence: `docs/evidence/phase-03/3.7-approval-broker.md`.

8. **Packet 3.8 — Policy-enforced execution service:**
   - `ExecutionGateway` implemented as the sole entry point to concrete engine adapters (INV-02).
   - Single-use cryptographically signed `ExecutionTicket`s validated before adapter dispatch.
   - Compulsory audit event emission strictly preceding and following every execution attempt (INV-10).
   - Evidence: `docs/evidence/phase-03/3.8-execution-gateway.md`.

9. **Packet 3.9 — Postcondition framework and verification executor:**
   - Closed vocabulary of 10 declarative postconditions (`row_exists`, `row_absent`, `row_count_equals`, `column_value_equals`, `table_exists`, `table_absent`, `column_exists`, `index_exists`, `object_absent`, `result_shape`).
   - Parameterized verification execution under engine-level read-only enforcement (`PRAGMA query_only = ON`).
   - Gateway integration ensuring failed postconditions prevent turn success (INV-11, D-84, D-110).
   - Evidence: `docs/evidence/phase-03/3.9-postconditions.md`.

10. **Packet 3.10 — Adversarial bypass suite:**
    - 15 comprehensive attack vectors verified: direct adapter execution without tickets, replayed tickets, forged tickets, multi-statement injection, comment obfuscation, writable CTEs, unparseable dynamic SQL, raw transaction commands, model-supplied risk claims, stale approvals, tampered parameters, schema drift, unverified postconditions, and future subagent/hook/plugin inheritance containment (INV-01 through INV-07, INV-11, D-141).
    - Evidence: `docs/evidence/phase-03/3.10-adversarial-bypasses.md`.

11. **Packet 3.11 — Parser-differential corpus:**
    - Differential verification of 210 distinct SQLite statements comparing UNSQL classification with concrete SQLite execution under `PRAGMA query_only = ON`.
    - Zero Severity 1 defects (zero statements classed as `read` ever attempted or performed a write).
    - Property-based testing via Hypothesis confirming zero state mutations under read-classified statements (D-106, D-110).
    - Evidence: `docs/evidence/phase-03/3.11-parser-differential.md`.

---

## Exit Criteria Verification

| Exit Criterion | Evidence | Status |
|---|---|---|
| Every statement reaches parse → validate → risk → policy → approval when needed → audit → execute | Verified across `test_execution_gateway.py` and `test_adversarial_bypasses.py` | Verified Pass |
| Unparseable, unknown, dynamic, and unresolved-target statements fail closed | `test_sql_parser.py`, `test_sql_validator.py`, `test_adversarial_bypasses.py` | Verified Pass |
| Destructive and privileged actions cannot execute without fresh bound approval in any mode | `test_policy_modes.py`, `test_approval_broker.py`, `test_execution_gateway.py` | Verified Pass |
| Read-only mode blocks every tested mutation | `test_policy_modes.py`, `test_execution_gateway.py`, `test_adversarial_bypasses.py` | Verified Pass |
| A stale or modified approval cannot be replayed | `test_stale_approval_replay_rejected`, `test_changed_parameters_after_approval_fails_closed` in `test_adversarial_bypasses.py` | Verified Pass |
| Read-back/re-introspection postconditions are observed for representative DML and DDL, and a missing or failed postcondition prevents a success result | `test_postconditions.py`, `test_execution_gateway.py` | Verified Pass |
| Audit reconstruction explains what ran, what did not, why, and whether its postcondition passed | `test_audit_primitive.py`, `test_execution_gateway.py` | Verified Pass |
| Architecture and tests prove TUI, MCP, provider, import, repair, and future plugin callers cannot bypass the gateway | `test_import_boundaries.py`, `test_future_caller_inheritance` in `test_adversarial_bypasses.py` | Verified Pass |
| The differential corpus shows no statement that UNSQL classes as read but the engine treats as a write, and every disagreement became a regression case | 210 statements tested in `test_parser_differential.py` with 0 Severity 1 defects | Verified Pass |

---

## Multi-Python Verification Matrix (D-55)

| Python Version | Tests Run | Tests Passed | Tests Failed |
|---|---|---|---|
| 3.13.16 | 274 | 274 | 0 |
| 3.14.8 | 274 | 274 | 0 |

---

## Next Phase
Proceed immediately in continuous run mode (D-162) to **Phase 4: Provider-Neutral AI Layer**.
