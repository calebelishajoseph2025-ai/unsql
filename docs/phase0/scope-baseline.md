# UNSQL Scope Baseline

This document maps every capability from `PROMPT.md` §3 to exactly one owning phase in `ROADMAP.md`, fulfilling D-59, D-152, and Packet 0.2.

---

## 1. First Production-Capable Release Capabilities (`PROMPT.md` §3.1)

| Capability Identifier | Capability Description | Owning Phase | Owning Phase Name | Notes & Boundaries |
|---|---|---:|---|---|
| `CAP-01` | SQLite database engine support | 2 | SQLite core | Introspection, execution, transactions, savepoints, interrupt |
| `CAP-02` | PostgreSQL database engine support | 7 | PostgreSQL | Introspection, dialect, transactions, cancellation, role testing |
| `CAP-03` | Headless application service | 5 | Vertical slice | Injected brokers, application state machine, service API |
| `CAP-04` | Full-screen Terminal UI (TUI) | 10 | Terminal UI | Go client (Bubble Tea), local stdio protocol, no business logic in UI |
| `CAP-05` | Reads, scoped writes, schema changes, and destructive changes with approval | 3 | Safety gate | Risk classification, statement kinds, approval requirement |
| `CAP-06` | Single-step plans | 5 | Vertical slice | Single validated step generation, execution, and verification |
| `CAP-07` | Multi-step plans | 6 | Multi-step plans | Dependency DAG, cycle detection, atomicity, result references |
| `CAP-08` | Deterministic statement analysis and risk classification | 3 | Safety gate | AST inspection, resource extraction, risk classes, function allowlists |
| `CAP-09` | Policy evaluation and approval broker | 3 | Safety gate | Match rules, specificity, safe defaults, fingerprint binding |
| `CAP-10` | Append-only audit store and event system | 1 | Foundations | Tamper-evident hash chain, sequence ordering, redaction |
| `CAP-11` | Postcondition verification | 3 | Safety gate | Closed vocabulary, read-back queries, re-introspection |
| `CAP-12` | Bounded repair | 6 | Multi-step plans | Scope-preserving candidate generation, retry budgets |
| `CAP-13` | CSV/XLSX import and safe CSV/JSON export | 9 | Import and export | Path policy, encoding/dialect sniff, type inference, formula neutralization |
| `CAP-14` | Provider-neutral bring-your-own-key integration | 4 | Providers | Unified message protocol, capability registry, backoff/retry, circuit breaker |
| `CAP-15` | MCP server mode | 11 | MCP server | Stdio transport, same application service, actor attribution, read-only default |
| `CAP-16` | Advanced SQL and programmable objects on SQLite and PostgreSQL | 17 | Advanced SQL and programmable objects | Triggers, functions, procedures, anonymous blocks, lexers, preview run |
| `CAP-17` | Oracle database engine and PL/SQL | 18 | Oracle and PL/SQL | `oracledb` thin mode, `AUTHID CURRENT_USER`, unobserved execution confirmation |
| `CAP-18` | MariaDB and MySQL database engines | 13 | MariaDB and MySQL | `PyMySQL`, implicit commit handling, DDL capabilities |
| `CAP-19` | Microsoft SQL Server database engine | 20 | SQL Server | `pyodbc` with ODBC 18, T-SQL dialect, transactional DDL |
| `CAP-20` | IBM Db2 database engine | 21 | IBM Db2 | `ibm_db`, deny-by-default Db2 statement analyzer |
| `CAP-21` | ClickHouse database engine | 22 | ClickHouse | `clickhouse-connect`, columnar capabilities, async mutations, non-enforced PKs |
| `CAP-22` | Managed PostgreSQL (free tier flavour) | 23 | Managed PostgreSQL (free tier) | Non-superuser capabilities, pooler mode, TLS, idle suspension recovery |
| `CAP-23` | DuckDB database engine | 24 | DuckDB | Embedded file, read-only open, locked external access, single writer |
| `CAP-24` | Plan files, undo journal, turn reports, and managed policy file | 19 | Workflow: plans, undo, reports | Pre-image capture, `/undo` new plan, `/report` audit rendering, restrict-only policy |

---

## 2. Optional Expansion & Lifecycle Tracks (`PROMPT.md` §3.2)

| Capability Identifier | Capability Description | Owning Phase | Owning Phase Name | Notes & Boundaries |
|---|---|---:|---|---|
| `EXP-01` | External MCP client integrations | 12 | Extensibility | Isolated tool policy, untrusted response wrapping |
| `EXP-02` | Scoped memory and context compaction | 12 | Extensibility | Markdown storage, schema drift invalidation, turn summarization |
| `EXP-03` | Lifecycle hooks, skills, custom agents, and plugins | 12 | Extensibility | Out-of-process JSON-RPC, manifest pinning, deny-only hooks |
| `EXP-04` | Messy-request benchmark and conformance gate | 8 | Benchmark | 40+ to 100+ cases, seeded oracles, deterministic/live lanes |
| `EXP-05` | Security, reliability, performance, and operability hardening | 14 | Hardening | Fault injection, performance budgets, startup reconciliation |
| `EXP-06` | Packaging, distribution, cross-platform release, and migration | 15 | Release | Wheel/sdist, config migrations, provenance, clean install matrix |
| `EXP-07` | Team synchronization, SSO, centralized audit, enterprise surfaces | 16 | Team and enterprise | Local reference implementations, HS256 tokens, central audit ingest |

---

## 3. Explicit Non-Goals (`PROMPT.md` §3.3)

The following capabilities are explicitly non-goals and belong to no phase:
1. Autonomous production administration without approvals or least privilege.
2. Replacing native backup, migration, access-control, or disaster-recovery systems.
3. Guaranteeing rollback semantics an engine does not provide (e.g., MySQL or Oracle DDL).
4. Supporting arbitrary model output formats by executing best-effort regex SQL extraction.
5. Optimizing the architecture around one specific provider or benchmark prompt.
6. Supporting engines beyond the ten supported ones (e.g., CockroachDB, Snowflake).
