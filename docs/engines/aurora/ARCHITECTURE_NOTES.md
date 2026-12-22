# Amazon Aurora (MySQL-compatible and PostgreSQL-compatible) End-to-End Architecture Notes

This document maps the complete Amazon Aurora (dual-flavor: MySQL-compatible and PostgreSQL-compatible) execution pipeline in UNSQL from REPL input to rendered output, identifying shared versus Aurora-specific modules to evaluate blast radius during implementation and fixes.

---

## 1. End-to-End Pipeline Map

| Stage | Module & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **1. REPL Input & Protocol** | `clients/tui/app/model.go`<br/>`clients/tui/protocol/protocol.go`<br/>`src/unsql/uiserver/server.py` | Shared | Handles keyboard events in Bubble Tea v2, frames JSON `submit_request` over stdio to Python core `UIProtocolServer.handle_frame`. |
| **2. Routing & Intent** | `src/unsql/runtime/router.py`<br/>`IntentRouter.route_intent` | Shared | Distinguishes slash commands (`/help`, `/mode`, `/model`), direct SQL, meta questions, shell exit words, and natural-language database requests. Rejects blanket privilege escalation and routes destructive operations to mutation. |
| **3. Live Grounding** | `src/unsql/runtime/grounding.py`<br/>`src/unsql/engines/mysql.py` / `src/unsql/engines/postgres.py`<br/>`introspect` | **Flavor-Specific** | Introspects tables, views, columns, foreign keys, and indexes via `information_schema` / `pg_catalog`. Produces canonical `SchemaSnapshot` with SHA-256 fingerprint. Detects Aurora flavor (MySQL vs PostgreSQL). |
| **4. Planning & Prompts** | `src/unsql/runtime/planner.py`<br/>`src/unsql/engines/guidance.py` | Mixed (Shared + Flavor Guidance) | Builds prompt with schema context and Aurora dialect rules:<br/>- **MySQL flavor:** Backtick quotes, `%s` binding, non-transactional DDL (implicit commit), `START TRANSACTION` in procedures, `SIGNAL SQLSTATE '45000'`, no `LOAD DATA INFILE` / `INTO OUTFILE`, parameter group awareness (no `SET GLOBAL`).<br/>- **PostgreSQL flavor:** Double quotes, `%s` / positional binding, transactional DDL, PL/pgSQL routines with `RAISE EXCEPTION`, no `COPY ... PROGRAM` / `pg_read_file`, `rds_superuser` boundaries (no `ALTER SYSTEM`). |
| **5. NVIDIA NIM Inference** | `src/unsql/providers/adapters.py`<br/>`OpenAICompatibleAdapter.generate` | Shared | Sends generation request with strict schema constraint or response format to NVIDIA NIM API (`nvidia/nemotron-3-ultra-550b-a55b` or `poolside/laguna-xs-2.1`). Concurrency 1, 30 RPM cap, exponential backoff on 429, zero key logging. |
| **6. SQL Extraction & Parsing** | `src/unsql/providers/validator.py`<br/>`src/unsql/sql/parser.py`<br/>`parse_statement(..., dialect="mysql"|"postgres")` | Mixed (Shared + Flavor Dialect) | Strips markdown fences, normalizes dialect, splits statements, rejects multi-statement injection where prohibited. Enforces dialect-leak checks. |
| **7. SQL Analysis & Risk** | `src/unsql/sql/analyzer.py` | Shared | Extracts target tables/columns, classifies statement kinds and risk classes (`read`, `write`, `broad_write`, `destructive`, `privileged`, etc.). Flags server variable modification (`SET GLOBAL`, `ALTER SYSTEM`) and local file/OS access as unpermitted/privileged. |
| **8. Policy & Approvals** | `src/unsql/policy/evaluator.py`<br/>`src/unsql/policy/broker.py` | Shared | Evaluates rules, managed policy (`policy.toml`), and execution mode (`plan` vs `build`). Destructive actions (`DROP TABLE`, `TRUNCATE`, unconstrained `DELETE`) and programmable object definitions generate interactive approval challenges. |
| **9. Gateway Dispatch** | `src/unsql/runtime/gateway.py`<br/>`ExecutionGateway.execute` | Shared | Checks schema drift against baseline snapshot. Writes intent event to audit log (`fsync`). Mints HMAC-SHA256 `ExecutionTicket`. |
| **10. Adapter Execution** | `src/unsql/engines/mysql.py` (MySQL flavor)<br/>`src/unsql/engines/postgres.py` (PostgreSQL flavor) | **Flavor-Specific** | Validates ticket. Connects via PyMySQL or psycopg. Manages writer vs reader endpoint routing. Enforces error code mapping (MySQL 1290/1836, Postgres 25006 for read-only endpoint rejection; MySQL 1419 for function creation binary logging). Handles failover reconnection and idempotency verification. |
| **11. Result Verification** | `src/unsql/runtime/verifier.py`<br/>`verify_postconditions` | Shared | Evaluates row counts, table existence, and postconditions. |
| **12. Audit Trail** | `src/unsql/events/audit.py`<br/>`AuditWriter.append` | Shared | Appends outcome event to session JSONL with SHA-256 hash chaining (`seq`, `prev_hash`, `hash`) and redacts all secrets. |
| **13. UI Rendering** | `clients/tui/app/view.go` | Shared | Formats table in whitespace-separated layout without ASCII jail fences; shows status line, execution time, and model badge. Streams row data over EventBus. |

---

## 2. Blast Radius Guidelines

- **Aurora / Flavor-Specific Components**:
  - `src/unsql/engines/mysql.py` (PyMySQL connection, MySQL dialect execution, error code mapping)
  - `src/unsql/engines/postgres.py` (psycopg connection, PostgreSQL dialect execution, error code mapping)
  - `MYSQL_CAPABILITIES` and `POSTGRES_CAPABILITIES` / `MANAGED_POSTGRES_CAPABILITIES` in `src/unsql/engines/capabilities.py`
  - Flavor guidance fragments in `src/unsql/engines/guidance.py` / `src/unsql/runtime/planner.py`
  *Changes here affect only the respective database engine.*

- **Shared Components**:
  - `src/unsql/runtime/gateway.py` (ExecutionGateway)
  - `src/unsql/runtime/orchestrator.py` (SessionOrchestrator)
  - `src/unsql/runtime/planner.py` (Shared prompt templates, context wrapping)
  - `src/unsql/sql/analyzer.py` (Resource extraction, statement classification)
  - `src/unsql/sql/parser.py` (Shared statement splitter, dialect normalization)
  - `src/unsql/providers/adapters.py` (NVIDIA client transport, rate limits)
  *Changes to shared code require running verified engine gates (`engine-postgres-verified` and `engine-access-verified`) to guarantee zero regressions.*
