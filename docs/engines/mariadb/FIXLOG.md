# MariaDB Fix Log

## Index of Fixes
- [FIX-001: Support ANSI NEXT VALUE FOR in MySQL parser](#fix-001-support-ansi-next-value-for-in-mysql-parser-shared)
- [FIX-002: Exclude NextValueFor sequence name from table column validation](#fix-002-exclude-nextvaluefor-sequence-name-from-table-column-validation-shared)
- [FIX-003: Sequence routing and NextValueFor analyzer skip](#fix-003-sequence-routing-and-nextvaluefor-analyzer-skip-shared)
- [FIX-004: MariaDB native commands in parser and ALTER TABLE resource extraction](#fix-004-mariadb-native-commands-in-parser-and-alter-table-resource-extraction-shared)
- [FIX-005: MariaDB planner guidance for sequences, triggers, and pivot aggregation](#fix-005-mariadb-planner-guidance-for-sequences-triggers-and-pivot-aggregation-mariadb-only)

---

### FIX-001: Support ANSI NEXT VALUE FOR in MySQL parser  [SHARED]
- Triggered by: MA-1
- Symptom: `SQL parse error: Expecting ). Line 1, Col: 88. ... (NEXT VALUE FOR invoice_seq ...)`
- Root cause: `sqlglot` maps `mariadb` to `mysql` dialect, where `NEXT VALUE FOR` wasn't enabled in `NO_PAREN_FUNCTION_PARSERS['NEXT']`.
- Change: `src/unsql/sql/parser.py` (registers `NEXT` lambda to `_parse_next_value_for`).
- Scope: SHARED (sqlglot dialect enhancement for ANSI sequence syntax).
- Regression test: `tests/unit/test_sql_parser.py::test_parse_mariadb_next_value_for`, fails before / passes after (confirmed).
- Could affect: MySQL / MariaDB statement parsing with sequence expressions.
- Gate rerun after fix: `pytest tests/unit/test_sql_parser.py` passed 11/11.

### FIX-002: Exclude NextValueFor sequence name from table column validation  [SHARED]
- Triggered by: MA-1
- Symptom: `Schema validation failed: Column 'invoice_seq' not found in any referenced table`.
- Root cause: Column validators (`_simple_column_checks` and `_scoped_column_checks`) walked all `exp.Column` nodes and checked table presence; in `NEXT VALUE FOR seq`, `seq` is an AST column representing sequence name rather than a column.
- Change: `src/unsql/sql/validator.py` (skip if `column.find_ancestor(exp.NextValueFor) is not None`).
- Scope: SHARED (general validator improvement for sequence expressions).
- Regression test: `pytest tests/unit/test_sql_validator.py` passed 12/12.
- Could affect: Any dialect using `NEXT VALUE FOR`.

### FIX-003: Sequence routing and NextValueFor analyzer skip  [SHARED]
- Triggered by: MA-1
- Symptom: `Programmable category 'programmable_definition' ... only permitted on 'programmable' route` and `Function not in allow-list: next_value_for`.
- Root cause: Router didn't include `sequences?` in `_PROGRAMMABLE_PATTERNS`, defaulting natural-language requests like "give me a sequence..." to read; analyzer walked `exp.Func` and flagged `NextValueFor` as unknown UDF.
- Change: `src/unsql/runtime/router.py`, `src/unsql/runtime/planner.py`, `src/unsql/sql/analyzer.py`.
- Scope: SHARED (router and analyzer recognition of sequence objects).
- Regression test: `tests/unit/test_router.py` (14/14 passed), `tests/unit/test_sql_analyzer.py` (19/19 passed).
- Could affect: Routing and risk classification of sequence statements.

### FIX-004: MariaDB native commands in parser and ALTER TABLE resource extraction  [SHARED]
- Triggered by: MA-2
- Symptom: `SQL parse error: unsupported or invalid syntax near 'ALTER TABLE employees ADD SYSTEM VERSIONING;'`.
- Root cause: `_NATIVE_COMMANDS` lacked an entry for MySQL/MariaDB native DDL like `SYSTEM VERSIONING`, causing command fallback to be rejected. Analyzer also lacked resource extraction for `exp.Command` `ALTER TABLE`.
- Change: `src/unsql/sql/parser.py`, `src/unsql/sql/analyzer.py`.
- Scope: SHARED (command parsing and analyzer table target extraction).
- Regression test: `tests/unit/test_sql_parser.py::test_parse_mariadb_system_versioning`, fails before / passes after (confirmed).
- Could affect: MySQL / MariaDB commands.

### FIX-005: MariaDB planner guidance for sequences, triggers, and pivot aggregation  [mariadb-only]
- Triggered by: MA-1, MA-4, MA-5
- Symptom: Model attempted `AUTO_INCREMENT` or combined comma triggers `AFTER INSERT, UPDATE, DELETE` (1064 syntax error).
- Root cause: MariaDB trigger syntax requires one event per trigger; sequences need explicit guidance not to fall back to auto-increment; cumulative pivot needs conditional SUM CASE.
- Change: `src/unsql/runtime/planner.py` (MariaDB specific block in `propose_plan` and `STATEMENT_PROPOSAL_SYSTEM_PROMPT`).
- Scope: mariadb-only (`engine_name == "mariadb"`).
- Regression test: Verified by MA-1, MA-4, MA-5 3/3 stable passes.
