# Phase 17 Implementation Plan: Advanced SQL and Programmable Objects (SQLite and PostgreSQL)

## Overview
**Phase:** 17 of 25 (Run Order: 0, 1, 2, 3, 4, 5, 6, 7, 17, 8, 9, 19, 10, 11, 18, 12, 13, 20, 21, 22, 23, 24, 14, 15, 16)  
**Goal:** Enable UNSQL to run advanced SQL and safely handle triggers, functions, procedures, anonymous blocks, and cursors inside bodies, through the single execution gateway, with containment that does not depend on trusting model-generated code (Decisions D-117 through D-130).

---

## Invariant Allocations
- `INV-16` (Analysis of procedural code is advisory and deny-only): Procedural AST inspection is fail-closed and deny-only; runtime isolation and observation are primary containment.
- `INV-07` (Destructive operations always require fresh explicit approval): Programmable executions and replacements require fresh approval with full source diff and preview evidence.
- `INV-02` (One execution gateway): All programmable statements route strictly through `ExecutionGateway`.
- `INV-05` (Live grounding): Fresh catalog introspection of triggers, routines, sequences, types, and domains with SHA-256 source hashing.
- `INV-09` (Explicit capabilities): Engine capabilities truthfully declare supported procedural languages (`["sql"]` for SQLite, `["sql", "plpgsql"]` for PostgreSQL).

---

## Work Packets in Dependency Order

### 1. Packet 17.1: Verification Spike (D-119, D-122, D-124, D-125, D-145 items 3-6)
- **Objective:** Verify and reproduce live engine behaviors on PostgreSQL and SQLite:
  - `pg_stat_xact_all_tables` transaction-local delta observation and counter behavior (D-122).
  - `BEGIN READ ONLY` containment blocking writes from functions declared `STABLE` that invoke `VOLATILE` writers (D-124).
  - PL/pgSQL compile-time syntax rejection versus run-time reference resolution (D-125).
  - `psycopg` notice handlers capturing `RAISE NOTICE` outputs.
  - `sqlite3.complete_statement` behavior on triggers and semicolons (D-119).
- **Files touched:**
  - `docs/evidence/phase-17/17.1-verification-spike.md`
  - `docs/DECISIONS.md` (Update D-145 items 3, 4, 5, 6 to Verified)

### 2. Packet 17.2: Custom Lexers for Procedural Languages (D-119)
- **Objective:** Implement deterministic lexical scanners that never raise exceptions:
  - `PLpgSQLLexer`: Scans PostgreSQL PL/pgSQL token streams, preserving comments (`--`, `/* */`), dollar-quoting (`$$`, `$tag$`), and block delimiters.
  - `PLSQLLexer`: Shared Oracle PL/SQL lexer interface for blocks, ready for Phase 18.
  - `SQLiteTriggerLexer`: Scans SQLite trigger statements ensuring `BEGIN ... END;` boundaries remain intact.
  - Hypothesis property tests asserting token stream completeness and crash immunity.
- **Files touched:**
  - `src/unsql/sql/lexers/`
  - `tests/unit/test_procedural_lexers.py`

### 3. Packet 17.3: Snapshot Extension and Programmable Catalog Introspection (D-121)
- **Objective:** Extend schema introspection to catalog all programmable database objects:
  - SQLite: Triggers (`sqlite_master`), views.
  - PostgreSQL: Triggers (`pg_trigger`), routines/functions/procedures (`pg_proc`), sequences (`pg_class`), custom types/domains (`pg_type`), materialized views.
  - Deterministic SHA-256 source hashing and drift detection.
- **Files touched:**
  - `src/unsql/domain/contracts.py`
  - `src/unsql/engines/postgres.py`
  - `src/unsql/engines/sqlite.py`
  - `tests/unit/test_programmable_introspection.py`

### 4. Packet 17.4: Outline Analyzer and Denied Construct Files (D-119, D-120)
- **Objective:** Structural outline extraction and deny-only pattern enforcement:
  - TOML definitions: `denied_sqlite.toml`, `denied_postgres.toml`, `denied_oracle.toml`.
  - Block dynamic SQL (`EXECUTE ...`, `DBMS_SQL`), autonomous transaction escapes, unwhitelisted procedural languages (`plpython`, `plperl`), and untrusted file/network access.
- **Files touched:**
  - `src/unsql/sql/denied_sqlite.toml`
  - `src/unsql/sql/denied_postgres.toml`
  - `src/unsql/sql/denied_oracle.toml`
  - `src/unsql/sql/outline_analyzer.py`
  - `tests/unit/test_outline_analyzer.py`

