# IBM Db2 (SQL PL) End-to-End Architecture Notes

This document maps the complete IBM Db2 (SQL PL) execution pipeline in UNSQL from REPL input to rendered output, identifying shared versus Db2-specific modules to evaluate blast radius during implementation and fixes.

---

## 1. End-to-End Pipeline Map

| Stage | Module & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **1. REPL Input & Protocol** | `clients/tui/app/model.go`<br/>`clients/tui/protocol/protocol.go`<br/>`src/unsql/uiserver/server.py` | Shared | Handles keyboard events in Bubble Tea v2, frames JSON `submit_request` over stdio to Python core `UIProtocolServer.handle_frame`. |
| **2. Routing & Intent** | `src/unsql/runtime/router.py`<br/>`IntentRouter.route_intent` | Shared | Distinguishes slash commands (`/help`, `/mode`, `/model`), direct SQL, meta questions, shell exit words, and natural-language database requests. Rejects blanket privilege escalation and routes destructive operations to mutation. |
| **3. Live Grounding** | `src/unsql/runtime/grounding.py`<br/>`src/unsql/engines/db2.py`<br/>`Db2EngineAdapter.introspect` | **Db2-Specific** | Introspects tables, views, columns, foreign keys, and indexes via `SYSCAT.TABLES`, `SYSCAT.COLUMNS`, `SYSCAT.TABCONST`, `SYSCAT.KEYCOLUSE`, `SYSCAT.INDEXES`, `SYSCAT.ROUTINES`, and `SYSCAT.TRIGGERS`. Produces canonical `SchemaSnapshot` with SHA-256 fingerprint. Queries `SYSIBMADM.ENV_INST_INFO` / `SYSPROC.ENV_GET_INST_INFO()` for engine release version. |
| **4. Planning & Prompts** | `src/unsql/runtime/planner.py`<br/>`src/unsql/engines/guidance.py`<br/>`SingleStepPlanner` | Mixed (Shared + Db2 Guidance) | Builds prompt with schema context and Db2 dialect rules:<br/>- Unquoted identifiers uppercase; double quotes for case-sensitivity.<br/>- Strings: `CONCAT()` or `\|\|`, single quotes doubled (`''`), `TRIM()`, case-sensitive comparisons by default.<br/>- Row limits: `FETCH FIRST n ROWS ONLY` / `OFFSET n ROWS` (no `LIMIT` unless compatibility vector enabled).<br/>- Recursive queries: `WITH` without `RECURSIVE`.<br/>- Output from DML: `SELECT ... FROM FINAL TABLE (INSERT/UPDATE/DELETE ...)`.<br/>- Dual replacement: `SYSIBM.SYSDUMMY1` or `VALUES (...)`.<br/>- Procedural units: SQL PL `CREATE [OR REPLACE] PROCEDURE/FUNCTION/TRIGGER`, `BEGIN [ATOMIC] ... END`, `SIGNAL SQLSTATE`, `GET DIAGNOSTICS`. No CLP terminator (`@`) sent to server.<br/>- Denial: No `EXPORT/IMPORT/LOAD`, `ADMIN_CMD` OS access, `db2stop`, or privilege escalation. |
| **5. NVIDIA NIM Inference** | `src/unsql/providers/adapters.py`<br/>`OpenAICompatibleAdapter.generate` | Shared | Sends generation request with strict schema constraint or response format to NVIDIA NIM API (`nvidia/nemotron-3-ultra-550b-a55b` or `poolside/laguna-xs-2.1`). Concurrency 1, 30 RPM cap, exponential backoff on 429, zero key logging. |
| **6. SQL Extraction & Parsing** | `src/unsql/providers/validator.py`<br/>`src/unsql/sql/parser.py`<br/>`parse_statement(..., dialect="db2")` | Mixed (Shared + Dialect Parser) | Strips markdown fences, normalizes dialect, splits statements, preserves compound SQL PL blocks as single statements. Enforces dialect-leak checks. |
| **7. SQL Analysis & Risk** | `src/unsql/sql/analyzer.py`<br/>`src/unsql/sql/db2_analyzer.py`<br/>`src/unsql/sql/denied_db2.toml` | **Db2-Specific & Shared** | Analyzes Db2 SQL AST, extracts target tables and columns, classifies statement risk classes (`read`, `write`, `broad_write`, `destructive`, `privileged`, etc.). Flags file/OS procedures (`ADMIN_CMD`, `LOAD`, `EXPORT`) and instance management as unpermitted/privileged. |
| **8. Policy & Approvals** | `src/unsql/policy/evaluator.py`<br/>`src/unsql/policy/broker.py` | Shared | Evaluates rules, managed policy (`policy.toml`), and execution mode (`plan` vs `build`). Destructive actions (`DROP TABLE`, `TRUNCATE TABLE ... IMMEDIATE`, unconstrained `DELETE`) and programmable object definitions generate interactive approval challenges. |
| **9. Gateway Dispatch** | `src/unsql/runtime/gateway.py`<br/>`ExecutionGateway.execute` | Shared | Checks schema drift against baseline snapshot. Writes intent event to audit log (`fsync`). Mints HMAC-SHA256 `ExecutionTicket`. |
| **10. Adapter Execution** | `src/unsql/engines/db2.py`<br/>`Db2EngineAdapter.execute_unit` | **Db2-Specific** | Validates ticket. Connects via `ibm_db` / `ibm_db_dbi` driver. Enforces transactional DDL, savepoints (`SAVEPOINT ... ON ROLLBACK RETAIN CURSORS`), query timeout (`SQL_ATTR_QUERY_TIMEOUT`), and session tags (`SYSPROC.WLM_SET_CLIENT_INFO`). Maps SQLCODE / SQLSTATE (e.g. SQL0104N, SQL0204N, SQL0803N, SQL0668N reorg-pending) to `EngineError` taxonomy. |
| **11. Result Verification** | `src/unsql/runtime/verifier.py`<br/>`verify_postconditions` | Shared | Evaluates row counts, table existence, and postconditions. |
| **12. Audit Trail** | `src/unsql/events/audit.py`<br/>`AuditWriter.append` | Shared | Appends outcome event to session JSONL with SHA-256 hash chaining (`seq`, `prev_hash`, `hash`) and redacts all secrets. |
| **13. UI Rendering** | `clients/tui/app/view.go` | Shared | Formats table in whitespace-separated layout without ASCII jail fences; shows status line, execution time, and model badge. Streams row data over EventBus. |

