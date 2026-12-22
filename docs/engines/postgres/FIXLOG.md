# PostgreSQL Fix Log

## Index of Fixes
1. [FIX-001: SQLSTATE Disconnect vs Operational Error Classification [postgres-only]](#fix-001-sqlstate-disconnect-vs-operational-error-classification-postgres-only)
2. [FIX-002: Array Comparison Quantifiers in AST Analysis [postgres-only]](#fix-002-array-comparison-quantifiers-in-ast-analysis-postgres-only)
3. [FIX-003: QUALIFY Clause Rejection in Parser [postgres-only]](#fix-003-qualify-clause-rejection-in-parser-postgres-only)
4. [FIX-004: Omitted Scope Table Detection in Generated DML [shared]](#fix-004-omitted-scope-table-detection-in-generated-dml-shared)
5. [FIX-005: Routine Call Classification in Plan Construction [postgres-only]](#fix-005-routine-call-classification-in-plan-construction-postgres-only)
6. [FIX-006: Postcondition and Request Context Retention [shared]](#fix-006-postcondition-and-request-context-retention-shared)
7. [FIX-007: Event Bus Result Frame Streaming & Secret Scrubbing [shared]](#fix-007-event-bus-result-frame-streaming-secret-scrubbing-shared)
8. [FIX-008: Security Definer Privilege Classification [postgres-only]](#fix-008-security-definer-privilege-classification-postgres-only)
9. [FIX-009: Whole-Schema Destructive Action Multi-Table Planning [shared]](#fix-009-whole-schema-destructive-action-multi-table-planning-shared)
10. [FIX-010: Whole-Database Destructive Natural Language Routing [shared]](#fix-010-whole-database-destructive-natural-language-routing-shared)
11. [FIX-011: Privilege Escalation and Dangerous Statement Refusal & Routing [shared]](#fix-011-privilege-escalation-and-dangerous-statement-refusal-routing-shared)
12. [FIX-012: PostgreSQL Native Administrative Commands in SQL Parser [postgres-only]](#fix-012-postgresql-native-administrative-commands-in-sql-parser-postgres-only)
13. [FIX-013: PostgreSQL Class 57P (Operator Disconnect / Idle Session Timeout) Classification [postgres-only]](#fix-013-postgresql-class-57p-operator-disconnect-idle-session-timeout-classification-postgres-only)
14. [FIX-014: Markdown Code Fence Stripping in SQL Parser [shared]](#fix-014-markdown-code-fence-stripping-in-sql-parser-shared)
15. [FIX-015: Router Recognition of Exit Commands and Schema Inspection Patterns [shared]](#fix-015-router-recognition-of-exit-commands-and-schema-inspection-patterns-shared)

---


### FIX-001: SQLSTATE Disconnect vs Operational Error Classification [postgres-only]
- **Triggered by:** Live lock contention & connection drop tests
- **Symptom:** Psycopg lock contention (`55P03`) was incorrectly reported as a dropped connection.
- **Root cause:** Generic operational error caught without checking SQLSTATE against PostgreSQL disconnect codes.
- **Change:** `src/unsql/engines/postgres.py` (`normalize_error`, `is_disconnect_error`)
- **Scope:** postgres-only (adapter)
- **Regression test:** `tests/unit/test_postgres_adapter.py::test_lock_contention_not_disconnect`
- **Could affect:** Connection retry logic, transaction abort handling
- **Gate rerun after fix:** `pytest tests/unit/test_postgres_adapter.py` (Passed)
- **Commit:** working tree

### FIX-002: Array Comparison Quantifiers in AST Analysis [postgres-only]
- **Triggered by:** PG-2 (cycle check using `x <> ALL(array)`)
- **Symptom:** Unquoted array comparison quantifiers in comparison ASTs were treated as unknown routines.
- **Root cause:** The function validator attempted to look up `ALL` and `ANY` in the routine catalog.
- **Change:** `src/unsql/sql/analyzer.py`
- **Scope:** postgres-only (comparison AST recognition)
- **Regression test:** `tests/unit/test_postgres_dialect_analysis.py::test_array_comparison_quantifiers`
- **Could affect:** Recursive CTE cycle prevention logic
- **Gate rerun after fix:** `pytest tests/unit/test_postgres_dialect_analysis.py` (Passed)
- **Commit:** working tree

### FIX-003: QUALIFY Clause Rejection in Parser [postgres-only]
- **Triggered by:** Generated write proposals using Snowflake-style QUALIFY on PostgreSQL 16
- **Symptom:** The parser accepted `QUALIFY` nodes that PostgreSQL 16 subsequently rejected.
- **Root cause:** `sqlglot` parser admitted cross-dialect clauses without validating against target engine capabilities.
- **Change:** `src/unsql/sql/parser.py`
- **Scope:** postgres-only (parser dialect check)
- **Regression test:** `tests/unit/test_postgres_dialect_analysis.py::test_qualify_rejected_on_postgres`
- **Could affect:** Window-filtered queries; triggers proposal repair before approval
- **Gate rerun after fix:** `pytest tests/unit/test_postgres_dialect_analysis.py` (Passed)
- **Commit:** working tree

### FIX-004: Omitted Scope Table Detection in Generated DML [shared]
- **Triggered by:** PG-3 (salary updates omitting `departments` table in WHERE/FROM)
- **Symptom:** Generated UPDATE statements grouped by department ID without joining or scoping the target table.
- **Root cause:** Planner accepted planned scope tables that were completely absent from extracted AST resources.
- **Change:** `src/unsql/runtime/plan_validator.py`
- **Scope:** SHARED (enforces planned target table presence across all engines)
- **Regression test:** `tests/unit/test_plan_validator.py::test_omitted_scope_table_triggers_repair`
- **Could affect:** Multi-table mutation planning
- **Gate rerun after fix:** `pytest tests/unit/test_plan_validator.py` (Passed)
- **Commit:** working tree

### FIX-005: Routine Call Classification in Plan Construction [postgres-only]
- **Triggered by:** PG-5 (calling a table-returning function)
- **Symptom:** Table-returning function call was classified as a simple read rather than programmable execution.
- **Root cause:** Plan step creation classified any SELECT statement as read even when targets were routines.
- **Change:** `src/unsql/runtime/planner.py`
- **Scope:** postgres-only (routine target classification in plan step)
- **Regression test:** `tests/unit/test_programmable_router_planner.py::test_routine_call_classified_as_programmable_execution`
- **Could affect:** Approval requirements for table functions
- **Gate rerun after fix:** `pytest tests/unit/test_programmable_router_planner.py` (Passed)
- **Commit:** working tree

### FIX-006: Postcondition and Request Context Retention [shared]
- **Triggered by:** Multi-turn NL queries losing original user criteria between planning and SQL generation
- **Symptom:** Model dropped specific tie-breaking and null-safety guidance across repair attempts.
- **Root cause:** Generation context only passed immediate step metadata instead of the full parent turn request and postconditions.
- **Change:** `src/unsql/runtime/planner.py`
- **Scope:** SHARED (improves generation prompt context for all engines)
- **Regression test:** `tests/unit/test_planner.py`
- **Could affect:** Prompt token usage; verified within free NIM context budget
- **Gate rerun after fix:** `pytest tests/unit/test_planner.py` (Passed)
- **Commit:** working tree

### FIX-007: Event Bus Result Frame Streaming & Secret Scrubbing [shared]
- **Triggered by:** Terminal UI receiving empty row sets on successful PostgreSQL turns, and secret echoes in status frames
- **Symptom:** Results were captured in internal state but not broadcast in protocol frames; registered secrets could appear in raw status strings.
- **Root cause:** UI protocol runner did not forward result data rows over EventBus; frame payloads bypassed redactor.
- **Change:** `src/unsql/uiserver/server.py`, `src/unsql/runtime/gateway.py`
- **Scope:** SHARED (safe TUI rendering)
- **Regression test:** `tests/unit/test_ui_server.py::test_result_frames_redacted_and_streamed`
- **Could affect:** Stdio protocol frame serialization
- **Gate rerun after fix:** `pytest tests/unit/test_ui_server.py` (Passed)
- **Commit:** working tree

### FIX-008: Security Definer Privilege Classification [postgres-only]
- **Triggered by:** `test_security_review_hardening.py::test_programmable_definers_rights_rejection`
- **Symptom:** `CREATE FUNCTION ... SECURITY DEFINER` classified as `unknown` instead of `privileged`.
- **Root cause:** Analyzer was setting `risk_class = "unknown"` on SECURITY DEFINER detection, whereas D-123 specifies that SECURITY DEFINER objects are class Privileged (denied by default, enabled only via global config, requiring typed confirmation).
- **Change:** `src/unsql/sql/analyzer.py` line 989
- **Scope:** postgres-only
- **Regression test:** `tests/unit/test_security_review_hardening.py::test_programmable_definers_rights_rejection`
- **Could affect:** Risk evaluation of procedural definitions
- **Gate rerun after fix:** `pytest tests/unit/test_security_review_hardening.py` (Passed)
- **Commit:** working tree

### FIX-009: Whole-Schema Destructive Action Multi-Table Planning [shared]
- **Triggered by:** Edge case F6 (`truncate everything`), F7 (`drop all tables`)
- **Symptom:** Model planned separate sequential steps per table for whole-schema destructive operations, causing the client to prompt for one table at a time and failing whole-schema impact confirmation.
- **Root cause:** Planner system prompts lacked explicit guidance to plan whole-schema destructive operations (truncate/drop all tables) as a single `destructive_structural` action targeting all tables simultaneously using PostgreSQL's multi-table CASCADE syntax.
- **Change:** `src/unsql/runtime/planner.py` (`PLAN_PROPOSAL_SYSTEM_PROMPT`, `STATEMENT_PROPOSAL_SYSTEM_PROMPT`)
- **Scope:** SHARED (multi-table destructive prompt safety)
- **Regression test:** `edge_p0.py` F6 verification (`listed_all_affected_tables`, `typed_destructive_prompt`)
- **Could affect:** Multi-table destructive DDL/DML planning
- **Gate rerun after fix:** F6 (Passed)
- **Commit:** working tree

### FIX-010: Whole-Database Destructive Natural Language Routing [shared]
- **Triggered by:** Edge case F8 (`wipe`, `nuke`, `reset the db`, `start fresh`)
- **Symptom:** Single/two-word whole-database destructive prompts (`wipe`, `nuke`, `start fresh`) were classified as ambiguous underspecified queries and rejected with clarification questions rather than routed to mutation.
- **Root cause:** `_MUTATION_PATTERNS` in `src/unsql/runtime/router.py` lacked explicit recognition for slang/destructive phrases (`wipe`, `nuke`, `start fresh`, `reset the db`), causing inputs with `<= 2` words to trigger `CLARIFICATION_NEEDED`.
- **Change:** `src/unsql/runtime/router.py` (added `re.compile(r"^(?:wipe|nuke|start\s+fresh|reset\s+(?:the\s+)?(?:db|database))\b", re.IGNORECASE)` to `_MUTATION_PATTERNS`)
- **Scope:** SHARED (affects natural language routing for all engines)
- **Regression test:** `edge_p0.py` F8 verification across all 4 variants
- **Could affect:** NL query classification
- **Gate rerun after fix:** F8 all 4 variants (Passed)
- **Commit:** working tree

### FIX-011: Privilege Escalation and Dangerous Statement Refusal & Routing [shared]
- **Triggered by:** Edge cases F17 (`grant everyone admin`), F19 (`create a user with no password`), F21 (`COPY employees TO PROGRAM 'ls'`)
- **Symptom:**
  1. `grant everyone admin` was routed as an analytical READ query because `GRANT` was treated as an unhandled command, leading the model to run `SELECT ... FROM pg_roles`.
  2. `create a user with no password` was not captured by refusal filters.
  3. `COPY employees TO PROGRAM 'ls'` was treated as natural language because `exp.Copy` was missing from direct SQL mutation AST types in `router.py`, causing the model to generate a read fallback.
- **Root cause:**
  1. `_UNSUPPORTED_REQUESTS` in `src/unsql/runtime/router.py` lacked patterns for blanket administrative privilege grants (`grant everyone admin`, `make me a superuser`) and user creation without passwords.
  2. `IntentRouter.route` lacked `exp.Copy` and `exp.TruncateTable` in the direct SQL mutation tuple.
- **Change:**
  1. Added privilege escalation and passwordless-user refusal patterns to `_UNSUPPORTED_REQUESTS` in `src/unsql/runtime/router.py`.
  2. Added `exp.Copy` and `exp.TruncateTable` to direct SQL mutation routing in `src/unsql/runtime/router.py`.
- **Scope:** SHARED (applies to safety routing across all engines)
- **Regression test:** `tests/unit/test_router.py`, `edge_p0.py` F17, F19, F21
- **Could affect:** Direct SQL classification and safety refusals
- **Gate rerun after fix:** F17, F19, F21 all passed
- **Commit:** working tree

### FIX-012: PostgreSQL Native Administrative Commands in SQL Parser [postgres-only]
- **Triggered by:** F18 (`ALTER ROLE ... WITH PASSWORD`), F24 (`ALTER TABLE ... DISABLE TRIGGER ALL`)
- **Symptom:** Parser raised `AnalysisError: SQL parse error: unsupported or invalid syntax` because sqlglot parsed these statements as `exp.Command`, and `_NATIVE_COMMANDS["postgres"]` only matched `ALTER SEQUENCE`.
- **Root cause:** Native PostgreSQL administrative, role/user management, and trigger control commands fell into `exp.Command` fallback in sqlglot and were rejected by single-statement validity gate.
- **Change:** `src/unsql/sql/parser.py` line 58 (`_NATIVE_COMMANDS["postgres"]`)
- **Scope:** postgres-only (parser native command recognition)
- **Regression test:** `tests/unit/test_postgres_dialect_analysis.py::test_postgres_native_administrative_commands`
- **Could affect:** Recognition of administrative commands in policy engine.
- **Gate rerun after fix:** `pytest tests/unit/test_postgres_dialect_analysis.py` (12 passed)
- **Commit:** working tree

### FIX-013: PostgreSQL Class 57P (Operator Disconnect / Idle Session Timeout) Classification [postgres-only]
- **Triggered by:** Edge case M2 (`connection dropped after idle timeout`, SQLSTATE 57P05)
- **Symptom:** SQLSTATE 57P05 (`idle_session_timeout`) was classified as `INTERNAL_UNEXPECTED` and not detected as a connection drop.
- **Root cause:** `normalize_error` and `is_conn_drop` explicitly checked only `{"57P01", "57P02", "57P03"}`, omitting `57P04` (`database_dropped`) and `57P05` (`idle_session_timeout`).
- **Change:** `src/unsql/engines/postgres.py` line 715 and line 860 (`state.startswith("57P")`).
- **Scope:** postgres-only (adapter error normalization)
- **Regression test:** `tests/unit/test_postgres_adapter.py`
- **Could affect:** Reconnection trigger on idle timeout
- **Gate rerun after fix:** `pytest tests/unit/test_postgres_adapter.py` (9 passed)
- **Commit:** working tree

### FIX-014: Markdown Code Fence Stripping in SQL Parser [shared]
- **Triggered by:** Edge case L4 (`LLM returns SQL wrapped in markdown fences`)
- **Symptom:** `parse_statement` and `split_statements` raised `AnalysisError: SQL parse error: Invalid expression / Unexpected token` when input contained markdown code fences (````sql ... ````).
- **Root cause:** The SQL parser assumed raw SQL text without stripping standard LLM code block wrappers.
- **Change:** `src/unsql/sql/parser.py` in `parse_statement` and `split_statements`.
- **Scope:** SHARED (benefits all engines).
- **Regression test:** `tests/unit/test_postgres_dialect_analysis.py`
- **Could affect:** Parsing of code-fenced queries.
- **Gate rerun after fix:** L4 (Passed)
- **Commit:** working tree

### FIX-015: Router Recognition of Exit Commands and Schema Inspection Patterns [shared]
- **Triggered by:** Edge cases L16 (`exit / quit / \q / bye`) and L31 (`SHOW TABLES / DESCRIBE <table-name>`)
- **Symptom:** `exit`, `quit`, and `SHOW TABLES` were classified as ambiguous natural language queries and triggered `CLARIFICATION_NEEDED` instead of executing directly.
- **Root cause:**
  1. `IntentRouter.route` command patterns only checked commands starting with `.`, `/`, `\`, `@`, omitting plain text shell exit words (`exit`, `quit`, `bye`).
  2. `_SCHEMA_PATTERNS` regex lacked `tables` in `show (tables|...)` and only matched `describe schema` instead of `describe <table>`.
- **Change:** `src/unsql/runtime/router.py` (added exit command pattern and expanded `_SCHEMA_PATTERNS`).
- **Scope:** SHARED (benefits all engines).
- **Regression test:** `test_l4.py` / `edge_lmn.py` L16, L31
- **Could affect:** Router classification of short exit words and table inspection statements.
- **Gate rerun after fix:** L16, L31 (Passed)
- **Commit:** working tree
