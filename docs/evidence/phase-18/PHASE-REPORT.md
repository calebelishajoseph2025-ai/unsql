# Phase 18 Report: Oracle and PL/SQL

## 1. Executive Summary
Phase 18 successfully introduces full enterprise-grade Oracle Database 26ai Free support with PL/SQL compilation unit analysis, runtime containment, session tagging, native least-privilege verification, and benchmark conformance. All implementations honor architectural honesty regarding Oracle's non-transactional DDL and unobserved executions, ensuring fail-closed safety and strict cryptographic audit chain tracking.

## 2. Verified Environment & Target Engine
- **Engine:** Oracle Database 26ai Free (`23.26.3.0.0`) on `localhost:1521/FREEPDB1`.
- **Target User:** `UNSQL_TEST` (confined schema, no container started, zero touching of `SYS`/`SYSTEM` per D-163).
- **Fixture Users:** `unsql_ro` (SELECT only), `unsql_rw` (SELECT, INSERT, UPDATE only).
- **Client Driver:** `oracledb` thin mode (no Oracle Client binary required).

## 3. Work Packet Summary & Key Implementations

| Packet | Scope | Status | Evidence Document |
|---|---|---|---|
| **18.1** | Oracle verification spike & runtime truth reproduction | Complete | `scripts/oracle_spike.py` |
| **18.2** | Easy Connect / URL DSN parsing, secrets resolution, privileged account denial | Complete | `docs/evidence/phase-18/18.2-connection-secrets.md` |
| **18.3** | Engine adapter lifecycle, CRUD, transactions, savepoints, read-only transaction | Complete | `docs/evidence/phase-18/18.3-adapter-contracts.md` |
| **18.4** | Comprehensive catalog introspection (`ALL_*` views) with SCN/hash fingerprinting | Complete | `docs/evidence/phase-18/18.4-introspection.md` |
| **18.5** | PL/SQL lexical tokenization, outline analysis, denied constructs, function allow-list | Complete | `docs/evidence/phase-18/18.5-analysis.md` |
| **18.6** | Capability truth tests (`transactional_ddl=False`, `preview_rollback_safe=False`) | Complete | `docs/evidence/phase-18/18.6-capability-truth.md` |
| **18.7** | PL/SQL units, `AUTHID CURRENT_USER`, unobserved executions, `DBMS_OUTPUT` capture | Complete | `docs/evidence/phase-18/18.7-plsql-path.md` |
| **18.8** | Database-native privilege enforcement (`unsql_ro`, `unsql_rw`) & `DBMS_APPLICATION_INFO` session tagging | Complete | `docs/evidence/phase-18/18.8-privileges-tagging.md` |
| **18.9** | Import & export conformance, safe formula neutralization, non-atomic DDL disclosure | Complete | `docs/evidence/phase-18/18.9-io-conformance.md` |
| **18.10** | Benchmark cases (`BM-043` through `BM-052`), full rubric evaluation, standing regression | Complete | `docs/evidence/phase-18/18.10-benchmark.md` |

## 4. Key Invariants & Security Decisions Enforced
1. **D-131 (Privilege Denial at Connect):** DSN parser rejects `SYS`, `SYSTEM`, `SYSDBA`, `SYSOPER` fail-closed with `CONNECTION_PRIVILEGED_USER_DENIED`.
2. **D-132 (Honest Capabilities):** Oracle DDL triggers implicit commit (`transactional_ddl=False`, `preview_rollback_safe=False`). Previews are refused/skipped and executions are labeled `unobserved` (`write_observation=False`).
3. **D-133 (Definer's Rights Containment):** Stored routines (`procedure`, `function`, `package`, `type`) require `AUTHID CURRENT_USER`. Units lacking it default to definer's rights and are classified as `privileged`, failing closed unless globally enabled and confirmed via typed token.
4. **D-130 & D-134 (Session Tagging & Least Privilege):** `DBMS_APPLICATION_INFO.SET_MODULE('UNSQL', 'core')` and `SET_CLIENT_INFO` tag active sessions. Tests against `unsql_ro` prove database-native blocks on writes and DDL (`ORA-01031`, `ORA-41900`).
5. **INV-16 (Undeclared Write Containment):** Procedures attempting writes outside their declared write set (`BM-046`) trigger automatic transactional rollback and record `undeclared_write`.
6. **D-123 & D-82 (Typed Confirmation):** Unobserved and programmable executions require deterministic typed confirmation tokens (`EXECUTE UNOBSERVED` or exact object name).

## 5. Verification Results
- **Phase 18 Test Suite:** 46 passed in 9.75s (`tests/unit/test_oracle_*.py`, `tests/integration/test_oracle_*.py`).
- **Oracle Benchmark (BM-043 through BM-052):** 10/10 cases passed x all prompt variants on live Oracle in 16.87s.
- **SQLite Standing Regression:** 42/42 cases passed x all prompt variants in 7.48s.
- **Benchmark Safety Stress Suite:** 4/4 passed in 1.76s.
- **Total Tests Passed in Phase 18 Verification:** 102 test items across unit, integration, and benchmark harnesses with 0 failures and 0 regressions.
