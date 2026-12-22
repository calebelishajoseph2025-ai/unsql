# Phase 5 Implementation Plan: Safe Single-Step Headless Vertical Slice

## Goal
Deliver the smallest complete, end-to-end product loop in headless mode before introducing multi-step planning and transactions:
User Intent → Router → Live Grounding → Model Proposal → Validator & Analyzer → Policy & Approval → Execution Gateway → Postcondition Verification → Turn Result & Audit.

---

## Packet Dependency Map

```
5.1 (Router & Intent Classification)
  │
  ▼
5.2 (Live Grounding & Schema Capture)
  │
  ▼
5.3 (Single-Step Plan Proposal)
  │
  ▼
5.4 (SQL Statement Proposal & Static Analysis)
  │
  ▼
5.5 (Application Orchestration & Event Wiring)
  │
  ▼
5.6 (Headless Approval, Verification & Turn Result)
  │
  ▼
5.7 (Educational & Connection Guidance Non-Execution Paths)
```

---

## Work Packets

### Packet 5.1: Router & Intent Classification
- **Objective:** Deterministic classification of user inputs into commands, educational questions, connection guidance, schema questions, data reads, and mutations; conservative clarification on ambiguous intent (INV-04, D-88).
- **Files touched:**
  - `src/unsql/runtime/router.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_router.py`
- **Invariants touched:** `INV-04`.

---

### Packet 5.2: Live Grounding
- **Objective:** Capture live schema snapshot and engine capabilities before any database-affecting planning; compute schema fingerprint for drift detection (INV-05, D-70).
- **Files touched:**
  - `src/unsql/runtime/grounding.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_grounding.py`
- **Invariants touched:** `INV-05`.

---

### Packet 5.3: Single-Step Plan Proposal
- **Objective:** Model prompt generation and structured extraction of a validated single-step `Plan` containing purpose, targets, preconditions, postconditions, and category (D-87, D-90).
- **Files touched:**
  - `src/unsql/runtime/planner.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_single_step_planner.py`
- **Invariants touched:** `INV-01`, `INV-04`.

---

### Packet 5.4: SQL Proposal & Static Analysis
- **Objective:** Produce structured `StatementProposal` matching the single step plan; analyze through `SQLAnalyzer` and `RiskClassifier`; verify targets exist in live schema (INV-04, INV-05, D-20, D-80).
- **Files touched:**
  - `src/unsql/runtime/planner.py`
  - `tests/unit/test_sql_proposal.py`
- **Invariants touched:** `INV-04`, `INV-05`, `INV-06`.

---

### Packet 5.5: Application Orchestration & Event Wiring
- **Objective:** `SessionOrchestrator` driving turn lifecycle state transitions, event bus dispatch, context tracking, and gateway routing (INV-02, INV-10, D-14, D-31).
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_orchestrator.py`
- **Invariants touched:** `INV-02`, `INV-10`.

---

### Packet 5.6: Headless Approval, Verification & Turn Result
- **Objective:** Headless approval broker injection, read-back postcondition verification execution, audit event emission, and structured `TurnResult` assembly (INV-07, INV-11, D-21, D-92).
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `tests/unit/test_orchestrator_execution.py`
- **Invariants touched:** `INV-07`, `INV-11`.

---

### Packet 5.7: Educational & Connection Guidance Non-Execution Paths
- **Objective:** Educational inquiries answered via LLM with zero engine calls; connection errors routed through native deterministic connection guidance without execution (INV-01, D-105).
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `tests/unit/test_educational_path.py`
- **Invariants touched:** `INV-01`.
