# Phase 18 — Oracle and PL/SQL Plan

**Goal:** Add Oracle Database with PL/SQL support that is honest about what Oracle cannot roll back or observe. Decisions: D-131 to D-134, D-145, D-150, D-163, D-165.

## Core Security & Architecture Invariants

1. **Safety on the Owner's Systems (D-163, D-165, AGENTS.md rule 8):**
   - Connect via `UNSQL_TEST_ORACLE_DSN` in `tests/docker/.env` to dedicated test user (`UNSQL_TEST`) on pluggable database (`FREEPDB1`).
   - Refuse privileged accounts (`SYS`, `SYSTEM`). Start NO Oracle container.
   - Act only inside `UNSQL_TEST`'s own schema. Never create users, grants, roles, or tablespaces.
   - Database-native denial with fixture users `unsql_ro` and `unsql_rw` if present; if missing, record Evidence pending with exact owner SQL.

2. **Honest Capability Truth (D-132, INV-08):**
   - `ddl_rollback: False` (Oracle DDL commits implicitly).
   - `preview_rollback_safe: False`.
   - Never run previews on Oracle. Executions are labelled `unobserved` and require typed confirmation (D-123).
   - Multi-step plans containing DDL are `per_step` atomicity only.
   - Read enforcement: read queries run after `SET TRANSACTION READ ONLY`.

3. **PL/SQL Unit Constraints (D-133, INV-08):**
   - Generated units always specify `AUTHID CURRENT_USER` (without it, units run with owner's rights and are class `privileged`).
   - Generated code contains zero autonomous transactions, dynamic SQL (`EXECUTE IMMEDIATE`), or transaction control (`COMMIT`, `ROLLBACK`).
   - Stored units analyzed via PL/SQL lexer from `ALL_SOURCE`. Units committing independently require typed confirmation.
   - Compile verification: post-create check against `USER_ERRORS` and `STATUS`. Units with errors are marked `verification_failed`.
   - Dependent invalidation: `ALL_DEPENDENCIES` previewed before replacement.
   - `DBMS_OUTPUT` captured via `GET_LINES`, capped, and secret-redacted.

4. **Layer Boundaries & Fallbacks (D-134, D-154):**
   - Concrete adapter in `src/unsql/engines/oracle.py` (Rank 2).
   - If instance unreachable, contract tests run against mock/unit doubles, and real-engine criteria are recorded as Evidence pending.

---

## Packet Breakdown

### Packet 18.1 — Oracle Verification Spike
- Reproduce D-145 items: `oracledb` thin mode verification, reachable instance probe, `DBMS_OUTPUT`, `DBMS_SQL.PARSE` on DML, `SET TRANSACTION READ ONLY`, implicit commit on DDL, sqlglot block behavior.
- Record evidence or pending note in `docs/evidence/phase-18/18.1-oracle-spike.md`.

### Packet 18.2 — Connection and Secrets
- Easy Connect and service name connections (`user:pass@host:port/service_name`).
- Declare optional `oracle` extra (`oracledb`) in `pyproject.toml` per D-131, D-150.
- Secret reference resolution (D-33): `env:VAR` and `keyring:KEY` support.

### Packet 18.3 — Adapter Contract Suite
- Implement `OracleEngineAdapter` in `src/unsql/engines/oracle.py` satisfying `EngineAdapter` protocol.
- Run engine contract test suite against Oracle adapter.

### Packet 18.4 — Schema Introspection
- Introspect `ALL_*` dictionary views limited to connected schema: tables, columns, constraints, indexes, triggers, routines, packages, types, sequences, synonyms, materialized views.
- Compute stable object fingerprints and schema fingerprint.

### Packet 18.5 — Oracle Analysis & Lexing
- sqlglot `oracle` dialect for plain SQL.
- PL/SQL lexer and outline for procedural blocks (D-119).
- Identifier folding: unquoted identifiers fold to UPPERCASE.
- Denied construct definitions (`denied_oracle.toml`) and builtin function catalog (`functions_oracle.toml`).

### Packet 18.6 — Capability Truth Tests
- Verify `ddl_rollback=False` and `preview_rollback_safe=False`.
- Verify plans containing DDL force `per_step` atomicity and reject rollback assumptions.

### Packet 18.7 — PL/SQL Execution & Verification Path
- Anonymous blocks, calls, package creation (spec + body as single multi-statement step).
- `AUTHID CURRENT_USER` enforcement.
- Compile error checking via `USER_ERRORS` and `ALL_DEPENDENCIES` analysis.
- `DBMS_OUTPUT` capture via `DBMS_OUTPUT.GET_LINES`.

### Packet 18.8 — Privileges and Tagging
- `unsql_ro` read-only user and `unsql_rw` user verification.
- Session client identifier and action tagging via `DBMS_APPLICATION_INFO`.

### Packet 18.9 — Import & Export Conformance
- Phase 9 data movement conformance on Oracle.

### Packet 18.10 — Benchmark, Unsupported Documentation & Exit Gate
- Oracle benchmark suite cases.
- Record any unsupported edge cases in `docs/phase18/unsupported.md`.
- Phase 18 exit criteria verification.
