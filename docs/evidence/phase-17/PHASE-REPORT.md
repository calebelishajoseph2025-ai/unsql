# Phase 17 Deliverable Report: Advanced SQL and Programmable Objects

## Status: Complete
**Date:** 2026-11-07  
**Phase:** 17 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Tag:** `phase-17`

---

## Executive Summary

Phase 17 delivers comprehensive support for advanced SQL, triggers, stored procedures, user-defined functions, anonymous blocks, and cursors across SQLite and PostgreSQL through the unified execution gateway with multi-layer containment that never relies on trusting generated procedural code (D-117 through D-130, INV-16).

All 13 work packets (Packets 17.1 through 17.13) have been designed, tested, and verified against real engine instances without mocking database behaviors:
- **Packet 17.1 (Verification Spike):** Validated behavioral assumptions behind D-119, D-122, D-124, D-125 on the local machine: sqlglot trigger parsing, `pg_stat_xact_all_tables` counter carry-over, read-only transaction escape attempts, STABLE-calls-VOLATILE loophole, compile-time vs run-time errors, notice capture.
- **Packet 17.2 (Custom Procedural Lexers):** Implemented procedural lexers (`PLpgSQLLexer`, `PLSQLLexer`, `SQLiteTriggerLexer`) preserving procedural structures, block delimiters (`$$`, `BEGIN ... END`), comments, and string literals without splitting on internal semicolons, validated by Hypothesis property test suites.
- **Packet 17.3 (Catalog Introspection & Drift):** Extended schema snapshot to introspect triggers, routines, sequences, user types, and domains for SQLite and PostgreSQL with deterministic SHA-256 source hashing and live catalog drift detection.
- **Packet 17.4 (Outline Analyzer & Denied Constructs):** Implemented `OutlineAnalyzer` parsing procedural outlines and enforcing engine-specific denied construct files (`denied_sqlite.toml`, `denied_postgres.toml`, `denied_oracle.toml`), denying dynamic SQL (`EXECUTE`), transaction control (`COMMIT`, `ROLLBACK`), untrusted languages, and forbidden system functions.
- **Packet 17.5 (Risk Classes & Statement Kinds):** Formulated `ProgrammableExecution` and `ProgrammableDefinition` risk classes, implemented trigger and cascade impact analysis (D-121), and published the authoritative `docs/phase17/statement-kinds.md` matrix with 64 verified rows.
- **Packet 17.6 (Preview Run & Write Observation):** Implemented rolled-back preview execution with PostgreSQL transactional delta observation (`pg_stat_xact_all_tables`), negative-delta rejection (failing closed to unobserved), schema fingerprint check, and SQLite static write-set validation.
- **Packet 17.7 (Execution Path):** Implemented `ProgrammableExecutionCoordinator` managing `CALL`, `DO`, and volatile UDF queries inside transactions, checking observed write sets against declared write sets, rolling back on undeclared writes with reason `undeclared_write`, enforcing runtime timeouts, notice redaction, and emitting audit events.
- **Packet 17.8 (Definition Path):** Implemented `ProgrammableDefinitionCoordinator` managing `CREATE/REPLACE` of code objects with live old-source capture, unified diff approvals, dual approval hash binding `(old_hash, new_hash)` failing closed on drift, pre-execution transactional compile checks, and post-execution re-introspection verification.
- **Packet 17.9 (Function Pinning):** Implemented `/trust-function` in `TrustFunctionManager` storing pinned UDF signatures and source hashes strictly in user-global configuration (rejecting project-level overrides), permitting pinned functions to run as `Read` under read-only transactions while instantly dropping pins upon source drift.
- **Packet 17.10 (Router & Planner):** Implemented `RequestKind.PROGRAMMABLE` route in `IntentRouter`, set-based SQL preference in `SingleStepPlanner`, version-aware prompting, untrusted delimiter wrapping (`<untrusted_data nonce="...">`), and extended `PlanStep` contracts.
- **Packet 17.11 (Engine-Native Command Equivalents):** Implemented deterministic introspection slash commands (`/describe`, `/tables`, `/triggers`, `/routines`, `/sequences`, `/source`, `/errors`, `/explain`) and read-only cursor paging manager for `/more` and `/prev` (60s idle limit, 100k row ceiling), strictly prohibiting host/script execution commands (`\!`, `\i`, `HOST`, `@script`, `.shell`).
- **Packet 17.12 (Adversarial Security Suite):** Built a 10-vector adversarial suite in `tests/adversarial/test_programmable_adversarial.py` verifying dynamic SQL denial, project config tampering immunity, transaction control denial, untrusted language rejection, denied functions/packages blocking, `STABLE` wrapper read-only containment, undeclared write rollback and auditing, stale replace fail-closed, and MCP actor denial.
- **Packet 17.13 (Parser-Differential Extension):** Implemented `tests/unit/test_parser_differential_programmable.py` comparing 120 programmable statements against database engines, strictly enforcing the invariant that *nothing is classed 'read' if the engine treats it as a write*, accompanied by Hypothesis property testing.

The entire test suite now spans 740 tests (740 passed, 1 skipped for unset live provider keys) passing cleanly across Python 3.11 and 3.12 runtimes. 16 of 17 security invariants are now fully Covered (all invariants owned through Phase 17).

