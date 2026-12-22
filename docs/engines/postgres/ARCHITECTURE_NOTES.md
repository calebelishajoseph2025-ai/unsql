# PostgreSQL End-to-End Architecture Notes

This document maps the complete PostgreSQL execution pipeline in UNSQL from REPL input to rendered output, noting shared versus PostgreSQL-specific modules to evaluate blast radius during fixes and enhancements.

---

## 1. End-to-End Pipeline Map

| Stage | Module & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **1. REPL Input & Protocol** | `clients/tui/app/model.go`<br/>`clients/tui/protocol/protocol.go`<br/>`src/unsql/uiserver/server.py` | Shared | Handles keyboard events in Bubble Tea v2, frames JSON `submit_request` over stdio to Python core `UIProtocolServer.handle_frame`. |
| **2. Routing & Intent** | `src/unsql/runtime/router.py`<br/>`IntentRouter.route_intent` | Shared | Distinguishes slash commands (`/help`, `/mode`, `/model`), direct SQL, meta questions, shell exit words, and natural-language database requests. |
| **3. Live Grounding** | `src/unsql/runtime/grounding.py`<br/>`src/unsql/engines/postgres.py`<br/>`PostgresEngineAdapter.introspect` | **Postgres-Specific** | Introspects tables, views, columns, keys, triggers, routines, sequences, enums, domains, and materialized views via `information_schema` and `pg_catalog`. Produces canonical `SchemaSnapshot` with SHA-256 fingerprint. |
| **4. Planning & Prompts** | `src/unsql/runtime/planner.py`<br/>`src/unsql/engines/guidance.py` | Mixed (Shared + Postgres Guidance) | Builds prompt with schema context and PostgreSQL dialect rules: 63-byte identifiers, lowercase folding, `NULLS LAST` on desc, `gen_random_uuid()`, `LATERAL`, `ON CONFLICT`, `WITH RECURSIVE`, `RETURNING`, `plpgsql` $$ ... $$, invoker rights. |
| **5. NVIDIA NIM Inference** | `src/unsql/providers/adapters.py`<br/>`OpenAICompatibleAdapter.generate` | Shared | Sends generation request with strict schema constraint or response format to NVIDIA NIM API. Concurrency 1, backoff on 429, no key logging. |
| **6. SQL Extraction & Parsing** | `src/unsql/providers/validator.py`<br/>`src/unsql/sql/parser.py`<br/>`parse_statement(..., dialect="postgres")` | Mixed (Shared + Postgres Dialect) | Strips markdown code fences, validates JSON envelope, extracts SQL, parses AST via `sqlglot`. Recognizes native administrative/role commands. Detects `DO $$ ... $$`, `CREATE FUNCTION ... $$ ... $$`. Rejects multi-statements. |
| **7. SQL Analysis & Risk** | `src/unsql/sql/analyzer.py`<br/>`src/unsql/sql/outline_analyzer.py`<br/>`PostgresProceduralLexer` | Mixed (Shared + Postgres Lexer) | Extracts target tables/columns, checks `functions_postgres.toml`, catches `EXPLAIN ANALYZE` writes, detects CTE mutations. Recognizes array comparison quantifiers (`ALL`/`ANY`). Classifies `SECURITY DEFINER` routines as privileged. Classifies statements into 9 `RiskClass` values. |
| **8. Policy & Approvals** | `src/unsql/policy/evaluator.py`<br/>`src/unsql/policy/broker.py` | Shared | Evaluates rules, managed policy (`policy.toml`), and execution mode. If approval required, sends challenge frame to TUI/harness with statement diff, impact, and undo availability. |
| **9. Gateway Dispatch** | `src/unsql/runtime/gateway.py`<br/>`ExecutionGateway.execute` | Shared | Checks schema drift against baseline. Writes intent event to audit log (`fsync`). Mints HMAC-SHA256 `ExecutionTicket`. |
| **10. Adapter Execution** | `src/unsql/engines/postgres.py`<br/>`PostgresEngineAdapter.execute` | **Postgres-Specific** | Validates ticket. Connects via `psycopg 3`. Executes inside transaction with savepoints. Measures write delta via `pg_stat_xact_all_tables` before/after. Captures `conn.notices`. Normalizes SQLSTATE (Class 57P, Class 08, Class 53 to disconnect errors). |
| **11. Result Verification** | `src/unsql/runtime/verifier.py`<br/>`verify_postconditions` | Mixed (Shared + Postgres Verification) | Re-introspects modified objects or queries row counts to verify stated postconditions. Retains postconditions across repair steps. |
| **12. Audit Trail** | `src/unsql/events/audit.py`<br/>`AuditWriter.append` | Shared | Appends outcome event to session JSONL with SHA-256 hash chaining (`seq`, `prev_hash`, `hash`) and redacts all secrets. |
| **13. UI Rendering** | `clients/tui/app/view.go`<br/>`clients/tui/app/table.go` | Shared | Formats table in whitespace-separated layout without ASCII jail fences; shows status line, execution time, and model badge. Streams row data over EventBus. |

