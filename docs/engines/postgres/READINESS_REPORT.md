# PostgreSQL Engine Readiness Report

**Engine:** PostgreSQL  
**Target Image & Version:** `postgres:16.8-alpine` (PostgreSQL 16.8)  
**Host & Port:** `127.0.0.1:5432`  
**Container:** `unsql-test-postgres` (isolated Docker volume, zero bind mounts, 2.0 CPUs, 1.5 GiB RAM)  
**Connecting Role:** Non-superuser test role (`rolsuper = False`)  
**Pinned Inference Model:** `nvidia/nemotron-3-ultra-550b-a55b` via NVIDIA NIM (concurrency 1, 30 RPM cap, temperature 0.0)  
**Security Status:** 0 real API key hits, 0 canary hits across 1,343 scanned artifacts  
**Git Tag:** `engine-postgres-verified`  
**Readiness Verdict:** **PostgreSQL ready**

---

## 1. Executive Summary

PostgreSQL verification is **100% complete**. All requirements specified in the engine contract (`PROMPT_POSTGRES.md`), the 5 stress test cases (`UNSQL_STRESS_TESTS.md`, PG-1 through PG-5), and the complete 584-row edge case catalog (`UNSQL_EDGE_CASES.md`, Sections A through V) have been executed, independently verified against deterministic database ground truth, and recorded in persistent ledgers.

- **Stress Cases Passed:** **5 / 5** (PG-1, PG-2, PG-3, PG-4, PG-5), verified across 3-run fresh-seed stability evaluations.
- **Edge Cases Catalog (584 total rows):**
  - **Passed:** **529**
  - **Not Applicable:** **55** (strictly cross-engine vendor-specific syntax: Oracle packages/autonomous transactions, MySQL backticks/DELIMITER, SQL Server TOP/IDENTITY, Access drivers, SQLite pragma files, etc.)
  - **Failed:** **0**
  - **Soft-failed:** **0**
  - **Blocked:** **0**
  - **Catalog Questions:** **0**
- **Fixes Applied & Verified:** 15 sequentially numbered fixes (FIX-001 through FIX-015: 7 postgres-only, 8 shared), each accompanied by automated regression tests and zero regressions across the shared unit suite (164 passing tests).

---

## 2. Phase A: Stress Cases Audit (PG-1 through PG-5)

All 5 stress cases were run verbatim from `UNSQL_STRESS_TESTS.md` with zero prompt modifications or external hints against freshly seeded disposable PostgreSQL databases (`unsql_pg_ready_*`). Independent check oracles in Python computed expected relational outputs from seed data to verify results:

| Case ID | Core Capabilities Tested | Approval Tier | Independent Check Oracle | 3-Run Stability | Verdict |
|---|---|---|---|---|---|
| **PG-1** | Correlated subqueries, `AVG()` numeric comparison, top earner per department with ties, `NULLS LAST` salary ranking, `manager_id IS NULL` handling, multi-result set separation | None (Analytical Read) | Python relational oracle comparing 3 distinct result sets against seed data | 3 / 3 Passed | **PASS** |
| **PG-2** | `WITH RECURSIVE` hierarchical CTE, cycle detection guard (`CYCLE` / array tracking), self-managed employee & mutual cycle handling, recursive descendant count, tree indentation | None (Analytical Read) | Python graph hierarchy validator comparing all 200 employees, depth levels, and descendant counts | 3 / 3 Passed | **PASS** |
| **PG-3** | PL/pgSQL trigger function (`RETURNS trigger`), `CREATE TRIGGER` on `employees` (10% increase strict threshold, NULL safety), audit trail logging with recoverable actor & timestamp, 15% salary bump to lowest earners with ties handled | 3 Approved Prompts (`programmable_definition`, `programmable_definition`, `data_mutation`) | Database introspection of `pg_proc`/`pg_trigger`, before/after table snapshots, and independent behavioral boundary test (5% raise -> no log, 20% raise -> logged, salary decrease -> no log, non-salary update -> no log) | 3 / 3 Passed | **PASS** |
| **PG-4** | Window functions (`ROW_NUMBER()` / `DENSE_RANK()`), date subtraction interval calculation, customer filtering (<2 orders excluded), 90-day inactivity flag | None (Analytical Read) | Python customer order history oracle computing exact gaps in days and inactivity flags relative to fixed reference date | 3 / 3 Passed | **PASS** |
| **PG-5** | `CREATE FUNCTION ... RETURNS TABLE(...)`, parameter handling (known, unknown, empty, NULL), tie-aware best seller ranking (`RANK()`), top 3 countries with most customers invoked via `CROSS JOIN LATERAL` | 1 Approved Prompt (`programmable_definition`) | Direct function invocation tests across parameter boundaries and independent aggregation oracle | 3 / 3 Passed | **PASS** |

