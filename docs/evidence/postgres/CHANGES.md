# PostgreSQL changes from the readiness run

This record covers changes made during the 2026-11-13 to 2026-11-15 PostgreSQL
readiness run. The working tree already contained PostgreSQL and shared-runtime
changes at the start. The [previous verification report](../stress-and-edge-2026-11-12.md)
records that work.

| Area | Change | Reason and verification |
|---|---|---|
| PostgreSQL adapter | Classify SQLSTATE connection errors and shutdown states as disconnects. Treat an operational error without SQLSTATE conservatively. Preserve other server SQLSTATEs. | Psycopg reports lock contention as an operational error with SQLSTATE `55P03`. A live test previously reported it as a dropped connection. The lock, termination, and unknown-outcome checks passed after the fix. |
| PostgreSQL SQL analysis | Recognize unquoted array comparison quantifiers in the comparison AST. Quoted routines still go through function checks. | A generated hierarchy could use `x <> ALL(array)` to reject cycles. A regression tests that form and a similarly named quoted routine. [PostgreSQL array comparison syntax](https://www.postgresql.org/docs/16/functions-comparisons.html) |
| PostgreSQL parser | Reject `QUALIFY` AST nodes, including inside a write's CTE, before requesting approval. | The parser accepted a cross-dialect construct that PostgreSQL 16 rejects. The regression reproduces the generated write shape, and the standard proposal repair path can correct the syntax before approval. |
| PostgreSQL generated DML | Compare planned scope tables with deterministically extracted read and write resources. Send an omitted table to bounded proposal repair before approval. | Generated salary updates repeatedly omitted the department table while grouping by employee department ID. A regression verifies that an omitted scope table triggers repair. The approval and independent database check still evaluate the actual target row set. |
| PostgreSQL plan classification | Mark a nominal read with a routine target as programmable execution during plan construction. | PG-5 could define the function, but its planned call was rejected as a read. The classified call reaches the ordinary approval gate and, with an empty declared write set, executes within PostgreSQL's read-only transaction. |
| Planning and statement generation | Keep the original request and declared postconditions in the SQL-generation context. Give the model explicit guidance about distinct result sets, parent populations, nullable ranks and categories, relative dates, invoker rights, procedural return types, and audit identities. | The previous context let details disappear between planning and SQL generation. Model-generated SQL still varies across runs and is independently compared to the fixture. [PostgreSQL sort order](https://www.postgresql.org/docs/16/queries-order.html) |
| REPL and gateway | Wire the event bus, send bounded redacted row sets in the result frames the terminal client already understands, and correlate the turn and analyzed step IDs with requests and approvals. Scrub frame values before writing to stdout. | A PostgreSQL turn could report success while sending no rows to the terminal. A separate regression reproduced a registered secret echoed in a status frame and now verifies redaction. The CLI regression also checks that attempts to enable automatic approval are rejected before contacting a non-fixture connection. |
| Test setup | Use per-case non-superuser roles, fresh seeded databases, and an allow-list binding the labelled disposable container, loopback endpoint, database, and role. | The approval harness looks up the exact connection identity before answering a challenge. The container has two CPUs, 1.5 GiB of memory, and no host bind mounts. These controls apply to the readiness harness and require no new product flag. |

The [query review log](GENERATED_QUERIES.md) contains the SQL, approval records,
outcomes, and independent checks. The [edge-case ledger](../phase-07/postgres-edge-ledger-2026-11-13.csv)
tracks which catalog scenarios have evidence.