---

## 2. Blast Radius Guidelines

- **Postgres-Only Components**:
  - `src/unsql/engines/postgres.py` (introspection, connection, notice capture, xact stats, error normalization)
  - `src/unsql/sql/outline_analyzer.py` (`PostgresProceduralLexer`)
  - `src/unsql/sql/functions_postgres.toml`
  - Guidance functions specific to PostgreSQL dialect in `src/unsql/engines/guidance.py`
  - `_NATIVE_COMMANDS["postgres"]` in `src/unsql/sql/parser.py`
  *Changes here affect only PostgreSQL.*

- **Shared Components**:
  - `src/unsql/runtime/gateway.py` (ExecutionGateway)
  - `src/unsql/runtime/orchestrator.py` (SessionOrchestrator)
  - `src/unsql/runtime/planner.py` (Prompt templates, context formatting)
  - `src/unsql/runtime/plan_validator.py` (Plan step validation, target scope tables)
  - `src/unsql/runtime/router.py` (Input normalization, intent classification, safety refusal)
  - `src/unsql/sql/analyzer.py` (Resource extraction, general AST classification)
  - `src/unsql/sql/parser.py` (Statement splitting, markdown fence stripping)
  - `src/unsql/providers/adapters.py` (NVIDIA client transport, rate limits, backoff)
  - `src/unsql/uiserver/server.py` (Result frame streaming, secret scrubbing)
  *Changes here require running the shared regression suite to ensure no breakage on SQLite, DuckDB, or other engines.*

---

## 3. Verified PostgreSQL Architectural Invariants

1. **Non-Superuser Privilege Isolation:** The connecting role is strictly unprivileged (`rolsuper = False`). Privileged administrative commands (`COPY ... TO PROGRAM`, `ALTER SYSTEM`, `lo_import`) are blocked by both engine permissions and safety refusal filters.
2. **SQLSTATE Error Normalization:** PostgreSQL Class 57P (`57P01` admin shutdown, `57P02` crash shutdown, `57P03` cannot connect now, `57P04` database dropped, `57P05` idle session timeout), Class 08 (`08006` connection failure, SSL failure), and Class 53 (`53300` too many connections) normalize to `ErrorCode.ENGINE_CONNECT_FAILED` to trigger auto-reconnection rather than unhandled aborts.
3. **Markdown Fence Normalization:** User and LLM inputs containing ````sql ... ```` are stripped prior to AST parsing, preventing false syntax errors while preserving raw SQL contents.
4. **Multi-Table Destructive CASCADE:** Destructive operations spanning the entire database (`truncate everything`, `drop all tables`) are planned as a single multi-table CASCADE action, ensuring a single atomic approval card rather than fragmented, dangerous table-by-table approvals.
5. **Array Quantifier AST Recognition:** PostgreSQL array comparison quantifiers (`= ANY(...)`, `<> ALL(...)`) are recognized as valid comparison expressions rather than unknown routine invocations.