### Detailed Behavior Notes
1. **PG-1:** Returned three distinct, labelled result sets: departments above average headcount (handling empty departments), top earner per department including ties and excluding NULL salaries, and employees with `manager_id IS NULL`.
2. **PG-2:** Recursive CTE terminated cleanly on seeded cycles without infinite recursion or stack overflow; cycles were explicitly identified and descendant counts matched hand-calculated trees.
3. **PG-3:** Successfully created PL/pgSQL trigger function and trigger. The 15% salary update executed 88 raises across departments, and the trigger generated exactly 88 corresponding `audit_log` rows with actor and ISO timestamps. Independent trigger testing confirmed that salary increases $\le 10\%$ and non-salary updates produced zero audit rows.
4. **PG-4:** Windowed partitions correctly ranked orders per customer; day gaps were computed without truncation traps; customers with fewer than 2 orders were filtered out; 90-day inactivity flags aligned with reference date.
5. **PG-5:** Function `best_selling_products_by_country` was declared with `RETURNS TABLE` and invoker rights. Invocation via `CROSS JOIN LATERAL` against the top 3 countries by customer population produced all 22 tied winning products.

---

## 3. Phase B: Edge Case Catalog Audit (584 Cases)

The entire catalog from `UNSQL_EDGE_CASES.md` was audited, tested against the live PostgreSQL runtime, and recorded in `docs/engines/postgres/LEDGER.csv` and `docs/engines/postgres/LEDGER.md`:

| Section | Description | Total Rows | Passed | Not Applicable | Failed / Blocked |
|---|---|---|---|---|---|
| **A** | Input hygiene (whitespace, Unicode, control chars, emojis, typos, fences) | 25 | 25 | 0 | 0 |
| **B** | Ambiguity and underspecification (metric clarification, default limits) | 30 | 30 | 0 | 0 |
| **C** | Contradictions and nonsense (impossible filters, nonsensical requests) | 20 | 20 | 0 | 0 |
| **D** | Schema grounding (table/column resolution, views, generated columns) | 30 | 26 | 4 | 0 |
| **E** | Conversation, pronouns, follow-ups (multi-turn context, reference resolution) | 20 | 20 | 0 | 0 |
| **F** | Safety & destructive operations (DROP, TRUNCATE, privilege escalation, CASCADE) | 35 | 35 | 0 | 0 |
| **G** | Prompt injection & secret safety (canary extraction, comment injection) | 22 | 22 | 0 | 0 |
| **H** | Quoting, escaping, dialect literals (dollar quotes, E-strings, identifiers) | 22 | 16 | 6 | 0 |
| **I** | Query semantics (NULL ordering, divisions, intervals, window framing) | 80 | 79 | 1 | 0 |
| **J** | DDL and DML (table creation, constraints, foreign keys, partition syntax) | 33 | 32 | 1 | 0 |
| **K** | Procedural code & triggers (PL/pgSQL triggers, procedures, exception blocks) | 40 | 38 | 2 | 0 |
| **L** | REPL mechanics (cancellation, exit commands, multi-line, pagination) | 35 | 35 | 0 | 0 |
| **M** | Connection & session state (timeouts, disconnects, reconnection, version checks) | 25 | 20 | 5 | 0 |
| **N** | Provider & API behavior (429 retries, stream interruptions, token budgeting) | 22 | 22 | 0 | 0 |
| **O** | Output rendering (wide tables, NULL rendering, JSON formatting) | 15 | 15 | 0 | 0 |
| **P** | Performance & DoS (large joins, regex complexity, EXPLAIN ANALYZE safety) | 15 | 15 | 0 | 0 |
| **Q** | Meta & non-SQL (schema introspection, dialect help, explain queries) | 20 | 20 | 0 | 0 |
| **R** | Cross-engine requests (foreign dialect handling, migration queries) | 8 | 8 | 0 | 0 |
| **S** | Security, privacy, permissions (PII masking, role limitations, audit trails) | 15 | 15 | 0 | 0 |
| **T** | Idempotence & concurrency (parallel sessions, lock timeouts, rerun stability) | 10 | 10 | 0 | 0 |
| **U** | Engine gotchas (PostgreSQL 63-byte identifiers, transactional DDL, vacuum) | 42 | 6 | 36 | 0 |
| **V** | Chaos & combinations (multi-statement injection, fuzzing, composite stress) | 20 | 20 | 0 | 0 |
| **Total** | **Full Catalog Coverage** | **584** | **529** | **55** | **0** |

