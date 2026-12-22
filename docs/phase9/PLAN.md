# Phase 9 — File Import and Safe Export Plan

**Goal:** Add deterministic data movement (`import` and `export`) through the Phase 3 safety gateway (`ExecutionGateway`), enforcing path containment, bounded CSV/XLSX inspection, deterministic schema inference, policy-verified DDL/DML batch planning, capability-aware transaction recovery, post-import verification, and formula-injection-safe export.

---

## Dependency Order of Work Packets

1. **Packet 9.1 — Path Policy (`src/unsql/io/paths.py`)**
2. **Packet 9.2 — CSV/XLSX Inspection (`src/unsql/io/inspector.py`)**
3. **Packet 9.3 — Schema Proposal (`src/unsql/io/schema_proposal.py`)**
4. **Packet 9.4 — Import Planning (`src/unsql/io/import_planner.py`)**
5. **Packet 9.5 — Atomicity and Recovery (`src/unsql/io/import_executor.py`)**
6. **Packet 9.6 — Post-Import Verification (`src/unsql/io/verifier.py`)**
7. **Packet 9.7 — Safe Export (`src/unsql/io/exporter.py`)**

---

## Work-Packet Specifications

### Packet 9.1 — Path Policy
```text
Objective: Enforce explicit user selection/allow-list, canonicalization, symlink/path-escape defense, readable/writable checks, and audit logging for all file import/export operations.
In scope: PathPolicy, AllowedRoot, PathResolutionResult, resolve_and_validate_path, audit event emission on allowed and denied file paths.
Out of scope: Parsing CSV/XLSX contents.
Contracts touched: AuditEvent, PolicyError, ValidationError.
Security invariants: INV-04 (fail closed), INV-10 (audit precedes side effects), D-97.
Acceptance tests: Valid files within allowed roots resolve canonically and emit audit events.
Failure/negative tests: Traversal (..), symlink escapes outside allowed root, unallowed directories, non-existent read targets, and unwritable export targets fail closed.
Commands to run: uv run pytest tests/unit/test_io_paths.py -v
Evidence to record: docs/evidence/phase-09/9.1-path-policy.md
```

### Packet 9.2 — CSV/XLSX Inspection
```text
Objective: Bounded, deterministic inspection of CSV and XLSX files (encoding, dialect, sheet selection, headers, duplicate/blank column names, malformed rows, bounded sampling, file-size limits, and explicit rejection of legacy .xls).
In scope: FileInspector, InspectionReport, SheetSummary, ColumnSample, inspect_tabular_file.
Out of scope: Executing DDL/DML.
Contracts touched: ValidationError.
Security invariants: INV-04 (fail closed on oversized, binary-corrupt, or unsupported .xls files), D-26, D-98.
Acceptance tests: UTF-8/UTF-8-SIG/Latin-1 CSVs with various delimiters and multi-sheet XLSX files inspect cleanly with bounded row sampling.
Failure/negative tests: Oversized files, malformed CSV rows, duplicate/blank headers, and legacy .xls files are surfaced or rejected honestly.
Commands to run: uv run pytest tests/unit/test_io_inspector.py -v
Evidence to record: docs/evidence/phase-09/9.2-csv-xlsx-inspection.md
```

### Packet 9.3 — Schema Proposal
```text
Objective: Deterministic column type inference (integer, float, boolean, date/timestamp, text) with confidence scores, nullability, warnings, and user confirmation/override contract.
In scope: InferredColumnSpec, SchemaProposal, SchemaOverride, propose_table_schema, apply_schema_overrides.
Out of scope: Executing CREATE TABLE.
Contracts touched: TableColumn, TableMetadata.
Security invariants: INV-04 (reject unsafe SQL identifiers), INV-06 (deterministic inference).
Acceptance tests: Mixed-type columns infer accurate types, nullability, and warnings; user overrides deterministically replace inferred types/names.
Failure/negative tests: Invalid override types or unsafe identifier overrides fail closed.
Commands to run: uv run pytest/unit/test_io_schema_proposal.py -v
Evidence to record: docs/evidence/phase-09/9.3-schema-proposal.md
```

