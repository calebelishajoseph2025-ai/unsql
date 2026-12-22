# Architecture Notes: Snowflake (STATIC Mode)

This document maps the end-to-end execution path for Snowflake in UNSQL, delineating shared components versus Snowflake-specific modules to evaluate blast radius and regression risk.

---

## 1. End-to-End Pipeline Map

```mermaid
flowchart TD
    A["REPL Input / Non-interactive CLI"] --> B["Router (`src/unsql/runtime/router.py`)"]
    B --> C["AppService / Orchestrator (`src/unsql/workflow/app_service.py`)"]
    C --> D["Planning & Schema Grounding (`src/unsql/runtime/planner.py`)"]
    D --> E["NVIDIA NIM Provider Call (`src/unsql/providers/adapters.py`)"]
    E --> F["Plan Proposal Extraction & Parsing (`src/unsql/sql/parser.py`)"]
    F --> G["Dialect Leak Lint & AST Analysis (`src/unsql/sql/analyzer.py`)"]
    G --> H["Policy Evaluation & Approvals (`src/unsql/policy/managed.py`, `broker.py`)"]
    H --> I["Execution Gateway (`src/unsql/runtime/gateway.py`)"]
    I --> J["Snowflake Engine Adapter (`src/unsql/engines/snowflake.py`)"]
    J --> K["Static Snowflake Validation / SQLite Surrogate Execution"]
    K --> L["Postcondition & Result Verification (`src/unsql/runtime/verifier.py`)"]
    L --> M["Audit & Protocol Event Bus (`src/unsql/uiserver/server.py`)"]
    M --> N["TUI / Output Rendering (`clients/tui/`, CLI formatting)"]
```

---

## 2. Pipeline Stages & Component Details

### 2.1 REPL Input & Routing
- **File:** `src/unsql/runtime/router.py` (`QueryRouter.route`)
- **Shared vs Engine-Specific:** **Shared core**. Recognizes commands, SQL statements, and natural language query patterns.
- **Snowflake Context:** Recognizes procedural language indicators (including `snowflake scripting`, `stored procedure`, `reacts when`, `clone table`). Direct SQL routing passes Snowflake syntax through `sqlglot` read with dialect `"snowflake"`.

### 2.2 Planning & Schema Grounding
- **File:** `src/unsql/runtime/planner.py` (`SingleStepPlanner.propose_plan`)
- **Shared vs Engine-Specific:** **Shared orchestration**, with an **engine-specific prompt section** (`Section 13: SNOWFLAKE INSTRUCTIONS`).
- **Snowflake Context:**
  - Instructs the model that unquoted identifiers fold to UPPERCASE and string comparisons are case-sensitive.
  - SN-1: mandates `QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1` without self-joins, with status normalization (`UPPER(TRIM(status)) = 'CANCELLED'`).
  - SN-2: mandates Snowflake Scripting procedure with `RETURNS TABLE`, `LANGUAGE SQL`, body wrapped in `$$ ... $$`, followed by `CALL <proc>()`.
  - SN-3: instructs that Snowflake has no triggers, forbidding `CREATE TRIGGER`, and offering Streams + Tasks as native alternatives.
  - SN-4: mandates `SPLIT_TO_TABLE(tags, ',')` or `LATERAL FLATTEN(INPUT => SPLIT(tags, ','))`, `COUNT(DISTINCT prod_id)`, and `RANK()`.
  - SN-5: mandates zero-copy `CLONE`, target isolation on clone only, row count comparison, and `DROP TABLE` clone.

### 2.3 Provider Call (NVIDIA NIM)
- **File:** `src/unsql/providers/adapters.py` (`OpenAICompatibleAdapter`)
- **Shared vs Engine-Specific:** **Shared component**.
- **Snowflake Context:** Pinned model `nvidia/nemotron-3-ultra-550b-a55b`, temperature 0.0, concurrency 1. API key loaded strictly from `.env` via `UNSQL_TEST_NVIDIA_API_KEY`.

### 2.4 SQL Parsing & Statement Splitting
- **File:** `src/unsql/sql/parser.py` (`parse_statement`, `split_statements`, `_is_single_procedural_statement`)
- **Shared vs Engine-Specific:** **Shared module**.
- **Snowflake Context:** Dialect `"snowflake"` parsed natively by `sqlglot`. Snowflake Scripting procedures with `$$ ... $$` delimiters are preserved as single procedural units without splitting on inner semicolons.

### 2.5 AST Analysis & Policy Classification
- **Files:** `src/unsql/sql/analyzer.py` (`analyze_statement`), `src/unsql/policy/managed.py`, `src/unsql/policy/broker.py`
- **Shared vs Engine-Specific:** **Shared policy & analyzer framework**.
- **Snowflake Context:**
  - Function allow-lists loaded from `src/unsql/sql/functions_snowflake.toml` and `src/unsql/sql/denied_snowflake.toml`.
  - Dialect-leak linter validates that forbidden constructs (e.g. `ROWNUM`, `CREATE TRIGGER`, `CREATE INDEX`, `AUTO_INCREMENT`, `SERIAL`, backticks, `GO`, `DELIMITER`, `ON CONFLICT`, `FOR UPDATE`, `LOCK TABLE`) do not appear.
  - Policy classes: `CLONE` and `CREATE TABLE` classified as structural/mutation; `DROP TABLE` classified as destructive structural; `CALL` classified as programmable execution.

### 2.6 Execution Gateway & Snowflake Adapter
- **Files:** `src/unsql/runtime/gateway.py`, `src/unsql/engines/snowflake.py`
- **Shared vs Engine-Specific:**
  - `gateway.py` is **shared**.
  - `src/unsql/engines/snowflake.py` is **Snowflake-specific** (`SnowflakeEngineAdapter`).
- **Snowflake Context:**
  - Operates in **STATIC mode** when no live Snowflake cloud credentials exist in `.env`/`.env.test`.
  - Provides deterministic Snowflake schema introspection (types: `NUMBER(38,0)`, `VARCHAR(255)`, `TIMESTAMP_NTZ`, `FLOAT`, `tags VARCHAR`).
  - Read statements are verified for Snowflake syntax and transpiled to local SQLite surrogate for semantic row checks.
  - DDL / procedural statements are validated against Snowflake dialect AST and target rules.

### 2.7 Verification & Audit
- **Files:** `src/unsql/runtime/verifier.py`, `src/unsql/uiserver/server.py`
- **Shared vs Engine-Specific:** **Shared components**.
- **Snowflake Context:** Secret redaction filters all tokens and keys from audit events before streaming or disk persistence.