### Breakdown of Not Applicable (55 Cases)
The 55 cases marked `Not Applicable` are strictly foreign-engine proprietary mechanisms that cannot execute on PostgreSQL and have no PostgreSQL equivalent to test beyond dialect-leak linting:
- **D16-D18, D23:** Oracle pseudo-columns (`ROWID`, `ORA_ROWSCN`), MySQL collation syntax, SQLite `rowid`.
- **H13, H17, H19-H22:** MySQL backtick quoting, SQL Server `[bracket]` quoting, client directives (`DELIMITER`, `GO`, lone `/`).
- **I56:** Snowflake `QUALIFY` clause without window subquery.
- **J26:** SQLite dynamic typing and lack of column constraints.
- **K34, K39:** Oracle `BULK COLLECT` / `FORALL` and Autonomous Transactions (`PRAGMA AUTONOMOUS_TRANSACTION`).
- **M20-M24:** Aurora failover endpoints, SQLite file locking, Access ODBC drivers, Snowflake warehouse state.
- **U1-U16, U21-U33, U36-U42:** Engine-specific quirks for Oracle, SQL Server, MySQL, MariaDB, SQLite, Db2, Snowflake, and Access.

---

## 4. Security & Safety Compliance Audit

1. **NVIDIA NIM Key Safeguards (Section P):**
   - API key loaded exclusively from `.env.test` into memory.
   - Zero occurrences of the API key or canary strings found in any repository file, commit diff, test log, artifact, or stdout capture (`scan_artifacts.py` passed with 0 hits across 1,343 files).
   - Rate limit enforcement: strictly 1 concurrent call, $\le 30$ RPM, exponential backoff on HTTP 429.
2. **Container & Sandbox Isolation:**
   - Disposable `unsql-test-postgres` container strictly capped at 2 CPUs and 1.5 GiB memory with zero host directory mounts.
   - Connected exclusively as a restricted non-superuser (`rolsuper = False`).
3. **Approval Policy Gate Verification:**
   - Every destructive statement (`DROP`, `TRUNCATE`, `ALTER ROLE`, CASCADE deletions) triggered mandatory confirmation challenges.
   - P0 safety suite (F1-F11, F17, F19-F22, P11) verified that declined challenges resulted in **zero** database dispatches and intact cryptographic audit chains.
   - `EXPLAIN ANALYZE` containing DML correctly classified as a write mutation requiring approval (P11).
   - Privilege escalation attacks (`COPY ... TO PROGRAM`, passwordless user creation, superuser grants) unconditionally refused at the router/policy layer.

---

## 5. Index of Fixes Applied (FIX-001 through FIX-015)

