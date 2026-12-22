# Phase 6 Deliverable Report: Multi-Step Orchestration, Transactions, Repair, and Cancellation

## Status: Complete
**Date:** 2026-11-07  
**Phase:** 6 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Tag:** `phase-06`

---

## Executive Summary
Phase 6 scales the safe vertical slice to dependency-aware plans without losing control or truthfulness:
`Plan DAG → Validation & Atomicity Gate → Ready-Step Execution → Transaction Coordination → Postcondition Verification → Bounded Repair Loop → Safe Cancellation → Resume Semantics → Approval Batching`.

All 9 work packets (Packet 6.1 through 6.9) have been fully implemented, verified, and committed. All 7 Phase 6 exit criteria are proven with concrete integration evidence in `tests/integration/test_phase6_exit_criteria.py`:
1. A real SQLite multi-step request with dependencies reaches the exact expected final state.
2. A forced middle failure demonstrates the selected transaction strategy exactly as advertised (`all_or_nothing` completely rolled back; `per_step` short transaction isolation).
3. Repair succeeds for a fixable statement, stops at budget for an unfixable statement, and cannot broaden scope without new approval.
4. Every mutation/deletion has observed verification evidence.
5. Cancellation tests distinguish rolled back, committed, and outcome-unknown states.
6. Failed or unknown dependencies do not allow dependent steps to run.
7. Grouped plan data is usable by future TUI without a second planning call.

The full test suite now spans 459 tests (458 passed, 1 clean skip for unset live provider keys) passing cleanly across the Python matrix (Python 3.13 and Python 3.14). All owned security invariants (`INV-01` through `INV-07`, `INV-09` through `INV-15`) are fully Covered.

---

## Invariant Traceability Status

| Invariant | Title | Owning Phase | Negative Tests | Positive Tests | Status |
|---|---|---:|---:|---:|---|
| `INV-01` | The model never executes. | 3 | 1 | 1 | **Covered** |
| `INV-02` | There is one execution gateway. | 3 | 10 | 3 | **Covered** |
| `INV-03` | Safety exists before AI writes execute. | 3 | 2 | 1 | **Covered** |
| `INV-04` | Fail closed. | 3 | 20 | 10 | **Covered** |
| `INV-05` | Live grounding. | 3 | 9 | 11 | **Covered** |
| `INV-06` | Policy is deterministic. | 3 | 15 | 9 | **Covered** |
| `INV-07` | Destructive operations always require fresh explicit approval. | 3 | 14 | 14 | **Covered** |
| `INV-08` | Database privileges are the final boundary. | 7 | 0 | 0 | Pending |
| `INV-09` | Capabilities are explicit. | 2 | 2 | 3 | **Covered** |
| `INV-10` | Audit precedes side effects. | 1 | 1 | 2 | **Covered** |
| `INV-11` | Verification uses observed state. | 3 | 2 | 3 | **Covered** |
| `INV-12` | Retries remain gated. | 6 | 3 | 2 | **Covered** |
| `INV-13` | Cancellation is bounded and honest. | 2 | 4 | 5 | **Covered** |
| `INV-14` | No hidden fallback. | 4 | 2 | 1 | **Covered** |
| `INV-15` | No secrets in prompts or logs by default. | 1 | 9 | 5 | **Covered** |
| `INV-16` | Analysis of procedural code is advisory and deny-only. | 17 | 0 | 0 | Pending |
| `INV-17` | Compensating actions are new actions. | 19 | 0 | 0 | Pending |

*Total Invariants Covered: 14 of 17 (100% of invariants owned through Phase 6).*

---

## Work Packets Delivered

1. **Packet 6.1 — Plan DAG (`unsql.runtime.dag`):**
   - Implemented `PlanDAG` providing cycle detection (self, direct, indirect), deterministic topological sorting, result references (`{"ref": "<step_id>.<column>[<row>]"}`), step limits (max 50), and step grouping for UI presentation.
   - Evidence: `docs/evidence/phase-06/6.1-plan-dag.md`.

2. **Packet 6.2 — Plan Validation & Atomicity Gate (`unsql.runtime.plan_validator`):**
   - Implemented `PlanValidator` verifying plans against live schema snapshots.
   - Enforces atomicity gate: `all_or_nothing` rejected if runtime result consumption or unsupported non-transactional DDL is detected (D-91).
   - Validates target visibility in topological sequence and bounds plan step size.
   - Evidence: `docs/evidence/phase-06/6.2-plan-validation.md`.

3. **Packet 6.3 — Ready-Step Execution Loop (`unsql.runtime.orchestrator`):**
   - Implemented `SessionOrchestrator.execute_plan()` driving execution in dependency-ready topological waves.
   - Dynamic parameter substitution for result references from prior step outputs (D-92).
   - Live grounding baseline refresh after each mutating step.
   - Cascade failure invalidation blocking downstream dependents.
   - Evidence: `docs/evidence/phase-06/6.3-ready-step-execution.md`.

