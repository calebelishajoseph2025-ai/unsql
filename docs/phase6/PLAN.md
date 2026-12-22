# Phase 6 Implementation Plan: Multi-Step Orchestration, Transactions, Repair, and Cancellation

## Goal
Scale the safe vertical slice to multi-step dependency-aware plans, transaction coordination (`all_or_nothing` vs `per_step`), postcondition verification, bounded repair loops, cancellation, and partial-execution semantics without losing control or truthfulness (D-91, D-92, D-93, D-94, INV-12).

---

## Packet Dependency Map

```
6.1 (Plan DAG & Dependency Validation)
  │
  ▼
6.2 (Plan Static Validation & Atomicity Gate)
  │
  ▼
6.3 (Ready-Step Execution Loop & State Progression)
  │
  ▼
6.4 (Transaction Coordinator & Projected Schema Baseline - D-91)
  │
  ▼
6.5 (Multi-Step Postcondition Verifier & Result Invalidation)
  │
  ▼
6.6 (Bounded Repair Loop & Re-Approval Budget - INV-12, D-90)
  │
  ▼
6.7 (Cancellation at Safe Boundaries & Honest Unknown Outcomes - D-93)
  │
  ▼
6.8 (Partial Execution & Resume Semantics - D-93)
  │
  ▼
6.9 (Approval Batching for Same-Risk Actions - D-94)
```

---

## Work Packets

### Packet 6.1: Plan DAG & Result References
- **Objective:** Plan DAG modeling with stable step IDs, explicit dependencies (`depends_on`), cycle detection, result references `{"ref": "<step_id>.<column>[<row>]"}`, plan step groups, and plan length/complexity limits (D-92).
- **Files touched:**
  - `src/unsql/runtime/planner.py`
  - `src/unsql/domain/contracts.py`
  - `tests/unit/test_plan_dag.py`
- **Invariants touched:** `INV-04`, `INV-05`.

### Packet 6.2: Plan Static Validation & Atomicity Gate
- **Objective:** Deterministic plan validator rejecting missing dependencies, ungrounded targets, cycle graphs, ambiguous references, and unsupported atomicity (D-91).
- **Files touched:**
  - `src/unsql/runtime/validator.py`
  - `tests/unit/test_plan_validator.py`
- **Invariants touched:** `INV-04`, `INV-06`.

### Packet 6.3: Ready-Step Execution Loop & Invalidation
- **Objective:** Topological execution loop executing only dependency-ready steps; cascade-invalidation of dependent steps upon step failure or unknown outcome (D-91, D-92).
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `tests/unit/test_ready_step_execution.py`
- **Invariants touched:** `INV-02`, `INV-04`, `INV-11`.

### Packet 6.4: Transaction Coordinator & Projected Schema Baseline
- **Objective:** Coordinate transaction strategies (`all_or_nothing` with savepoints and pre-execution projection vs `per_step` short transactions) (D-91).
- **Files touched:**
  - `src/unsql/runtime/transactions.py`
  - `src/unsql/runtime/gateway.py`
  - `tests/unit/test_transaction_coordinator.py`
- **Invariants touched:** `INV-02`, `INV-03`.

### Packet 6.5: Multi-Step Postcondition Verifier
- **Objective:** Verify postconditions across multi-step mutations, DDL schema alterations, deletions, and derived-result validation (INV-11, D-84).
- **Files touched:**
  - `src/unsql/runtime/verification.py`
  - `tests/unit/test_multistep_verification.py`
- **Invariants touched:** `INV-11`.

### Packet 6.6: Bounded Repair Loop & Scope Preservation
- **Objective:** Implement scoped repair loop with per-step and per-turn repair budgets; strict enforcement that repaired statements re-enter full analysis and policy approval without scope broadening (INV-12, D-90).
- **Files touched:**
  - `src/unsql/runtime/repair.py`
  - `src/unsql/runtime/orchestrator.py`
  - `tests/unit/test_bounded_repair.py`
- **Invariants touched:** `INV-04`, `INV-12`.

### Packet 6.7: Cancellation at Safe Boundaries
- **Objective:** Enforce cancellation checks before model calls, before execution, between steps, and during driver waits; honestly report `outcome_unknown` when connection is severed mid-write (INV-13, D-93).
- **Files touched:**
  - `src/unsql/runtime/cancellation.py`
  - `tests/unit/test_cancellation.py`
- **Invariants touched:** `INV-13`.

### Packet 6.8: Partial Execution & Resume Semantics
- **Objective:** Deterministic partial result recording and explicit non-automatic resume logic; re-evaluating postconditions via read-only queries before resuming failed/unknown steps (D-93).
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `tests/unit/test_resume_semantics.py`
- **Invariants touched:** `INV-04`, `INV-11`.

### Packet 6.9: Approval Batching
- **Objective:** Batch same-risk, same-scope, same-connection write operations (up to 20 statements); strictly prohibit batching of destructive or privileged statements (D-94).
- **Files touched:**
  - `src/unsql/policy/batching.py`
  - `tests/unit/test_approval_batching.py`
- **Invariants touched:** `INV-06`, `INV-07`.

---

## Exit Criteria
1. A real SQLite multi-step request with dependencies reaches the exact expected final state.
2. A forced middle failure demonstrates the selected transaction strategy exactly as advertised.
3. Repair succeeds for a fixable statement, stops at budget for an unfixable statement, and cannot broaden scope without new approval.
4. Every mutation/deletion has observed verification evidence.
5. Cancellation tests distinguish rolled back, committed, and outcome-unknown states.
6. Failed or unknown dependencies do not allow dependent steps to run.
7. Grouped plan data is usable by future TUI without a second planning call.