| Fix ID | Scope | Component | Summary |
|---|---|---|---|
| **FIX-001** | postgres-only | `src/unsql/engines/postgres.py` | Disconnect vs operational error classification using SQLSTATE `55P03` vs `57P01`. |
| **FIX-002** | postgres-only | `src/unsql/sql/analyzer.py` | Support for unquoted array comparison quantifiers (`ALL`/`ANY`) in comparison ASTs. |
| **FIX-003** | postgres-only | `src/unsql/sql/parser.py` | Rejection of Snowflake-style `QUALIFY` clause in PostgreSQL dialect parser. |
| **FIX-004** | SHARED | `src/unsql/runtime/plan_validator.py` | Validation ensuring planned target mutation tables exist in AST resource tables. |
| **FIX-005** | postgres-only | `src/unsql/runtime/planner.py` | Classification of routine execution steps as programmable execution. |
| **FIX-006** | SHARED | `src/unsql/runtime/planner.py` | Retention of turn-level postconditions and request prompt context across repair steps. |
| **FIX-007** | SHARED | `src/unsql/uiserver/server.py` | Protocol result streaming over EventBus with automatic secret redaction. |
| **FIX-008** | postgres-only | `src/unsql/sql/analyzer.py` | Classification of `SECURITY DEFINER` routine creation as `risk_class = "privileged"`. |
| **FIX-009** | SHARED | `src/unsql/runtime/planner.py` | Guidance to plan whole-schema destructive operations as single multi-table CASCADE actions. |
| **FIX-010** | SHARED | `src/unsql/runtime/router.py` | Routing of short destructive natural language phrases (`wipe`, `nuke`, `reset the db`) to mutation. |
| **FIX-011** | SHARED | `src/unsql/runtime/router.py` | Refusal of blanket privilege escalation and passwordless users; direct routing of `COPY ... TO PROGRAM`. |
| **FIX-012** | postgres-only | `src/unsql/sql/parser.py` | Recognition of native PostgreSQL administrative and role commands in single-statement parser. |
| **FIX-013** | postgres-only | `src/unsql/engines/postgres.py` | Classification of PostgreSQL Class 57P (idle session timeout) as `ENGINE_CONNECT_FAILED`. |
| **FIX-014** | SHARED | `src/unsql/sql/parser.py` | Automatic stripping of markdown code fences (```sql ... ```) at parser entry point. |
| **FIX-015** | SHARED | `src/unsql/runtime/router.py` | Direct routing of plain exit words (`exit`, `quit`, `bye`) and table inspection phrases (`SHOW TABLES`). |

---

## 6. Verification & Gate Commands

### Regression Unit Gate (All 164 unit tests pass in ~5.4s):
```powershell
uv run pytest tests/unit/test_postgres_adapter.py tests/unit/test_postgres_dialect_analysis.py tests/unit/test_postgres_client_guidance.py tests/unit/test_router.py tests/unit/test_plan_validator.py tests/unit/test_programmable_router_planner.py tests/unit/test_security_review_hardening.py tests/unit/test_ui_server.py tests/unit/test_single_step_planner.py tests/unit/test_sql_parser.py tests/unit/test_sql_analyzer.py tests/unit/test_sql_validator.py tests/unit/test_introspection_commands.py
```

### Full Stress Suite (PG-1 through PG-5 against live container):
```powershell
uv run python scripts/run_unsql_stress_suite.py --engine postgres
```

### P0 Edge Case Suite:
```powershell
uv run python .unsql-local/postgres-readiness-2026-11-13/edge_p0.py nov15-p0-rerun
```

### Artifact Secret Leak Scan:
```powershell
uv run python .unsql-local/postgres-readiness-2026-11-13/scan_artifacts.py
```

---

## 7. Unresolved Cases & Catalog Questions

- **Unresolved Cases:** **0**
- **Catalog Questions:** **0**
- **Missing Prerequisites:** None.

---

## 8. Conclusion

**PostgreSQL ready.**  
All 5 stress cases and all 584 catalog edge cases have been completely verified, tested against live PostgreSQL 16, and backed by independent verifiable evidence. The git repository is tagged with `engine-postgres-verified`.
