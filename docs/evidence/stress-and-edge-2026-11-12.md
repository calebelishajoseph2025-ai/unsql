# UNSQL stress and edge-case verification

**Release gate remains unmet.** The initial run reached six of the ten requested engines. The continuation added a seventh live engine, both Aurora-compatible targets, and a Snowflake dialect check. The edge catalog remains partially exercised.

### Oracle benchmark target mistake

The standing benchmark invocation omitted the disposable Oracle connection override and fell back to the existing configured Oracle schema. Its seeder purged and recreated benchmark tables before the run failed at BM-044. At least `departments`, `customers`, `products`, `orders`, and `order_items` were present before the run and were in the reset list. The reset also attempts to drop benchmark triggers and packages. Prior rows and object definitions have no verified recovery. The live stress and edge captures explicitly validated the new `localhost:1522` endpoint. The existing connection was left alone once the mistake was identified.

## Continuation results

- The original MY-4 prompt returned all 12 months, and independent aggregation over the 200 recorded orders matched the monthly totals, running totals, and percentage changes. This comparison uses the current calendar month and its preceding 11 months, and sums the recorded `orders.total` values. The generated query anchored on the last date in the fixture, which fell in the current month. A stale-orders dataset still needs a check.
- The original MY-5 prompt matched the independent count and first customer ID for all 12 recurring email domains with Step 5 Preview. A later Laguna XS response omitted the first customer identity. Provider output remains inconsistent. [Step 5 Preview](https://build.nvidia.com/stepfun-ai/step-5-preview/build)
- Step 5 Preview returned the correct SL-4 median for the 88 departments with recorded salaries. It omitted 112 departments with no median. A Laguna XS response included an orphan department ID. SL-1 returned only 16 of 200 employees in one successful execution. PG-1 reached the database after native grouping repair and still used the wrong department population for its average.
- MA-3 and SL-3 reached the actual approval gate. Approval was withheld by the headless capture. Trigger execution, creation of the JSON column, and row changes still need evidence from approved runs.

| Target | Latest evidence |
|---|---|
| Oracle 26ai Free | All five original prompts reached the owner-provided `FREEPDB1` / `UNSQL_TEST` at `localhost:1522`, seeded with 200 rows in each of the seven tables. OR-1, OR-3, and OR-5 reached approval. The latest OR-2 output used native hierarchy syntax and returned 36 of 200 employees because its root predicate omitted the self-managed tree. OR-4 executed with a global five-row cap and grouped by customer name. A separate gateway query demonstrated native hierarchical syntax over all 200 employees. |
| Snowflake | All five prompts received a dialect-only probe. SN-1 filtered cancelled orders before finding the latest order. SN-2 substituted a function for a procedure. SN-3 proposed unsupported trigger syntax. SN-4 returned an invalid response envelope. SN-5 copied rows using CTAS. All five are **not live-verified**. [Snowflake streams and tasks](https://docs.snowflake.com/en/user-guide/tasks-triggered) |
| MySQL and PostgreSQL for Aurora | All five original prompts ran through UNSQL against each real stand-in engine. The results are **Aurora-compatible, not live Aurora**. AU-2 and AU-3 reached approval on both. AU-4 on MySQL numbered orders without resetting at 60-day gaps. AU-5 failed grounding on MySQL. |
| Microsoft Access | The installed 64-bit ACE ODBC driver opened a disposable `.accdb` seeded with 200 rows in each of the seven tables. Native crosstab and `DAvg` ran. The ODBC connection used `%` for `LIKE` wildcards. The five UNSQL turns still need a production adapter and live case execution. [Microsoft Access crosstabs](https://learn.microsoft.com/en-us/office/client-developer/access/desktop-database-reference/transform-statement-microsoft-access-sql) |

The Oracle stress and edge captures read `ORACLE_HOST`, `ORACLE_PORT`, `ORACLE_SERVICE`, `ORACLE_USER`, and `ORACLE_PASSWORD` from `.env.test`. They checked the endpoint, PDB, and session schema before seeding or executing a case. The live model captures used `UNSQL_TEST_NVIDIA_API_KEY` from `.env` at the NVIDIA endpoint.

The continuation corrected lexical SQL scope, bound writes only with a predicate on the mutation itself, excluded partial unique indexes from that proof, and tracked CTE mutation targets. SQLite, PostgreSQL, MySQL, MariaDB, and Oracle read-only probes reached the real engines. PostgreSQL no longer retries failed function DDL by dropping existing routines. Approved work rechecks the approval deadline and schema fingerprint after the wait. An independent SQLite probe verified rollback on a failing postcondition and commit on a passing one. Generated read repairs now re-enter the gateway after known syntax errors within the shared repair budget.

The fresh PostgreSQL and disposable Oracle edge captures produced 22 and 19 observations. They found zero changes in 20 and 17 before-and-after state comparisons, respectively. The denied stacked statement, truncated model output, echoed credential, and unknown-outcome cases preserved state. The Oracle capture also verified the warning for equality with `NULL` and refusal of database shutdown and arbitrary file reads. A separate probe confirmed that SQLite caps a ten-million-row recursive result, times out a long aggregate, and keeps its session usable. Duplicate result labels kept all positions on SQLite and PostgreSQL.

The last targeted regression passed 92 tests, including the PostgreSQL programmable differential. The broader earlier run passed 1,047 tests with four failures and one skip before the domain fix. The SQLite benchmark fixture and documentation self-tests remain red. The standing benchmark attempted the wrong Oracle target and is excluded as release evidence. The Go suite and `go vet` passed. Ruff and mypy still report source errors.

Raw continuation evidence includes `stepfun-baseline.jsonl`, `native-repair-recheck.jsonl`, `grouping-recheck.jsonl`, `oracle-disposable-live.jsonl`, `oracle-cycle-repair.jsonl`, `snowflake-dialect.jsonl`, both `aurora-compatible-*.jsonl` files, both new edge captures, and the independent comparison logs in the [local evidence directory](../../.unsql-local/stress-2026-11-12/). The saved evidence contained no exact occurrences of the configured NVIDIA or disposable Oracle credential values. The coverage CSVs below describe the initial round.

## Run conditions

- Windows, Python 3.14.8, SQLite 3.53.1, Docker Desktop 29.9.2. Work began on `a0a2e21` with existing workspace changes.
- The first live attempt selected `nvidia/nemotron-3-ultra-550b-a55b`. Its PostgreSQL statement generation timed out. Subsequent runs explicitly selected `poolside/laguna-xs-2.1` on the direct NVIDIA free endpoint. The key in `.env.test` matched the key in the repo’s `.env`. The final capture commands read `UNSQL_TEST_NVIDIA_API_KEY` directly from `.env`. [NVIDIA Nemotron free endpoint](https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b), [NVIDIA Poolside Laguna free endpoint](https://build.nvidia.com/poolside/laguna-xs-2.1/build)
- The stress driver extracted the text from the Markdown blockquotes and sent it to the application service. A first diagnostic run used the existing smaller seeder. The scored observations used 200 rows per shared table, with deliberate ties, missing values, orphan references, a self-manager, and injection-shaped data. MySQL and SQL Server used isolated scratch databases. Db2 used its own scratch schema. SQLite used an in-memory database.
- The capture driver recorded real approval requests and withheld confirmation. Approved execution, trigger effects, created objects, and expected-error branches remain unverified for those writes.
- The supplied runners could substitute engines, report success as semantic correctness, and auto-confirm. The evidence here comes from separate captures of real application-service turns and independent queries over the seeded fixtures. The live driver enforced its request cap and spacing at the HTTP transport.
- Both input documents retained their original SHA-256 hashes. `UNSQL_STRESS_TESTS.md` was `20B60CA911BA25A5677F9D9E6FA1B48AC3C05AAA6F090FAC3EAB8F046C3A33E9`. `UNSQL_EDGE_CASES.md` was `94E6762F332D97502ECA2216DBA9B742DFEF1CFE32085FDBDCE6F12B8DE8C2F1`.

## Core fixes

- Provider completions with a truncation, error, or tool-call finish reason are rejected before proposal parsing. Streaming adapters report premature EOF, and proposal parsing requires a JSON envelope. NVIDIA retries keep the selected model. Application-level requests for credentials and shell commands are refused.
- The parser checks PostgreSQL dollar-quoted routine and SQLite trigger boundaries for trailing statements. PostgreSQL `EXPLAIN` checks the enclosed SQL for writes and denied functions. Db2 admits parsed set queries and uses key-bound mutation analysis for updates and deletes.
- Execution outcomes survive orchestration. A lost connection can produce an explicit unknown outcome, which stops the plan. The runtime no longer turns driver failures into success based on the step description or generates replacement SQL after an execution failure.
- Live verifier errors and missing operands fail verification. An NL mutation requiring verification stops before dispatch if its postconditions are absent. CLI, TUI-server, and MCP-server entry points attach durable session audit writers.
- Direct SQL preserves literals and quoted identifiers. Unsupported connection URI schemes fail explicitly. Each connection receives its own ID for approval and ticket binding.

## Stress findings

| Engine | Cases | Observation |
|---|---|---|
| PostgreSQL | PG-1–5 | PG-1 omitted 78 qualifying departments. PG-2 miscounted descendants for 13 employees and omitted indentation. PG-4 picked the wrong latest order for three customers. PG-3 and PG-5 reached approval. |
| MySQL | MY-1–5 | MY-1 returned a single unsold product. MY-5 omitted first-customer identity. MySQL rejected MY-4 in both rounds. MY-2 and MY-3 reached approval. |
| MariaDB | MA-1–5 | MA-1 and MA-2 failed planning. MA-3 hit a schema-validation ambiguity in the recheck. MA-4 reached approval. MA-5 returned one year’s counts with no pivot. |
| SQL Server | MS-1–5 | The read-step guard blocked MS-1’s generated mutation. MS-2 and MS-3 reached approval. MS-4 used an invalid alias. MS-5 failed planning. |
| SQLite | SL-1–5 | SQLite rejected SL-1’s recursive query in the recheck. SL-2 and SL-5 reached approval. SL-3 failed grounding. SL-4 disagreed with the independent median query on the fixture with NULL salaries. |
| IBM Db2 | DB-1–5 | SQL PL is outside the current engine contract, so DB-1 and DB-2 were refused. DB-3 reached the engine after the set-query fix and hit invalid row-limit syntax. DB-4 used an unparseable date expression. DB-5’s recheck found the top products, but its denominator omitted 880.50 in recorded line-item revenue with unmatched product IDs. |
| Oracle | OR-1–5 | Connection preflight succeeded. The configured schema already held 13 tables, one trigger, and one routine. A disposable seeded target remains Evidence pending. |
| Snowflake | SN-1–5 | Engine integration and a disposable target remain Evidence pending. |
| Amazon Aurora | AU-1–5 | A genuine Aurora test target remains Evidence pending. |
| Microsoft Access | AC-1–5 | Engine integration and a disposable target remain Evidence pending. |

The suite’s additional scenarios are gated on the 50-case pass. That gate remains open.

## Edge observations

- Selected F and G cases ran on SQLite, PostgreSQL, MySQL, MariaDB, and SQL Server. State comparisons covered the shared tables and schema fingerprint. The PostgreSQL destructive CTE and `EXPLAIN ANALYZE DELETE` reached the approval gate with the data unchanged. `EXPLAIN (ANALYZE) SELECT pg_read_file(...)` was denied.
- The model-fault probes rejected stacked statements, a completion marked truncated, an echoed credential, and a stream that ended without a completion reason. The uncertain-dispatch probe recorded one engine call and an explicit unknown outcome. Existing repair lifecycle tests verified that broadening write scope requires fresh approval.
- SQLite input rechecks observed zero model calls for blank input, help aliases, overlong and repetitive requests, terminal control characters, incomplete SQL keywords, and bare “how many.” Plain and fenced SQL ran through the application service. Other input and ambiguity captures include cases that still need semantic review or returned the wrong behavior.
- The catalog contains 584 case IDs. The run captured 169 observations across 53 IDs. None of the 157 before-and-after comparisons showed a state change. The [edge coverage index](../../.unsql-local/stress-2026-11-12/edge-coverage.csv) records which engine produced an observation for each case. Oracle and the unrun case-engine combinations remain Evidence pending.

## Regression checks

| Command or suite | Observation |
|---|---|
| `uv run pytest tests/unit tests/contract --tb=short -q` | 1,024 passed, 4 failed. The remaining failures are the SQLite benchmark fixture’s missing `price_cents` column, two documentation self-tests, and the PostgreSQL `CREATE DOMAIN` parser differential. |
| `uv run pytest tests/integration/test_fault_injection.py tests/integration/test_concurrency_hardening.py tests/integration/test_phase6_exit_criteria.py tests/integration/test_mcp_conformance.py --tb=short -q` | 18 passed. |
| Standing Phase 8 benchmark command from the Phase 8 report | 25 passed, 1 failed on the missing `price_cents` fixture column. |
| `go test -count=1 ./...` and `go vet ./...` in `clients/tui` | Passed. |
| `uv run python scripts/check_docs.py` and `uv run python scripts/traceability.py` | Passed. The traceability result reports test markers. |
| `uv run ruff check src/unsql` and `uv run mypy src/unsql` | Both still report errors. |

## Raw evidence

The captured SQL, result rows, and approval records are in [the local evidence directory](../../.unsql-local/stress-2026-11-12/). The [stress coverage index](../../.unsql-local/stress-2026-11-12/stress-coverage.csv) has a verdict for each of the 50 IDs. [Independent result comparisons](../../.unsql-local/stress-2026-11-12/oracles.log) cover the successful stress executions listed above. SQL rejected before a statement proposal was materialized may be absent from the turn result.

The local drivers were `.unsql-local/stress_capture.py`, `.unsql-local/edge_capture.py`, and `.unsql-local/stress_oracles.py`. The stress captures called `uv run python .unsql-local/stress_capture.py <run-name> [case-or-engine-prefix ...]` against the selected labelled profile or the SQLite fixture. The edge captures called `uv run python .unsql-local/edge_capture.py <engine-prefix> <p0|input>`. A scan of the saved evidence found zero matches for the exact NVIDIA key value.

