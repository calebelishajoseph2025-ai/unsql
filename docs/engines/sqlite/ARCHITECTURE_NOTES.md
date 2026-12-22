# SQLite Architecture Notes & Blast Radius Map

## 1. End-to-End Pipeline & Component Mapping

| Stage | Files & Functions | Scope | Description & Blast Radius |
|---|---|---|---|
| **REPL Input & UI** | `clients/tui/app/model.go`, `src/unsql/workflow/app_service.py:AppService.execute_turn` | SHARED | Handles user input framing, slash commands, REPL turns, table rendering, approval cards. Shared across all 10 engines. |
| **Request Routing** | `src/unsql/runtime/router.py:RequestRouter.route` | SHARED | Normalizes input, detects direct SQL vs NL vs slash commands, checks for privilege escalation/destructive attempts. |
| **Schema Grounding** | `src/unsql/engines/introspection.py:introspect_sqlite`, `src/unsql/engines/sqlite.py:SqliteEngineAdapter.introspect` | SQLite-Specific | Uses `PRAGMA table_info`, `PRAGMA foreign_key_list`, `sqlite_master` to build `SchemaSnapshot`. Does not affect other engines. |
| **Plan & Prompt Construction** | `src/unsql/runtime/planner.py:SingleStepPlanner.propose_plan` | SHARED with SQLite Grounding | Assembles system prompt, schema snapshot, function allow-lists, and engine-specific grounding section (`elif engine_name == "sqlite":`). |
| **Function Allow-List** | `src/unsql/sql/functions_sqlite.toml` | SQLite-Specific | Declares allowed scalar, aggregate, window, and math functions for SQLite (`raise`, `json_extract`, `json_each`, `julianday`, etc.). |
| **NVIDIA Provider Call** | `src/unsql/providers/adapters.py:NvidiaNimAdapter.complete` | SHARED | Pinned model `nvidia/nemotron-3-ultra-550b-a55b` via NIM, temperature 0.0, concurrency 1. Enforces rate limits and retry backoff. |
| **SQL Extraction & Parsing** | `src/unsql/sql/parser.py:SqlParser` | SHARED | Strips markdown fences, parses and splits statements using sqlglot dialect `sqlite`. |
| **AST Analysis & Risk Classification** | `src/unsql/sql/analyzer.py:SqlAnalyzer`, `src/unsql/sql/outline_analyzer.py:_analyze_sqlite` | SHARED & SQLite-Specific | Traverses AST, extracts affected resources (tables/columns), classifies mutation risk (`read`, `bounded_write`, `programmable_definition`, `destructive_structural`). SQLite trigger analysis in `outline_analyzer.py`. |
| **Policy & Approval Broker** | `src/unsql/policy/managed.py:ManagedPolicyEvaluator`, `src/unsql/policy/broker.py:ApprovalBroker` | SHARED | Evaluates risk against managed policy, prompts operator for approvals with pre-execution diff/impact preview. |
| **Execution Gateway** | `src/unsql/runtime/gateway.py:ExecutionGateway.execute_step` | SHARED | Validates execution ticket, coordinates transactional execution, rollback, and audit logging. |
| **Engine Adapter (Execution)** | `src/unsql/engines/sqlite.py:SqliteEngineAdapter` | SQLite-Specific | Executes SQL via standard library `sqlite3` using manual transaction control (`isolation_level=None`), `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, savepoints, `query_only`, and `set_progress_handler` for timeout cancellation. |
| **Result Verification** | `src/unsql/runtime/verifier.py:PostconditionVerifier.verify` | SHARED | Verifies postconditions (`table_exists`, `row_exists`, `row_absent`, `row_count_delta`). |
| **Audit & Telemetry** | `src/unsql/runtime/gateway.py:ExecutionGateway._log_audit` | SHARED | Records intent, executed SQL, parameters, and outcome in audit trail. |

---

## 2. Shared vs SQLite-Specific Blast Radius

### SQLite-Specific (Safe to modify for SQLite only):
1. `src/unsql/engines/sqlite.py`: SQLite connection parameters, PRAGMAs, savepoint management, query execution.
2. `src/unsql/engines/introspection.py:introspect_sqlite`: SQLite schema and object metadata extraction.
3. `src/unsql/sql/functions_sqlite.toml`: SQLite function catalogs (scalar, aggregate, window).
4. `src/unsql/sql/outline_analyzer.py:_analyze_sqlite`: SQLite trigger and DDL outline parsing.
5. SQLite grounding block (`elif engine_name == "sqlite":`) in `src/unsql/runtime/planner.py`.

### Shared Modules (Requires running gate of all verified engines if touched):
1. `src/unsql/sql/parser.py` (Statement splitting & tokenization)
2. `src/unsql/sql/analyzer.py` (AST traversal & risk classification)
3. `src/unsql/sql/validator.py` (Schema target and column validation)
4. `src/unsql/runtime/planner.py` (Outside of engine-specific blocks)
5. `src/unsql/runtime/plan_validator.py` (Step sequence validation)
6. `src/unsql/runtime/router.py` (Route classification)
7. `src/unsql/runtime/gateway.py` (Policy enforcement & tickets)
8. `src/unsql/runtime/orchestrator.py` (Session loop & repair flow)
9. `src/unsql/runtime/verifier.py` (Postcondition verifier)
10. `src/unsql/providers/adapters.py` (Model adapter & transport)
11. `src/unsql/uiserver/server.py` (UI protocol & event bus)
