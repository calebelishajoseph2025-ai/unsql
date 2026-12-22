# Phase 2 Implementation Plan — Deterministic Engine Core with SQLite

- **Goal:** Prove database behavior without AI and without unsafe public execution paths.
- **Run Order Position:** 2 of 25
- **Dependencies:** Phase 0 (Baseline), Phase 1 (Foundations)
- **Primary Invariants Enforced:** `INV-09` (Capabilities are explicit), `INV-13` (Cancellation is bounded and honest).

---

## Architecture & Work Packets

### Packet 2.1: Engine Capability Model
- **Objective:** Define explicit, strongly typed engine capability model capturing transaction, savepoint, DDL rollback, cancellation, parameter style, explain/preflight, identifier quoting, and programmable object capabilities (`preview_rollback_safe`, write observation, read-only transactions, server-side cursors, supported languages).
- **Files touched:**
  - `src/unsql/engines/capabilities.py`
  - `tests/unit/test_engine_capabilities.py`
- **Invariants touched:** `INV-09` (Capabilities are explicit).

---

### Packet 2.2: Engine Adapter Contract
- **Objective:** Define pure abstract adapter interface with typed inputs/outputs and structured error normalization: `connect()`, `disconnect()`, `health_check()`, `introspect()`, `execute_unit()`, `begin()`, `commit()`, `rollback()`, `create_savepoint()`, `rollback_savepoint()`, `release_savepoint()`, `cancel()`, `normalize_error()`.
- **Files touched:**
  - `src/unsql/engines/base.py`
  - `src/unsql/engines/__init__.py`
  - `tests/unit/test_engine_adapter_contract.py`
- **Invariants touched:** `INV-02`, `INV-09`, `INV-13`.

---

### Packet 2.3: SQLite Engine Adapter
- **Objective:** Implement the adapter contract for SQLite against in-memory and temporary file databases per D-73:
  - `isolation_level=None` with explicit transaction control.
  - Mandatory bootstrap PRAGMAs: `foreign_keys=ON`, `busy_timeout=5000` (D-73, D-77).
  - Read-only enforcement via URI `mode=ro` and `PRAGMA query_only=ON`.
  - Transaction atomicity modes (`BEGIN IMMEDIATE`).
- **Files touched:**
  - `src/unsql/engines/sqlite.py`
  - `tests/unit/test_sqlite_adapter.py`
- **Invariants touched:** `INV-09`, `INV-13`.

---

### Packet 2.4: Normalized Introspection & Fingerprinting
- **Objective:** Extract complete relational schema: tables, columns (with data types, nullable, defaults), primary keys, foreign keys (with `ON DELETE`/`ON UPDATE` actions per D-121), indexes (unique/non-unique), views, and triggers. Produce stable SHA-256 schema fingerprint (D-75).
- **Files touched:**
  - `src/unsql/engines/introspection.py`
  - `tests/unit/test_sqlite_introspection.py`
- **Invariants touched:** `INV-05`.

---

### Packet 2.5: Execution Primitives & Result Formatting
- **Objective:** Execute parameterized statements, format typed rows, enforce result row limits (1000 default) and cell size limits (64 KiB default per D-74), compute affected rows, duration_ms, and handle unobserved/outcome-unknown states.
- **Files touched:**
  - `src/unsql/engines/execution.py`
  - `tests/unit/test_engine_execution.py`
- **Invariants touched:** `INV-02`, `INV-10`.

---

### Packet 2.6: Deterministic Connection Guidance
- **Objective:** Generate shell-appropriate native client connection guidance (e.g. `sqlite3 <path>`) without exposing credentials by default.
- **Files touched:**
  - `src/unsql/engines/guidance.py`
  - `tests/unit/test_connection_guidance.py`
- **Invariants touched:** `INV-15`.

---

### Packet 2.7: Schema-Drift Support
- **Objective:** Compare two `SchemaSnapshot`s, detect added, removed, or modified tables, columns, indexes, triggers, or foreign key actions, and produce structured diff report.
- **Files touched:**
  - `src/unsql/engines/drift.py`
  - `tests/unit/test_schema_drift.py`
- **Invariants touched:** `INV-05`.

---

## Phase 2 Exit Criteria Verification
1. Real SQLite connect → introspect → parameterized execute → verify → disconnect passes.
2. Commit, rollback, savepoint failure, constraint failure, lock/busy behavior, and cancellation limitations are tested and documented.
3. Introspection matches direct database inspection for representative schemas.
4. Capability flags match observed SQLite behavior.
5. No AI/provider dependency exists in this phase.