### 5. Packet 17.5: Classes, Classifier, and Advanced SQL Statement Kinds (D-117, D-121, D-124, D-126)
- **Objective:**
  - Add programmable risk classes: `ProgrammableExecution` and `ProgrammableDefinition`.
  - Trigger and cascade analysis checking for recursive triggers.
  - Author `docs/phase17/statement-kinds.md` with exhaustive table of statement kinds and clauses, with 1 unit test per row.
- **Files touched:**
  - `src/unsql/domain/contracts.py`
  - `src/unsql/policy/classifier.py`
  - `docs/phase17/statement-kinds.md`
  - `tests/unit/test_statement_kinds.py`

### 6. Packet 17.6: Preview Run and Write Observation (D-122)
- **Objective:**
  - PostgreSQL: Transaction-local `pg_stat_xact_all_tables` before/after deltas inside rolled-back preview. Invalidate on counter resets or negative deltas.
  - SQLite: Static write set analysis with row-count confirmation.
  - Schema fingerprint baseline comparison before and after preview to detect DDL effects.
- **Files touched:**
  - `src/unsql/runtime/preview.py`
  - `tests/integration/test_programmable_preview.py`

### 7. Packet 17.7: Execution Path for Programmable Units (D-123)
- **Objective:**
  - Secure invocation of `CALL`, `DO`, and volatile UDFs.
  - Enforce declared write sets: rollback on undeclared writes or schema drift.
  - Output capture: `RAISE NOTICE` on PostgreSQL, notice listener integration, runtime execution cap.
- **Files touched:**
  - `src/unsql/runtime/orchestrator.py`
  - `tests/integration/test_programmable_execution.py`

### 8. Packet 17.8: Definition Path for Triggers and Routines (D-125)
- **Objective:**
  - `CREATE` and `CREATE OR REPLACE` of triggers, routines, and views with diff approval.
  - Old source capture and syntax compile checks before execution.
  - Re-introspection verification confirming creation and hash match.
  - Strict typed name drops for cleanup.
- **Files touched:**
  - `src/unsql/runtime/definitions.py`
  - `tests/integration/test_programmable_definitions.py`

### 9. Packet 17.9: Function Pinning (`/trust-function`) (D-124)
- **Objective:**
  - Support `/trust-function <schema.name>` binding cryptographic source hash in user-global config only.
  - Reject project-local config pinning to prevent supply-chain repo tampering.
  - Invalidate trust when underlying routine source changes.
- **Files touched:**
  - `src/unsql/config/pinning.py`
  - `tests/unit/test_function_pinning.py`

### 10. Packet 17.10: Router and Planner Extensions (D-129)
- **Objective:**
  - Add sixth route: `programmable` route in `ModelRouter`.
  - Prefer set-based SQL when possible; propose programmable constructs only on explicit request.
  - Version-aware prompt templates including declared write sets and language attributes.
- **Files touched:**
  - `src/unsql/ai/router.py`
  - `src/unsql/ai/prompts.py`
  - `tests/unit/test_programmable_planning.py`

### 11. Packet 17.11: Engine-Native Command Equivalents (D-127, D-128)
- **Objective:**
  - Implement deterministic inspection commands: `/describe`, `/tables`, `/triggers`, `/routines`, `/sequences`, `/source`, `/errors`, `/explain`, `/more`, `/prev`.
  - Ensure commands consume only structured catalog snapshot data without arbitrary shell/script execution.
- **Files touched:**
  - `src/unsql/runtime/commands.py`
  - `tests/unit/test_introspection_commands.py`

### 12. Packet 17.12: Adversarial Suite for Programmable Code (INV-07, INV-12, INV-16, INV-17)
- **Objective:**
  - Comprehensive adversarial test suite covering dynamic SQL, transaction control escapes, untrusted procedural languages, undeclared writes, `STABLE` write loopholes, `SET LOCAL` escapes, and stale approvals.
- **Files touched:**
  - `tests/adversarial/test_programmable_adversarial.py`

### 13. Packet 17.13: Parser-Differential Extension (D-106)
- **Objective:**
  - Extend the differential corpus with at least 100 programmable statements compared against real engines.
  - Enforce zero read misclassifications for statements that produce write side effects.
- **Files touched:**
  - `tests/differential/test_programmable_differential.py`
  - `docs/evidence/phase-17/17.13-parser-differential.md`

---

## Exit Criteria
1. An audit-trail trigger, a cursor-loop procedure inside its declared write set, and a window-plus-recursive-CTE query each work end to end on SQLite or PostgreSQL as applicable, from a natural-language request.
2. A procedure that writes outside its declared set is rolled back and reported, never committed.
3. No programmable statement reaches an engine except through the gateway.
4. Every D-145 item for this phase is Verified or Revised with its fallback applied.
5. The adversarial suite and the parser-differential extension pass.
6. `docs/phase17/statement-kinds.md` has a passing test for every row.
