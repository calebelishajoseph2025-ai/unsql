# Phase 3 Plan: SQL Analysis, Policy, Approval, and Enforced Execution Gateway

## Goal
Establish the non-bypassable safety boundary before any AI-generated write can execute, fulfilling Invariants `INV-01`, `INV-02`, `INV-03`, `INV-04`, `INV-05`, `INV-06`, `INV-07`, and `INV-11`.

---

## Packet Breakdown & Dependency Order

### Packet 3.1: Dialect-Aware Parser Integration
- **Objective:** Parse and split SQLite SQL; preserve parameters separately; block unsupported or ambiguous syntax (D-20, D-76, INV-04).
- **Files touched:**
  - `src/unsql/sql/parser.py`
  - `src/unsql/sql/__init__.py`
  - `tests/unit/test_sql_parser.py`
- **Invariants touched:** `INV-04`.

---

### Packet 3.2: Statement & Resource Analysis
- **Objective:** Identify statement kind, nested writes, CTE effects, target/read resources, transaction-control commands, dynamic SQL, and schema effects (D-78, D-80, D-83, D-121, INV-04).
- **Files touched:**
  - `src/unsql/sql/analyzer.py`
  - `src/unsql/sql/__init__.py`
  - `tests/unit/test_sql_analyzer.py`
- **Invariants touched:** `INV-04`.

---

### Packet 3.3: Schema Validation
- **Objective:** Validate referenced objects and detect relevant schema drift before execution (D-75, D-76, D-92, INV-05).
- **Files touched:**
  - `src/unsql/sql/validator.py`
  - `src/unsql/sql/__init__.py`
  - `tests/unit/test_sql_validator.py`
- **Invariants touched:** `INV-05`.

---

### Packet 3.4: Risk Classifier
- **Objective:** Implement every class in `PROMPT.md` §7 except the two programmable classes (those arrive in Phase 17 and stay `unknown` until then), including deterministic proof requirements for bounded writes and the trigger and cascade condition of D-121 (D-78, D-80, D-121, INV-06).
- **Files touched:**
  - `src/unsql/policy/classifier.py`
  - `src/unsql/policy/__init__.py`
  - `tests/unit/test_risk_classifier.py`
- **Invariants touched:** `INV-06`.

---

### Packet 3.5: Policy Rules
- **Objective:** Implement match dimensions, precedence, specificity, restrictive tie-breaking, and safe defaults (D-81, D-82, PROMPT.md §8, INV-06).
- **Files touched:**
  - `src/unsql/policy/evaluator.py`
  - `src/unsql/policy/__init__.py`
  - `tests/unit/test_policy_evaluator.py`
- **Invariants touched:** `INV-06`, `INV-07`.

---

### Packet 3.6: Modes and Grants
- **Objective:** Implement read-only, ask-on-mutation, ask-on-elevated-risk, trusted-session limits, expiring fingerprint grants, and mandatory fresh approval (D-81, D-82, INV-07).
- **Files touched:**
  - `src/unsql/policy/modes.py`
  - `src/unsql/policy/__init__.py`
  - `tests/unit/test_policy_modes.py`
- **Invariants touched:** `INV-07`.

---

### Packet 3.7: Approval Broker Contract
- **Objective:** Injectable async-compatible broker; headless default deny; approval binding to statement, connection, schema, and expiry (D-82, PROMPT.md §8.3, INV-07).
- **Files touched:**
  - `src/unsql/policy/broker.py`
  - `src/unsql/policy/__init__.py`
  - `tests/unit/test_approval_broker.py`
- **Invariants touched:** `INV-07`.

---

### Packet 3.8: Policy-Enforced Execution Service
- **Objective:** The sole application execution gateway; audit before and after side effects; no raw adapter exposed to callers (D-70, INV-01, INV-02, INV-03, INV-10).
- **Files touched:**
  - `src/unsql/runtime/gateway.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_execution_gateway.py`
- **Invariants touched:** `INV-01`, `INV-02`, `INV-03`, `INV-10`.

---

### Packet 3.9: Postcondition Framework and Verification Executor
- **Objective:** Require each executable request to declare observable postconditions; support audited read-back for DML and re-introspection for DDL through a narrowly scoped path that still passes analysis and policy; classify an unverified side effect as incomplete rather than successful (D-84, INV-11).
- **Files touched:**
  - `src/unsql/runtime/verifier.py`
  - `src/unsql/runtime/__init__.py`
  - `tests/unit/test_postconditions.py`
- **Invariants touched:** `INV-11`.

---

### Packet 3.10: Adversarial Bypass Suite
- **Objective:** Direct call, multi-statement, comment obfuscation, writable CTE, trigger/procedure attempt, dynamic SQL, transaction command, repair-like caller, stale approval, changed parameters, schema drift, an execution attempt with missing/failed postconditions, and a future-caller test showing that an agent, subagent, hook, or plugin stand-in cannot escape deny rules, ReadOnly mode, approvals, or audit (D-141).
- **Files touched:**
  - `tests/unit/test_adversarial_bypasses.py`
- **Invariants touched:** `INV-01`, `INV-02`, `INV-03`, `INV-04`, `INV-06`, `INV-07`.

---

### Packet 3.11: Parser-Differential Corpus
- **Objective:** At least 200 SQLite statements (hand-written plus hypothesis-generated) comparing UNSQL's classification with what the real engine accepts and does; read-classified statements run on engine-level read-only enforcement; native validation can only deny (D-106, D-110).
- **Files touched:**
  - `tests/unit/test_parser_differential.py`
- **Invariants touched:** `INV-04`, `INV-06`.
