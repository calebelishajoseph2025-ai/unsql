# Phase 9 Report — File Import and Safe Export

- **Date:** 2026-11-07
- **Phase:** 9 — File Import and Safe Export
- **Status:** Complete
- **Evidence Pending:** 0
- **Open Sev-1/2 Findings:** 0

## 1. Summary of Work Packets

| Packet | Summary | Evidence |
|---|---|---|
| **9.1 Path policy** | Empty-by-default import allow-list, explicit interactive operator selection vs headless/MCP allow-list confinement (`D-98`), symlink rejection across all path components (`D-42`, `D-99`), canonicalization and `..` traversal defense, `compute_file_sha256`, `<user data dir>/exports` confinement, interactive overwrite approval enforcement, and cryptographic audit logging (`INV-10`). | [9.1-path-policy.md](9.1-path-policy.md) |
| **9.2 CSV/XLSX inspection** | Bounded CSV and XLSX inspection enforcing `D-42` and `D-97` limits (100 MB CSV / 25 MB XLSX, 1M / 200K rows, 500 columns, 64 KiB cells, 1,000-row sample), UTF-8 BOM / UTF-8 encoding order with actionable encoding choice error, `csv.Sniffer` delimiter detection across `,`, `;`, `\t`, and `|`, NFKC identifier normalization and duplicate/blank header handling, `openpyxl` `read_only=True, data_only=True, keep_links=False` worksheet inspection, and explicit rejection of legacy `.xls`. | [9.2-csv-xlsx-inspection.md](9.2-csv-xlsx-inspection.md) |
| **9.3 Schema proposal** | Deterministic type inference (`INTEGER`, `REAL`/`NUMERIC` on PostgreSQL, `BOOLEAN` strictly for `true/false/yes/no/0/1` sets, ISO 8601 `DATE` and `TIMESTAMP`, `TEXT` retention for leading zeros and mixed/unparseable values with explicit warnings, no locale-specific parsing), user confirmation and override contracts (`ColumnOverride`, `apply_schema_overrides`), and typed parameter coercion (`coerce_cell_value`). | [9.3-schema-proposal.md](9.3-schema-proposal.md) |
| **9.4 Import planning** | Converts confirmed `SchemaProposal` and tabular rows into normal `PlanStep` and `StatementProposal` objects (`CREATE TABLE`, optional `DROP TABLE` for `replace` mode, and parameterized `INSERT` batches up to 500 rows) analyzed and approved by Phase 3 with `_source_file_sha256` bound into `parameter_digest` and `action_fingerprint` (`D-98`). | [9.4-import-planning.md](9.4-import-planning.md) |
| **9.5 Atomicity and recovery** | Capability-aware pre-execution non-atomic DDL disclosure (`assess_import_atomicity`), single-transaction DDL+DML execution through `ExecutionGateway` (`execute_import_plan`), full rollback on mid-import failure (`status="rolled_back"`, `rows_inserted=0`), and rejected-row JSONL file creation under `export_dir` (`D-98`). | [9.5-atomicity-recovery.md](9.5-atomicity-recovery.md) |
| **9.6 Verification** | Post-import deterministic verification (`verify_import_execution`) checking live row counts, `rows_read == rows_inserted + rows_rejected` accounting, inferred schema column presence, per-column NULL counts and non-nullable constraints, and representative sample values through read-only `ExecutionGateway` queries (`INV-11`). | [9.6-import-verification.md](9.6-import-verification.md) |
| **9.7 Export** | Safe CSV and JSON query export (`export_query_results`) with `ExecutionGateway` read-only enforcement (`INV-02`), `<user data dir>/exports` path confinement and interactive overwrite protection (`D-42`, `D-99`), formula-injection neutralization (`neutralize_csv_cell` with Hypothesis property testing), configurable column redaction and secret redaction (`ExportRedactionPolicy`, `INV-15`), exact `Decimal` string serialization in JSON, LF newline and RFC 4180 CSV formatting, row/byte truncation disclosure, and chained audit event emission (`INV-10`). | [9.7-safe-export.md](9.7-safe-export.md) |

## 2. Exit Criteria Verification

1. **Mixed-type CSV and XLSX import end to end into real SQLite and PostgreSQL:** Verified in `tests/unit/test_io_import_executor.py` and `tests/unit/test_io_verifier.py`.
2. **Malformed mid-import data yields the documented rollback/recovery behavior with no false success:** Verified in `tests/unit/test_io_import_executor.py::test_mid_import_constraint_failure_rolls_back_table_and_rows`.
3. **DDL/DML cannot bypass policy merely because they originated from import:** Verified in `tests/unit/test_io_import_planner.py` (`read-only` mode denies import steps; `replace` mode classifies `DROP TABLE` as `destructive_structural` requiring typed confirmation; source file SHA-256 tamper invalidates approval fingerprint).
4. **Path escapes and unauthorized files are blocked:** Verified in `tests/unit/test_io_paths.py` (traversal `..`, symlinks, and unallowed paths rejected).
5. **Formula-injection fixtures are neutralized and tested:** Verified in `tests/unit/test_io_exporter.py` (concrete fixtures and Hypothesis property tests).
6. **Legacy XLS is not claimed unless separately implemented and verified:** Verified in `tests/unit/test_io_inspector.py::test_legacy_xls_is_rejected_with_clear_error`.

## 3. Multi-Python & Standing Verification Suite

Raw verification output is saved in [`artifacts/phase-09-verification.txt`](artifacts/phase-09-verification.txt) and [`docs/cleanup/phase-09/after.txt`](../../cleanup/phase-09/after.txt):
- `ruff check .`: All checks passed
- `ruff format --check .`: 351 files already formatted
- `mypy`: Success (no issues found in 203 source files)
- `scripts/traceability.py`: 17 invariants tracked (`INV-01`–`INV-16` covered, `INV-17` owned by Phase 19)
- `scripts/check_docs.py`: `OK (143 decisions, 25 phases, 203 packets)`
- `pytest` across Python `3.11`, `3.12`, `3.13`, and `3.14`: `811 passed` on each interpreter

## 4. Owner Actions

None required. Notifications logged in `.unsql-local/notify.log` (`D-149`).
