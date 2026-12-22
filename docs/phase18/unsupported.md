# Oracle 26ai / PL/SQL Unsupported Gaps & Architectural Constraints

**Phase:** Phase 18 — Oracle and PL/SQL  
**Decisions:** D-123, D-131, D-132, D-133, D-134, D-145, D-163  
**Date:** 2026-11-08  

This document records all discovered Oracle Database limitations, unsupported behaviors, and capability gaps, fulfilling the honest capability truth contract of D-134.

---

## 1. Non-Transactional DDL (Implicit Commit)
- **Engine Behavior:** In Oracle Database, every DDL statement (`CREATE`, `ALTER`, `DROP`, `TRUNCATE`) automatically executes an implicit `COMMIT` before and after the DDL operation.
- **UNSQL Handling:**
  - `ConnectionCapabilities.transactional_ddl = False`
  - `ConnectionCapabilities.preview_rollback_safe = False`
  - Multi-step plans containing any DDL are rejected under `all_or_nothing` atomicity; the planner and transaction coordinator enforce `per_step` atomicity only (INV-08, D-132).
  - Preview execution is skipped entirely on Oracle.

## 2. Unobserved Execution Boundary
- **Engine Behavior:** Oracle does not expose lightweight, zero-overhead transaction-scoped row mutation counters equivalent to PostgreSQL's `pg_stat_xact_all_tables`.
- **UNSQL Handling:**
  - `ConnectionCapabilities.write_observation = False`
  - All executions on Oracle are labeled `unobserved` and require explicit operator confirmation before execution (D-123, D-132).

## 3. Procedural Definer's Rights Privilege Escalation
- **Engine Behavior:** PL/SQL procedures, functions, and packages created without `AUTHID CURRENT_USER` execute with the privileges of the object owner (definer's rights). If invoked by a lower-privileged session, this presents a privilege escalation vector.
- **UNSQL Handling:**
  - Analyzers inspect procedural ASTs and `ALL_SOURCE`.
  - Generated code enforces `AUTHID CURRENT_USER`.
  - Stored units lacking `AUTHID CURRENT_USER` are classified as `privileged` (requiring typed confirmation under D-123).

## 4. Read-Only Transaction SCN Granularity (`ORA-01466`)
- **Engine Behavior:** Executing `SET TRANSACTION READ ONLY` immediately following a DDL operation in another transaction within the same second may trigger `ORA-01466: unable to read data - table definition has changed` because Oracle dictionary object timestamps have a coarse 1-3 second granularity in `OBJ$`.
- **UNSQL Handling:**
  - Transaction coordinator enforces that DDL steps commit and advance SCN prior to starting subsequent read-only verification transactions.

## 5. Lexical & Datatype Nuances
- **`TEXT` Type Non-Existence:** Oracle lacks a native `TEXT` datatype. Schema inference maps logical `TEXT` to `VARCHAR2(4000)`.
- **Quoted Identifiers & Case Sensitivity:** Unquoted identifiers fold to UPPERCASE in the Oracle data dictionary. Double-quoted identifiers preserve exact casing (e.g. `"my_table"` creates a lowercase table inaccessible via unquoted `my_table`).
- **Package Specifications vs Bodies:** Package definitions require separate specification (`CREATE PACKAGE`) and implementation (`CREATE PACKAGE BODY`) compilation units.

## 6. Privileged Account Rejection
- **Engine Behavior:** Connecting with `SYS`, `SYSTEM`, `SYSDBA`, or `SYSOPER` credentials gives full database administration access.
- **UNSQL Handling:**
  - Fail-closed validation rejects privileged usernames in `parse_oracle_dsn`, ensuring safe execution restricted to dedicated test schemas (`UNSQL_TEST`).