4. **Packet 6.4 — Transaction Coordinator & Projected Schema Baseline (`unsql.runtime.transactions`):**
   - Implemented `TransactionCoordinator` and `project_schema_after_statement`.
   - Deterministic schema projection modeling DDL (`CREATE TABLE`, `ALTER TABLE ADD COLUMN`, `DROP TABLE`, `INDEX`).
   - Atomic plan preparation: statements generated, analyzed, and approved before `BEGIN`.
   - Savepoint per step under a 30s transaction cap, with pre-execution projection comparison.
   - Full rollback on failure in `all_or_nothing`, and short-transaction isolation in `per_step` plans.
   - Evidence: `docs/evidence/phase-06/6.4-transaction-coordinator.md`.

5. **Packet 6.5 — Postcondition Verifier (`unsql.runtime.verifier`):**
   - Implemented deterministic multi-step verifier covering reads (`result_shape`), writes (`row_exists`, `column_value_equals`, `row_count_equals`), schema changes (`table_exists`, `column_exists`, `index_exists`), deletes (`row_absent`, `table_absent`, `object_absent`), and dependent-row checks across related tables (INV-11, D-84).
   - Implemented `DerivedResultTracker` and `StaleDerivedResultError` invalidating prior read results when subsequent steps mutate referenced tables (D-92).
   - Evidence: `docs/evidence/phase-06/6.5-multistep-verification.md`.

6. **Packet 6.6 — Bounded Repair Loop (`unsql.runtime.repair`):**
   - Implemented `RepairBudgetTracker` enforcing at most 2 repairs per step and 6 repairs per turn (D-90), with policy denials exempt.
   - Implemented `RepairCoordinator` ensuring repaired SQL re-enters full parsing, static analysis, live drift checks, and policy approval without inheriting prior approval (INV-12).
   - Scope-broadening repair candidates require fresh explicit approval and fail closed if unapproved.
   - Evidence: `docs/evidence/phase-06/6.6-bounded-repair.md`.

7. **Packet 6.7 — Cancellation at Safe Boundaries (`unsql.runtime.cancellation`):**
   - Implemented `CancellationToken` and `CancellationCoordinator` supporting thread-safe interruptible waits (D-86, D-93).
   - Safe-boundary checks before routing, grounding, model planning calls, execution, and between DAG ready steps.
   - Driver interruption via adapter cancel (`Connection.interrupt()`).
   - Honest outcome distinction between `driver_confirmed` (query aborted, rolled back), committed results (`cancel_requested`, never falsely claiming driver cancellation), and `outcome_unknown` on severed connection during write (INV-13, D-23, Exit Criterion 5).
   - Evidence: `docs/evidence/phase-06/6.7-cancellation.md`.

8. **Packet 6.8 — Partial Execution & Resume Semantics (`unsql.runtime.resume`):**
   - Implemented `ResumeCoordinator` and `StepResumeStatus` explicitly tracking `already_completed`, `satisfied_by_inspection`, `ready_to_run`, `blocked_unknown`, and `blocked_dependency` (D-93).
   - Reconstructs execution plans after partial execution, verifying live postconditions via read-only queries before resuming failed or unknown steps.
   - Prohibits automatic unsafe retry of unknown-outcome mutations without verifiable postconditions (D-93, INV-04).
   - Prunes satisfied dependencies for remaining topological steps.
   - Evidence: `docs/evidence/phase-06/6.8-partial-resume.md`.

9. **Packet 6.9 — Approval Batching (`unsql.policy.batching`):**
   - Implemented `ApprovalBatcher`, `BatchApprovalRequest`, `BatchApprovalResponse`, and `BatchApprovalError`.
   - Supports grouping up to 20 statements (`MAX_BATCH_SIZE = 20`) sharing same risk class (`bounded_write` or `structural`), same connection, and same targets, with every statement shown in full (D-94).
   - Generates individual cryptographically bound `ApprovalRecord`s in `ApprovalBroker` for each statement upon approval (INV-07).
   - Strictly prohibits batching destructive or privileged statements (INV-07, D-94).
   - Evidence: `docs/evidence/phase-06/6.9-approval-batching.md`.

---

## Verification of Exit Criteria

| Exit Criterion | Verified By | Result |
|---|---|---|
| 1. Real SQLite multi-step request with dependencies reaches expected final state | `test_exit_criterion_1_real_sqlite_multistep_dependencies` | **PASS** |
| 2. Forced middle failure demonstrates transaction strategy as advertised | `test_exit_criterion_2_forced_middle_failure_transaction_strategy` | **PASS** |
| 3. Repair succeeds for fixable statement, stops at budget, cannot broaden scope | `test_exit_criterion_3_repair_lifecycle_and_scope_invariance` | **PASS** |
| 4. Every mutation/deletion has observed verification evidence | `test_exit_criterion_4_mutations_and_deletions_observed_verification` | **PASS** |
| 5. Cancellation tests distinguish rolled back, committed, and outcome-unknown states | `test_exit_criterion_5_cancellation_state_distinction` | **PASS** |
| 6. Failed or unknown dependencies block dependent steps from running | `test_exit_criterion_6_failed_or_unknown_dependencies_block_dependents` | **PASS** |
| 7. Grouped plan data is usable by future TUI without a second planning call | `test_exit_criterion_7_grouped_plan_data_usable_without_replan` | **PASS** |

All exit criteria integration tests verified on real SQLite database instances with zero mocking of database behaviors.
