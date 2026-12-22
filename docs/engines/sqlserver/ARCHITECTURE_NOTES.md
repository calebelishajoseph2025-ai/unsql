# SQL Server (T-SQL) Architecture Notes & Pipeline Mapping

## 1. End-to-End Pipeline Mapping

```
Natural Language Input (User Prompt)
           │
           ▼
[1] Router & Normalization (`src/unsql/runtime/router.py`)
           │
           ▼
[2] Grounding & Schema Snapshot (`src/unsql/runtime/grounding.py` + `src/unsql/engines/mssql.py`)
           │
           ▼
[3] Plan & Step Proposal (`src/unsql/runtime/planner.py`: `SingleStepPlanner.propose_plan`)
           │
           ▼
[4] NVIDIA NIM Call (via `src/unsql/providers/adapters.py` + `StructuredOutputValidator`)
           │
           ▼
[5] Step Proposal (`SingleStepPlanner.propose_statement`) -> SQL Generation
           │
           ▼
[6] T-SQL Parsing & Batch Splitting (`src/unsql/sql/parser.py`: `parse_statement`, dialect `"tsql"`)
           │
           ▼
[7] T-SQL Static Analysis & Risk Classification (`src/unsql/sql/analyzer.py`: `analyze_statement`, dialect `"tsql"`)
           │
           ▼
[8] Policy & Ticket Issuance (`src/unsql/runtime/policy.py` + `src/unsql/runtime/tickets.py`)
           │
           ▼
[9] Approval Broker (`src/unsql/runtime/approval.py`: Interactive TUI / Non-Interactive confirmation)
           │
           ▼
[10] Execution Gateway (`src/unsql/runtime/gateway.py`)
           │
           ▼
[11] Engine Adapter Execution (`src/unsql/engines/mssql.py`: `MSSQLEngineAdapter.execute_unit`)
           │
           ▼
[12] Result Verification & Postconditions (`src/unsql/runtime/verifier.py`)
           │
           ▼
[13] Audit Logging (`src/unsql/audit/` + hash chain logging)
           │
           ▼
[14] Rendering / UI Server (`src/unsql/uiserver/` / Go terminal client)
```

---

## 2. Shared vs SQL Server (T-SQL)-Specific Component Breakdown

| Pipeline Stage | Module / Component | Shared vs Engine-Specific | Blast Radius / Notes |
|---|---|---|---|
| **Input Routing** | `src/unsql/runtime/router.py` | **SHARED** | Normalizes input, strips whitespace, detects slash commands and whole-database resets across all 10 engines. |
| **Schema Grounding** | `src/unsql/runtime/grounding.py` | **SHARED** | Wraps database schema and capabilities with cryptographic prompt delimiters (`D-87`). |
| **Catalog Introspection** | `src/unsql/engines/mssql.py` (`introspect_schema`) | **mssql-specific** | Queries SQL Server system views: `sys.tables`, `sys.columns`, `sys.indexes`, `sys.foreign_keys`, `sys.views` to compute SHA-256 fingerprint. |
| **Planning & Prompts** | `src/unsql/runtime/planner.py` | **SHARED** (with `mssql` prompt branch) | Structured plan proposal. Contains dialect prompt branches (`if dialect == "tsql"` or `engine_name == "mssql"`). |
| **Provider Adapter** | `src/unsql/providers/adapters.py` | **SHARED** | HTTP transport to NVIDIA NIM API with exponential backoff and structured output repair loops. |
| **T-SQL Parser** | `src/unsql/sql/parser.py` | **SHARED** (with `tsql` rules) | Strips markdown code fences, handles comments (`--`, `/* */`), splits statements/batches (`GO` directives stripped as client separators). |
| **T-SQL Static Analyzer** | `src/unsql/sql/analyzer.py` | **SHARED** (with `tsql` dialect) | Extracts read/write resources, unwinds CTEs, classifies risk tiers (read, bounded_write, broad_write, structural, destructive). |
| **Function Allow-List** | `src/unsql/sql/functions_tsql.toml` | **mssql-specific** | Permitted T-SQL built-in scalar, string, math, and window functions. |
| **Denied AST List** | `src/unsql/sql/denied_tsql.toml` | **mssql-specific** | Explicitly forbidden dangerous administrative commands: `xp_cmdshell`, `sp_configure`, `OPENROWSET`, `OPENDATASOURCE`, `BULK INSERT`, `SHUTDOWN`, `KILL`, `ALTER SERVER ROLE`. |
| **Gateway & Safety** | `src/unsql/runtime/gateway.py` | **SHARED** | Validates single-use execution tickets, checks read-only enforcement, logs execution intent. |
| **Engine Adapter** | `src/unsql/engines/mssql.py` | **mssql-specific** | Manages ODBC Driver 18 connection via `pyodbc`, transaction boundaries, query timeouts, cursor cancellation, and error normalization. |
| **Postcondition Verifier** | `src/unsql/runtime/verifier.py` | **SHARED** | Evaluates postconditions (`table_exists`, `row_exists`, `result_shape`). |
| **Audit Log** | `src/unsql/audit/` | **SHARED** | Records immutable append-only JSONL audit events with cryptographic hash chaining. |

---

## 3. SQL Server (T-SQL) Specific Blast Radius & Traps

1. **Client Batch Separators (`GO`):**
   - `GO` is an SSMS/sqlcmd client directive and not valid T-SQL. It must be stripped before sending statements to `pyodbc`.
   - `CREATE PROCEDURE`, `CREATE TRIGGER`, `CREATE VIEW`, `CREATE FUNCTION` must each be the first statement in a batch.
2. **Statement Termination Semicolon on `MERGE` and `WITH` (CTE):**
   - T-SQL strictly requires `MERGE` statements to end with a semicolon `;` (error 10713).
   - Any statement immediately preceding a `WITH` CTE must be terminated with a semicolon `;`.
3. **Trigger Execution Model (Statement-Level):**
   - T-SQL triggers are statement-level, not row-level (`FOR EACH ROW` is invalid syntax).
   - Pseudo-tables `inserted` and `deleted` contain all rows affected by the statement. Logic must be set-based.
4. **Temporary Tables (`#temp`):**
   - Local temporary tables (`#table`) are session-scoped and dropped when the connection closes.
   - All multi-step statements within a plan must share the active connection context to access `#temp` tables.
5. **No Native `LIMIT`:**
   - T-SQL uses `TOP (n)` or `OFFSET ... FETCH NEXT ... ROWS ONLY` (which strictly requires `ORDER BY`).
6. **String Concatenation & Integer Division:**
   - `+` operator with integers causes conversion errors; `CONCAT()` is preferred.
   - `INT / INT` performs integer truncation; casting to `DECIMAL(14,2)` or `FLOAT` is required for fractional calculations.
