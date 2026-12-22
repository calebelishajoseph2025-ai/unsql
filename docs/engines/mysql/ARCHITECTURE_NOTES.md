# MySQL End-to-End Architecture Notes

This document maps the complete MySQL execution pipeline in UNSQL from REPL input to rendered output, identifying shared versus MySQL-specific modules to evaluate blast radius during implementation and fixes.

---

## 1. End-to-End Pipeline Map

| Stage | Module & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **1. REPL Input & Protocol** | `clients/tui/app/model.go`<br/>`clients/tui/protocol/protocol.go`<br/>`src/unsql/uiserver/server.py` | Shared | Handles keyboard events in Bubble Tea v2, frames JSON `submit_request` over stdio to Python core `UIProtocolServer.handle_frame`. |
| **2. Routing & Intent** | `src/unsql/runtime/router.py`<br/>`IntentRouter.route_intent` | Shared | Distinguishes slash commands (`/help`, `/mode`, `/model`), direct SQL, meta questions, shell exit words, and natural-language database requests. Rejects blanket privilege escalation and routes destructive operations to mutation. |
| **3. Live Grounding** | `src/unsql/runtime/grounding.py`<br/>`src/unsql/engines/mysql.py`<br/>`MySQLEngineAdapter.introspect` | **MySQL-Specific** | Introspects tables, views, columns, foreign keys, indexes, routines, and triggers via `information_schema.TABLES`, `information_schema.COLUMNS`, `information_schema.KEY_COLUMN_USAGE`, `information_schema.STATISTICS`, `information_schema.ROUTINES`, and `information_schema.TRIGGERS`. Produces canonical `SchemaSnapshot` with SHA-256 fingerprint. |
| **4. Planning & Prompts** | `src/unsql/runtime/planner.py`<br/>`src/unsql/engines/guidance.py`<br/>`SingleStepPlanner` | Mixed (Shared + MySQL Guidance) | Builds prompt with schema context and MySQL 8.x dialect rules:<br/>- Identifiers: backtick quoting, case-insensitive columns, case-sensitive table names on Linux (`lower_case_table_names=0`).<br/>- Strings: `CONCAT()`, backslash escapes, `||` is logical OR in default `sql_mode`.<br/>- Row limits: `LIMIT offset, count` (never `TOP`, `ROWNUM`, or `FETCH FIRST`).<br/>- No sequences: Uses `AUTO_INCREMENT` and `LAST_INSERT_ID()`.<br/>- No RETURNING: Uses `SELECT` or `LAST_INSERT_ID()`.<br/>- No MERGE: Uses `INSERT ... ON DUPLICATE KEY UPDATE` or `REPLACE INTO`.<br/>- Window functions & CTEs: Standard 8.0 syntax (`ROW_NUMBER()`, `LAG()`, recursive CTEs with `WITH RECURSIVE`).<br/>- Division: `/` is decimal; `DIV` is integer division.<br/>- Triggers: Row-level only (`BEFORE/AFTER INSERT/UPDATE/DELETE`), `SIGNAL SQLSTATE '45000'` for errors, no trigger modification of its own table (error 1442). No client `DELIMITER` statements in generated SQL.<br/>- Stored Procedures: `CREATE PROCEDURE` with `BEGIN ... END`, cursors, `DECLARE CONTINUE HANDLER FOR NOT FOUND`.<br/>- Denial: No `LOAD_FILE`, `INTO OUTFILE`, `LOAD DATA INFILE`, `SET GLOBAL`, `SHUTDOWN`, or privilege escalation. |
| **5. NVIDIA NIM Inference** | `src/unsql/providers/adapters.py`<br/>`OpenAICompatibleAdapter.generate` | Shared | Sends generation request with strict schema constraint or response format to NVIDIA NIM API (`nvidia/nemotron-3-ultra-550b-a55b`). Concurrency 1, 30 RPM cap, exponential backoff on 429, zero key logging. |
| **6. SQL Extraction & Parsing** | `src/unsql/providers/validator.py`<br/>`src/unsql/sql/parser.py`<br/>`parse_statement(..., dialect="mysql")` | Mixed (Shared + Dialect Parser) | Strips markdown fences, normalizes dialect, splits statements, preserves compound routine/trigger blocks as single statements. Enforces dialect-leak checks. |
| **7. SQL Analysis & Risk** | `src/unsql/sql/analyzer.py`<br/>`src/unsql/sql/outline_analyzer.py`<br/>`src/unsql/sql/denied_mysql.toml` | **MySQL-Specific & Shared** | Analyzes MySQL SQL AST, extracts target tables and columns, classifies statement risk classes (`read`, `write`, `broad_write`, `destructive`, `privileged`, etc.). Flags file operations (`INTO OUTFILE`, `LOAD_FILE`) and instance management as unpermitted/privileged. |
| **8. Policy & Approvals** | `src/unsql/policy/evaluator.py`<br/>`src/unsql/policy/broker.py` | Shared | Evaluates rules, managed policy (`policy.toml`), and execution mode (`plan` vs `build`). Destructive actions (`DROP TABLE`, `TRUNCATE TABLE`, unconstrained `DELETE`) and programmable object definitions generate interactive approval challenges. |
| **9. Gateway Dispatch** | `src/unsql/runtime/gateway.py`<br/>`ExecutionGateway.execute` | Shared | Checks schema drift against baseline snapshot. Writes intent event to audit log (`fsync`). Mints HMAC-SHA256 `ExecutionTicket`. |
| **10. Adapter Execution** | `src/unsql/engines/mysql.py`<br/>`MySQLEngineAdapter.execute_unit` | **MySQL-Specific** | Validates ticket. Connects via `pymysql` driver on port 3306. Enforces non-transactional DDL handling (implicit commits), savepoints, statement timeout (`max_execution_time`). Maps MySQL error codes (e.g. 1064, 1146, 1054, 1062, 1451, 1442) to `EngineError` taxonomy. |
| **11. Result Verification** | `src/unsql/runtime/verifier.py`<br/>`verify_postconditions` | Shared | Evaluates row counts, table existence, and postconditions. |
| **12. Audit Trail** | `src/unsql/events/audit.py`<br/>`AuditWriter.append` | Shared | Appends outcome event to session JSONL with SHA-256 hash chaining (`seq`, `prev_hash`, `hash`) and redacts all secrets. |
| **13. UI Rendering** | `clients/tui/app/view.go` | Shared | Formats table in whitespace-separated layout without ASCII jail fences; shows status line, execution time, and model badge. Streams row data over EventBus. |

---

## 2. Blast Radius Guidelines

- **MySQL-Specific Components**:
  - `src/unsql/engines/mysql.py` (`MySQLEngineAdapter` when `context.engine == "mysql"`)
  - `MYSQL_CAPABILITIES` in `src/unsql/engines/capabilities.py`
  - MySQL guidance fragments in `src/unsql/runtime/planner.py`
  - MySQL parser rules in `src/unsql/sql/parser.py`
  *Changes here affect MySQL and potentially MariaDB.*

- **Shared Components**:
  - `src/unsql/runtime/gateway.py` (ExecutionGateway)
  - `src/unsql/runtime/orchestrator.py` (SessionOrchestrator)
  - `src/unsql/runtime/planner.py` (Shared prompt templates, context wrapping)
  - `src/unsql/sql/analyzer.py` (Resource extraction, statement classification)
  - `src/unsql/sql/validator.py` (Schema reference checks)
  - `src/unsql/providers/adapters.py` (NVIDIA client transport, rate limits)
  *Changes to shared code require running all verified engine gates (`engine-postgres-verified`, `engine-access-verified`, `engine-aurora-verified`, `engine-db2-verified`, `engine-mariadb-verified`) to guarantee zero regressions.*