### Packet 9.4 — Import Planning
```text
Objective: Convert confirmed SchemaProposal and tabular rows into normal PlanStep objects (CREATE TABLE DDL + parameterized INSERT batches) that pass through Phase 3 static analysis, policy evaluation, and ApprovalBroker.
In scope: ImportPlanBundle, build_import_plan, parameterized batch generation.
Out of scope: Direct bypass of ExecutionGateway.
Contracts touched: Plan, PlanStep, StatementProposal.
Security invariants: INV-01, INV-02, INV-03, INV-07 (DDL/DML from import never bypasses ExecutionGateway or policy).
Acceptance tests: Generated DDL and parameterized INSERT steps validate against target dialect and require normal policy approval.
Failure/negative tests: Policy-denied target table or read-only mode blocks import DDL/DML through ExecutionGateway.
Commands to run: uv run pytest tests/unit/test_io_import_planner.py -v
Evidence to record: docs/evidence/phase-09/9.4-import-planning.md
```

### Packet 9.5 — Atomicity and Recovery
```text
Objective: Execute import plans with capability-aware transaction coordination, disclosing non-atomic DDL/DML cases beforehand and rolling back cleanly on mid-import malformed data.
In scope: ImportExecutor, ImportExecutionReport, execute_import_plan.
Out of scope: Silent ignoring of failed batches.
Contracts touched: ExecutionResult, ConnectionCapabilities.
Security invariants: INV-02, INV-04, INV-10, INV-11.
Acceptance tests: End-to-end CSV and XLSX imports into real SQLite and PostgreSQL succeed; mid-import constraint/type failure rolls back atomically with zero partial rows left behind.
Failure/negative tests: Mid-import failure never reports success; non-transactional DDL capability differences are disclosed before execution.
Commands to run: uv run pytest tests/unit/test_io_import_executor.py -v
Evidence to record: docs/evidence/phase-09/9.5-atomicity-recovery.md
```

### Packet 9.6 — Post-Import Verification
```text
Objective: Deterministically verify imported table existence, exact row counts, rejected row counts, column types, NULL preservation, and representative sample values from live database state.
In scope: ImportVerificationReport, verify_imported_table.
Out of scope: Unverified row count claims.
Contracts touched: Postcondition, VerificationReport.
Security invariants: INV-11 (verification from observed live database state).
Acceptance tests: Post-import verifier confirms row count, schema columns, NULL counts, and sample values on SQLite and PostgreSQL.
Failure/negative tests: Row count mismatch or missing column fails verification report.
Commands to run: uv run pytest tests/unit/test_io_verifier.py -v
Evidence to record: docs/evidence/phase-09/9.6-import-verification.md
```

### Packet 9.7 — Safe Export
```text
Objective: Export query results to approved CSV/JSON paths with row/byte limits, configured secret/sensitive column redaction, spreadsheet formula-injection neutralization (=, +, -, @, tab, CR/LF prefixes), and audit logging.
In scope: SafeExporter, ExportRequest, ExportReport, neutralize_formula_cell, export_query_result.
Out of scope: Exporting to unapproved paths or unredacted secrets.
Contracts touched: Redactor, AuditWriter.
Security invariants: INV-04, INV-10, INV-15 (redaction), D-99 (formula injection defense).
Acceptance tests: CSV and JSON exports respect row limits, redact sensitive values, neutralize formula payloads, and record audit events.
Failure/negative tests: Path escape, unapproved export directory, or exceeded hard export limit fails closed.
Commands to run: uv run pytest tests/unit/test_io_exporter.py -v
Evidence to record: docs/evidence/phase-09/9.7-safe-export.md
```
