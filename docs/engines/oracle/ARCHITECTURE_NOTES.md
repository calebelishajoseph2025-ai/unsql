# Oracle (PL/SQL) Architecture Notes & Pipeline Map

This document maps the end-to-end execution flow of UNSQL for Oracle (PL/SQL), identifying shared modules, Oracle-specific adapters, and blast radius boundaries.

---

## 1. Pipeline Map

```
User Input (REPL / CLI / TUI)
         │
         ▼
[Shared] RequestRouter (src/unsql/runtime/router.py)
         │ ── Detects slash commands (/exit, /help, /audit, /mode)
         │ ── Identifies direct SQL vs natural language
         │ ── Routes programmable patterns ("trigger", "package", "procedure", "function")
         ▼
[Shared] AppService / SessionOrchestrator (src/unsql/workflow/app_service.py)
         │
         ▼
[Shared] SingleStepPlanner (src/unsql/runtime/planner.py)
         │ ── Builds system & user prompts with dialect-specific instructions
         │ ── Injects schema context from IntrospectionSnapshot
         │ ── Injects Oracle PL/SQL rules (FETCH FIRST, no LIMIT, compound triggers, AUTHID)
         ▼
[Shared] Provider Adapter (src/unsql/providers/adapters.py)
         │ ── OpenAIChatAdapter invoking NVIDIA NIM API (concurrency=1, temp=0.0)
         │ ── Pinned model: nvidia/nemotron-3-ultra-550b-a55b
         ▼
[Shared/Dialect] SQL Parser & Splitter (src/unsql/sql/parser.py)
         │ ── Handles PL/SQL block parsing, trailing slash `/` stripping, Q-quote strings
         ▼
[Oracle-Specific] PL/SQL Lexer & Outline Analyzer (src/unsql/sql/lexers/plsql.py & outline_analyzer.py)
         │ ── Verbatim token inspection for PL/SQL packages, procedures, triggers, blocks
         │ ── Checks against functions_oracle.toml and denied_oracle.toml
         │ ── Extracts table dependencies, DML operations, and classifies risk
         ▼
[Shared] Policy & Approval Broker (src/unsql/policy/broker.py & managed.py)
         │ ── Computes approval tier (Tier 0: read, Tier 1: bounded write, Tier 2: DDL/broad, Tier 3: destructive)
         │ ── Checks target against allow-list (.env.test)
         │ ── In non-interactive test mode, InjectableApprovalBroker handles authorized prompts
         ▼
[Oracle-Specific] Execution Gateway & Adapter (src/unsql/engines/oracle.py)
         │ ── OracleEngineAdapter wrapping python-oracledb in thin mode
         │ ── Manages transaction boundaries, autocommit, bootstrap statements
         │ ── Translates ORA error codes to canonical ErrorCode
         │ ── ProgrammableDefinitionManager: compiles packages/triggers, verifies USER_OBJECTS.STATUS and USER_ERRORS
         │ ── ProgrammableExecutionManager: executes anonymous PL/SQL blocks and calls
         ▼
[Shared/Oracle] Postcondition Verifier (src/unsql/runtime/verifier.py)
         │ ── Evaluates postconditions against Oracle data dictionary (USER_TABLES, USER_OBJECTS)
         ▼
[Shared] Audit Log & Result Formatter (src/unsql/runtime/gateway.py & uiserver/server.py)
         │ ── Records intent and execution outcome
         │ ── Formats tabular result sets with column headers
```

---

## 2. Component Categorization

| Component | Files | Scope | Blast Radius |
|---|---|---|---|
| **REPL & Router** | `src/unsql/runtime/router.py` | Shared | All 10 engines |
| **Planner & Prompts** | `src/unsql/runtime/planner.py` | Shared / Prompt text | All 10 engines |
| **Provider Adapter** | `src/unsql/providers/adapters.py` | Shared | All 10 engines |
| **SQL Parser** | `src/unsql/sql/parser.py` | Shared | All 10 engines |
| **PL/SQL Lexer** | `src/unsql/sql/lexers/plsql.py` | Oracle-only | Oracle |
| **Outline Analyzer** | `src/unsql/sql/outline_analyzer.py` | Shared / Oracle branch | Oracle & Db2 |
| **Policy Broker** | `src/unsql/policy/broker.py` | Shared | All 10 engines |
| **Oracle Engine Adapter** | `src/unsql/engines/oracle.py` | Oracle-only | Oracle |
| **Programmable Def/Exec** | `src/unsql/runtime/programmable_*.py` | Shared / Oracle branch | Oracle & Postgres/Db2 |
| **Postcondition Verifier** | `src/unsql/runtime/verifier.py` | Shared / Oracle branch | Oracle & Db2 |