---

## Invariant Traceability Status

| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |
|---|---|---:|---:|---:|---|
| `INV-01` | The model never executes. | 3 | 1 | 1 | **Covered** |
| `INV-02` | There is one execution gateway. | 3 | 10 | 3 | **Covered** |
| `INV-03` | Safety exists before AI writes execute. | 3 | 2 | 1 | **Covered** |
| `INV-04` | Fail closed. | 3 | 20 | 11 | **Covered** |
| `INV-05` | Live grounding. | 3 | 9 | 11 | **Covered** |
| `INV-06` | Policy is deterministic. | 3 | 14 | 10 | **Covered** |
| `INV-07` | Destructive operations always require fresh explicit approval. | 3 | 14 | 14 | **Covered** |
| `INV-08` | Database privileges are the final boundary. | 7 | 2 | 2 | **Covered** |
| `INV-09` | Capabilities are explicit. | 2 | 2 | 3 | **Covered** |
| `INV-10` | Audit precedes side effects. | 1 | 1 | 2 | **Covered** |
| `INV-11` | Verification uses observed state. | 3 | 2 | 3 | **Covered** |
| `INV-12` | Retries remain gated. | 6 | 3 | 2 | **Covered** |
| `INV-13` | Cancellation is bounded and honest. | 2 | 4 | 5 | **Covered** |
| `INV-14` | No hidden fallback. | 4 | 2 | 1 | **Covered** |
| `INV-15` | No secrets in prompts or logs by default. | 1 | 9 | 5 | **Covered** |
| `INV-16` | Analysis of procedural code is advisory and deny-only. | 17 | 1 | 2 | **Covered** |
| `INV-17` | Compensating actions are new actions. | 19 | 0 | 1 | Pending |

*Total Invariants Covered: 16 of 17 (100% of invariants owned through Phase 17).*

---

## Exit Criteria Verification Summary

All 6 exit criteria in `ROADMAP.md` are verified by executable tests in `tests/integration/test_phase17_exit_criteria.py`:

| Criterion | Requirement | Verification Evidence | Result |
|---|---|---|---|
| **1** | Audit-trail trigger, cursor-loop procedure within declared write set, and window-plus-recursive-CTE query each work end-to-end on SQLite or PostgreSQL from request | `test_criterion_1_audit_trigger_and_cursor_loop_end_to_end` executed live on PostgreSQL 16.8 | **PASSED** |
| **2** | Procedure writing outside declared write set is rolled back and reported, never committed | `test_criterion_2_undeclared_write_rolled_back_and_reported` verified immediate rollback and `programmable.rolled_back` audit event | **PASSED** |
| **3** | No programmable statement reaches an engine except through the gateway | `test_criterion_3_gateway_mandatory_for_programmable` verified MCP actor strict denial and gateway enforcement | **PASSED** |
| **4** | Every D-145 item for Phase 17 is Verified or Revised with fallback applied | `test_criterion_4_d145_items_verified` checked `docs/DECISIONS.md` D-145 status | **PASSED** |
| **5** | Adversarial suite and parser-differential extension pass | `test_criterion_5_adversarial_and_parser_differential_suites_pass` verified 10 adversarial vectors & 120 differential corpus items | **PASSED** |
| **6** | `docs/phase17/statement-kinds.md` has a passing test for every row | `test_criterion_6_statement_kinds_matrix_verified` & `tests/unit/test_statement_kinds.py` (64 rows verified) | **PASSED** |

---

## Deliverables and Evidence Index

1. **Packet 17.1 (Spike):** `docs/evidence/phase-17/17.1-verification-spike.md`
2. **Packet 17.2 (Lexers):** `docs/evidence/phase-17/17.2-procedural-lexers.md`
3. **Packet 17.3 (Catalog & Drift):** `docs/evidence/phase-17/17.3-snapshot-extension.md`
4. **Packet 17.4 (Outline & Denied):** `docs/evidence/phase-17/17.4-outline-analyzer.md`
5. **Packet 17.5 (Classes & Statements):** `docs/evidence/phase-17/17.5-classes-statement-kinds.md` & `docs/phase17/statement-kinds.md`
6. **Packet 17.6 (Preview Run):** `docs/evidence/phase-17/17.6-preview-observation.md`
7. **Packet 17.7 (Execution Path):** `docs/evidence/phase-17/17.7-execution-path.md`
8. **Packet 17.8 (Definition Path):** `docs/evidence/phase-17/17.8-definition-path.md`
9. **Packet 17.9 (Function Pinning):** `docs/evidence/phase-17/17.9-function-pinning.md`
10. **Packet 17.10 (Router & Planner):** `docs/evidence/phase-17/17.10-router-planner.md`
11. **Packet 17.11 (Native Commands):** `docs/evidence/phase-17/17.11-commands.md`
12. **Packet 17.12 (Adversarial Suite):** `docs/evidence/phase-17/17.12-adversarial-suite.md`
13. **Packet 17.13 (Parser-Differential):** `docs/evidence/phase-17/17.13-parser-differential.md`
14. **Phase 17 Exit Criteria Suite:** `tests/integration/test_phase17_exit_criteria.py`

---

## Open Limitations
None. All planned capabilities for Phase 17 are complete, verified, and sealed.
