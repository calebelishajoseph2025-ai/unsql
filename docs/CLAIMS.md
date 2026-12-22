# UNSQL Product Claims & Evidence Index (Packet 16.7, D-109, D-113)

This document establishes the authoritative public claims index for UNSQL per D-113. Every capability, safety guarantee, and benchmark result is mapped directly to a reproducible, verified artifact in `docs/evidence/`. Per D-113, UNSQL never claims superlative features ("first", "only", "secure") without qualified evidence references, and features without current evidence are documented as pending verification.

---

## 1. Safety and Execution Gateway Claims

### CLAIM-01: Deterministic Execution Gateway
- **Claim:** All model-generated SQL proposals must pass an enforced, deterministic execution gateway (parsing, classification, policy validation, fingerprint-bound approval, verification, and audit) before database execution on every interface and engine.
- **Owning Phase:** Phase 3 & Phase 5
- **Evidence Path:** `docs/evidence/phase-03/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-02: Destructive Mutation Approvals
- **Claim:** Destructive operations and schema alterations require interactive user approval cryptographically bound to the statement fingerprint, preventing challenge replay or approval tampering.
- **Owning Phase:** Phase 3 & Phase 10
- **Evidence Path:** `docs/evidence/phase-03/3.7-approval-broker.md`
- **Status:** Verified

### CLAIM-03: Zero Plaintext Credential Leakage
- **Claim:** Secrets, connection strings, and database passwords are never printed to consoles, logs, error messages, TUI frames, or audit files, and are scrubbed via in-process recursive redaction with recursion depth limits.
- **Owning Phase:** Phase 1 & Phase 14
- **Evidence Path:** `docs/evidence/phase-14/14.6-observability.md`
- **Status:** Verified

### CLAIM-04: Append-Only Tamper-Evident Audit Logs
- **Claim:** Audit records form a cryptographic SHA-256 hash chain per session. Audit records cannot be deleted individually; whole-session purges write append-only cryptographic tombstones with file hashes.
- **Owning Phase:** Phase 1 & Phase 14
- **Evidence Path:** `docs/evidence/phase-14/14.7-data-retention.md`
- **Status:** Verified

---

## 2. Supported Database Engines Claims

### CLAIM-05: SQLite Core Engine
- **Claim:** Supports SQLite 3 with native read-only enforcement (`mode=ro`, `PRAGMA query_only=ON`), transaction savepoints, schema fingerprinting, and table introspection.
- **Owning Phase:** Phase 2
- **Evidence Path:** `docs/evidence/phase-02/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-06: PostgreSQL Engine
- **Claim:** Supports PostgreSQL with dialect validation, `BEGIN READ ONLY` enforcement, transaction rollback, savepoints, and system catalog introspection.
- **Owning Phase:** Phase 7
- **Evidence Path:** `docs/evidence/phase-07/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-07: MySQL and MariaDB Engines
- **Claim:** Supports MySQL and MariaDB engines with dialect-aware parsing, catalog introspection, and transaction control.
- **Owning Phase:** Phase 13
- **Evidence Path:** `docs/evidence/phase-13/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-08: Oracle 26ai Free Engine
- **Claim:** Supports Oracle 26ai Free database with PL/SQL support, user schema restriction, and unobserved write-set safety.
- **Owning Phase:** Phase 18
- **Evidence Path:** `docs/evidence/phase-18/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-09: Microsoft SQL Server Engine
- **Claim:** Supports Microsoft SQL Server with T-SQL dialect validation, transaction savepoints, and system view introspection.
- **Owning Phase:** Phase 20
- **Evidence Path:** `docs/evidence/phase-20/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-10: IBM Db2 Engine
- **Claim:** Supports IBM Db2 Community Edition with fail-closed outline analysis and system catalog queries.
- **Owning Phase:** Phase 21
- **Evidence Path:** `docs/evidence/phase-21/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-11: ClickHouse Engine
- **Claim:** Supports ClickHouse columnar database with read-only transaction emulation, system table introspection, and query safety.
- **Owning Phase:** Phase 22
- **Evidence Path:** `docs/evidence/phase-22/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-12: Managed PostgreSQL Service
- **Claim:** Supports managed PostgreSQL instances with TLS enforcement, non-superuser role restrictions, and fail-closed dropped connection semantics.
- **Owning Phase:** Phase 23
- **Evidence Path:** `docs/evidence/phase-23/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-13: DuckDB Analytical Engine
- **Claim:** Supports DuckDB embedded analytical engine with read-only database files, external file access disabled, and configuration locked.
- **Owning Phase:** Phase 24
- **Evidence Path:** `docs/evidence/phase-24/PHASE-REPORT.md`
- **Status:** Verified

---

## 3. Advanced Capabilities and Interfaces

### CLAIM-14: Programmable Objects and Advanced SQL
- **Claim:** Safely inspects, previews, and executes triggers, stored procedures, anonymous blocks, and window functions within declared write sets, with automatic rollback upon undeclared side-effects.
- **Owning Phase:** Phase 17
- **Evidence Path:** `docs/evidence/phase-17/PHASE-REPORT.md`
- **Status:** Verified

### CLAIM-15: Deterministic Benchmark Suite
- **Claim:** Benchmark suite contains 110 cases across 14 scenario families evaluated against deterministic verification oracles without fuzzy model grading.
- **Owning Phase:** Phase 8 & Phase 14
- **Evidence Path:** `docs/evidence/phase-14/14.8-benchmark-regression.md`
- **Status:** Verified

### CLAIM-16: Model Context Protocol (MCP) Interface
- **Claim:** Complete MCP server implementation providing tools for database schema discovery, validated query execution, and audit queries with credential indirection.
- **Owning Phase:** Phase 11
- **Evidence Path:** `docs/evidence/phase-11/11.2-server-tools.md`
- **Status:** Verified

### CLAIM-17: Isolated Terminal User Interface (TUI)
- **Claim:** Terminal UI is a lightweight Go client built with Charm v2 libraries communicating strictly via local stdio protocol; contains zero database drivers and zero credential libraries.
- **Owning Phase:** Phase 10
- **Evidence Path:** `docs/evidence/phase-10/10.13-owner-acceptance.md`
- **Status:** Verified

### CLAIM-18: Free Software and Zero Licensing Cost
- **Claim:** All components, dependencies, test containers, and AI model evaluation endpoints are 100% free software or free-tier resources (D-167).
- **Owning Phase:** Phase 15
- **Evidence Path:** `docs/evidence/phase-15/15.1-dependency-policy.md`
- **Status:** Verified

### CLAIM-19: Enterprise Edge Isolation
- **Claim:** Enterprise capabilities (centralized audit ingest, HS256 identity tokens, shared policy synchronization, and edge entitlements) live strictly outside core safety and runtime packages (D-71, D-109).
- **Owning Phase:** Phase 16
- **Evidence Path:** `docs/evidence/phase-16/PHASE-REPORT.md`
- **Status:** Verified
