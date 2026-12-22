# Microsoft Access (ACE/Jet SQL) End-to-End Architecture Notes

This document maps the complete Microsoft Access (ACE/Jet SQL) execution pipeline in UNSQL from REPL input to rendered output, identifying shared versus Access-specific modules to evaluate blast radius during implementation and fixes.

---

## 1. End-to-End Pipeline Map

| Stage | Module & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **1. REPL Input & Protocol** | `clients/tui/app/model.go`<br/>`clients/tui/protocol/protocol.go`<br/>`src/unsql/uiserver/server.py` | Shared | Handles keyboard events in Bubble Tea v2, frames JSON `submit_request` over stdio to Python core `UIProtocolServer.handle_frame`. |
| **2. Routing & Intent** | `src/unsql/runtime/router.py`<br/>`IntentRouter.route_intent` | Shared | Distinguishes slash commands (`/help`, `/mode`, `/model`), direct SQL, meta questions, shell exit words, and natural-language database requests. |
| **3. Live Grounding** | `src/unsql/runtime/grounding.py`<br/>`src/unsql/engines/access.py`<br/>`AccessEngineAdapter.introspect` | **Access-Specific** | Introspects tables, views, columns, and indexes via ODBC catalog functions (`tables()`, `columns()`, `statistics()`). Filters out system tables (`MSys*`, `~TMP*`). Produces canonical `SchemaSnapshot` with SHA-256 fingerprint. |
| **4. Planning & Prompts** | `src/unsql/runtime/planner.py`<br/>`src/unsql/engines/guidance.py` | Mixed (Shared + Access Guidance) | Builds prompt with schema context and Microsoft Access ACE/Jet dialect rules: `TOP n`, no `LIMIT`, `TRANSFORM ... PIVOT` crosstabs, parenthesized joins `((a INNER JOIN b ON ...) INNER JOIN c ON ...)`, `IIf`/`Switch` instead of `CASE`, `&` string concatenation, `#yyyy-mm-dd#` date literals, single-statement per execute, and empirical allow-list (`DAvg`, `IIf`, `IsNull`; no `Nz`). |
| **5. NVIDIA NIM Inference** | `src/unsql/providers/adapters.py`<br/>`OpenAICompatibleAdapter.generate` | Shared | Sends generation request with strict schema constraint or response format to NVIDIA NIM API. Concurrency 1, 30 RPM cap, exponential backoff on 429, zero key logging. |
| **6. SQL Extraction & Parsing** | `src/unsql/providers/validator.py`<br/>`src/unsql/sql/parser.py`<br/>`parse_statement(..., dialect="access")` | Mixed (Shared + Access Dialect) | Strips markdown fences, normalizes `access` dialect (using `tsql` parsing rules for bracketed identifiers, `TOP n`, `#date#`), recognizes native `TRANSFORM ... PIVOT` commands. Rejects multi-statement batches (`SELECT ...; UPDATE ...`). |
| **7. SQL Analysis & Risk** | `src/unsql/sql/analyzer.py` | Shared | Extracts target tables/columns, classifies statement kinds (crosstab `TRANSFORM` classified as `select`), checks risk class against 9 `RiskClass` values. |
| **8. Policy & Approvals** | `src/unsql/policy/evaluator.py`<br/>`src/unsql/policy/broker.py` | Shared | Evaluates rules, managed policy (`policy.toml`), and execution mode (`plan` vs `build`). Destructive actions (`DROP TABLE`, `DELETE` without `WHERE`, `SELECT ... INTO` overwrites) generate interactive approval challenges. |
| **9. Gateway Dispatch** | `src/unsql/runtime/gateway.py`<br/>`ExecutionGateway.execute` | Shared | Checks schema drift against baseline snapshot. Writes intent event to audit log (`fsync`). Mints HMAC-SHA256 `ExecutionTicket`. |
| **10. Adapter Execution** | `src/unsql/engines/access.py`<br/>`AccessEngineAdapter.execute` | **Access-Specific** | Validates ticket. Connects via 64-bit `pyodbc` to `Microsoft Access Driver (*.mdb, *.accdb)`. Translates named `:param` to positional `?`. Enforces single-statement execution. Normalizes ODBC error codes (`42000`, `42S02`, `07002`). |
| **11. Result Verification** | `src/unsql/runtime/verifier.py`<br/>`verify_postconditions` | Shared | Evaluates row counts, table existence, and postconditions. |
| **12. Audit Trail** | `src/unsql/events/audit.py`<br/>`AuditWriter.append` | Shared | Appends outcome event to session JSONL with SHA-256 hash chaining (`seq`, `prev_hash`, `hash`) and redacts all secrets. |
| **13. UI Rendering** | `clients/tui/app/view.go` | Shared | Formats table in whitespace-separated layout without ASCII jail fences; shows status line, execution time, and model badge. Streams row data over EventBus. |

---

## 2. Blast Radius Guidelines

- **Access-Specific Components**:
  - `src/unsql/engines/access.py` (ODBC connection, introspection, error normalization, single-statement execution)
  - `ACCESS_CAPABILITIES` in `src/unsql/engines/capabilities.py`
  - Access guidance fragment in `src/unsql/runtime/planner.py`
  - Access native commands in `src/unsql/sql/parser.py`
  *Changes here affect only Microsoft Access.*

- **Shared Components**:
  - `src/unsql/runtime/gateway.py` (ExecutionGateway)
  - `src/unsql/runtime/orchestrator.py` (SessionOrchestrator)
  - `src/unsql/runtime/planner.py` (Shared prompt templates, context wrapping)
  - `src/unsql/sql/analyzer.py` (Resource extraction, statement classification)
  - `src/unsql/sql/parser.py` (Shared statement splitter, dialect normalization)
  - `src/unsql/providers/adapters.py` (NVIDIA client transport, rate limits)
  *Changes to shared code require running verified engine gates (`engine-postgres-verified`) to guarantee zero regressions.*