---

## 2. Blast Radius Guidelines

- **Db2-Specific Components**:
  - `src/unsql/engines/db2.py` (`Db2EngineAdapter`, `ibm_db` binding, error code mapping)
  - `src/unsql/sql/db2_analyzer.py` (Db2-specific AST analysis and catalog classification)
  - `src/unsql/sql/denied_db2.toml` (Db2 denied commands and functions)
  - `src/unsql/sql/functions_db2.toml` (Db2 built-in function allow-list)
  - `DB2_CAPABILITIES` in `src/unsql/engines/capabilities.py`
  - Db2 guidance fragments in `src/unsql/runtime/planner.py`
  *Changes here affect only IBM Db2.*

- **Shared Components**:
  - `src/unsql/runtime/gateway.py` (ExecutionGateway)
  - `src/unsql/runtime/orchestrator.py` (SessionOrchestrator)
  - `src/unsql/runtime/planner.py` (Shared prompt templates, context wrapping)
  - `src/unsql/sql/analyzer.py` (Resource extraction, statement classification)
  - `src/unsql/sql/parser.py` (Shared statement splitter, dialect normalization)
  - `src/unsql/providers/adapters.py` (NVIDIA client transport, rate limits)
  *Changes to shared code require running all verified engine gates (`engine-postgres-verified`, `engine-access-verified`, `engine-aurora-verified`) to guarantee zero regressions.*
