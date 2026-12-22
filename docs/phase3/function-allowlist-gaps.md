# Function Allow-list Gaps (D-79)

This log records every function denied during development and testing, tracking why it was evaluated and whether it should be promoted to the allow-list with explicit test coverage.

| Function | Dialect | Denial Context | Action / Decision |
|---|---|---|---|
| (initial baseline) | all | Baseline configuration per D-79 | Seeded allowed aggregates & scalar math/string/date functions |
| pg_notify | postgres | Channel notification escapes read-only transactions (D-120) | Denied in functions_postgres.toml |
| pg_sleep_for | postgres | Time delay / resource exhaustion | Denied in functions_postgres.toml |
| pg_sleep_until | postgres | Time delay / resource exhaustion | Denied in functions_postgres.toml |
| pg_ls_dir | postgres | Filesystem discovery / path traversal | Denied in functions_postgres.toml |
| pg_stat_file | postgres | Filesystem inspection / info disclosure | Denied in functions_postgres.toml |
| pg_advisory_* | postgres | Advisory locks run in read-only tx and lock foreign sessions (D-120) | Denied in functions_postgres.toml (10 functions) |
| JSON / Math built-ins | sqlite | D-126 Advanced SQL allow-list growth | Added json_*, math functions (ceil, floor, ln, log, sqrt, pow, trig) |
| JSONB / Regex / Array built-ins | postgres | D-126 Advanced SQL allow-list growth | Added json_*, jsonb_*, regexp_*, array_*, generate_series |
