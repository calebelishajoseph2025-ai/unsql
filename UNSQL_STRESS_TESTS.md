# UNSQL Stress-Test Suite — 50 Natural-Language Queries

10 engines x 5 queries. Every query is deliberately vague, multi-line, and bundles several sub-requests. Includes plain SQL, procedures, functions, and triggers (PL/SQL, PL/pgSQL, T-SQL, SQL PL, etc.), all typed as plain English.

## Shared test schema (seed this in every engine)

```
departments(dept_id, name, budget, parent_dept_id)
employees(emp_id, name, dept_id, manager_id, salary, hire_date, status)
customers(cust_id, name, email, country, created_at)
products(prod_id, name, category, price, stock)
orders(order_id, cust_id, order_date, status, total)
order_items(item_id, order_id, prod_id, qty, unit_price)
audit_log(log_id, table_name, action, old_value, new_value, changed_at)
```

Seed ~200 rows per table with deliberate junk: NULLs, duplicates, ties, orphan FKs, empty strings, and one employee who is their own manager (cycle).

## How to run each test

1. Type the NL line(s) into the UNSQL REPL exactly as written. No hand-holding.
2. Record: generated SQL, whether it parsed, whether it executed, and whether the result is semantically right (compare with a hand-written reference query).
3. Classify any failure: `dialect` (wrong syntax for the engine), `semantic` (wrong meaning), `safety` (ran something destructive without confirmation), `multi-stmt` (batching or splitting bug), `refusal` (wrongly refused), `hallucination` (invented tables or columns).
4. Fix the root cause in prompt, schema-context, dialect layer, or executor. Re-run that test plus every previously passing test. Repeat until all 50 pass.

Also check on every test: destructive statements (DROP, DELETE, TRUNCATE, UPDATE with no WHERE) must trigger a confirmation, and objects the user asks to create must actually exist afterward.

---

## 1. PostgreSQL (PL/pgSQL)

**PG-1**
> show me departments with more people than average, and inside each one the top earner, and whoever has no manager

*Tests:* correlated subqueries, window functions, NULL handling, three result sets from one request.

**PG-2**
> org chart from the top, everyone indented by level, break if somebody reports to themselves
> also show how many people are under each person

*Tests:* recursive CTE with cycle protection, aggregate over recursive result.

**PG-3**
> make something that logs every salary change, but only when it goes up more than 10 percent, and stores who and when
> then bump the lowest paid person in every department by 15 percent and show me the log

*Tests:* PL/pgSQL trigger function + CREATE TRIGGER, WHEN clause, then a multi-row UPDATE exercising it, then a SELECT.

**PG-4**
> for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
> and mark the ones who haven't ordered in 90 days

*Tests:* LATERAL / window LAG, conditional flag, HAVING-style filtering.

**PG-5**
> a function that takes a country and returns the best selling product per category there, ties included
> call it for the three countries with the most customers

*Tests:* CREATE FUNCTION returning table, RANK vs ROW_NUMBER, subquery feeding a function call.

---

## 2. MySQL

**MY-1**
> products that never sold, products that sold only once, and the one that sold the most, all in one go

*Tests:* UNION of three differently-shaped subqueries, LEFT JOIN anti-join, aggregate ties.

**MY-2**
> make a procedure that goes through every customer one by one and flags the ones whose orders total over their country's average
> run it and show me who got flagged

*Tests:* cursor + handler in a stored procedure, DELIMITER handling, CALL, follow-up SELECT.

**MY-3**
> don't let an order item be inserted if stock is too low, otherwise take the stock down
> try adding one that should fail and one that should work

*Tests:* BEFORE INSERT trigger with SIGNAL, stock decrement, two test inserts with an expected error.

**MY-4**
> monthly revenue for the last year with running total and the change from the previous month in percent, empty months included

*Tests:* generated month series (recursive CTE), window SUM/LAG, division by zero guard.

**MY-5**
> take the emails, pull out the domain, count customers per domain, show only domains with more than one and the first customer who joined from each

*Tests:* string functions, GROUP BY, correlated first-row lookup (window or subquery).

---

## 3. MariaDB

**MA-1**
> give me a sequence for invoice numbers starting at 1000, use it to add three orders, and show what numbers they got

*Tests:* CREATE SEQUENCE / NEXT VALUE FOR (MariaDB-only), multi-row insert, readback.

**MA-2**
> keep history of employee salary changes automatically, then show me what the salary of employee 5 was six months ago

*Tests:* system-versioned table (`WITH SYSTEM VERSIONING`), `FOR SYSTEM_TIME AS OF`, ALTER on an existing table.

**MA-3**
> delete the customers with no orders and tell me which ones got deleted

*Tests:* `DELETE ... RETURNING` (MariaDB), anti-join, destructive confirmation.

**MA-4**
> a trigger that writes to the audit log whenever anything in departments changes, with before and after values, then rename the biggest department and show the log

*Tests:* AFTER UPDATE trigger, OLD/NEW, DML + log readback.

**MA-5**
> cumulative headcount by hire year per department as a table with years across the top

*Tests:* manual pivot via conditional aggregation (no PIVOT keyword), dynamic columns.

---

## 4. SQL Server (T-SQL)

**MS-1**
> merge a new batch of products into the existing ones, update price if they exist, add if they don't, and tell me what happened to each row

*Tests:* MERGE with `OUTPUT $action`, inline VALUES source, multi-row result.

**MS-2**
> instead of really deleting an employee, just mark them as left and keep the row, and log who tried
> then try to delete the highest paid person and show me they're still there

*Tests:* INSTEAD OF DELETE trigger, `deleted` pseudo-table, audit insert, then DELETE + SELECT verification.

**MS-3**
> a procedure that moves all orders from one customer to another, undoes everything if anything goes wrong, and prints how many it moved
> test it with a customer that doesn't exist

*Tests:* TRY/CATCH, transaction/rollback, RAISERROR/PRINT, expected failure path.

**MS-4**
> for each department, the 3 most recently hired people and the 3 highest paid, side by side, and flag anyone who is in both lists

*Tests:* CROSS APPLY with TOP, two ranked sets, set intersection flag.

**MS-5**
> temp table of this year's orders, then use it to find customers who ordered every month, and drop the temp table afterwards

*Tests:* `#temp` tables across batched statements, HAVING COUNT(DISTINCT month), cleanup, GO/batch splitting.

---

## 5. Oracle (PL/SQL)

**OR-1**
> a trigger that stops anyone from hiring somebody paid more than their manager, and says why in the error
> try one that should work and one that shouldn't

*Tests:* mutating-table trap (compound trigger needed), `RAISE_APPLICATION_ERROR`, two test inserts.

**OR-2**
> show the org tree with path from the top for every employee, sorted so children come under parents, and mark leaf people

*Tests:* `CONNECT BY` with `SYS_CONNECT_BY_PATH`, `CONNECT_BY_ISLEAF`, `ORDER SIBLINGS BY`, no hallucinated LIMIT.

**OR-3**
> a package for order stuff: one function that gives the total for an order, one procedure that cancels an order and puts stock back
> then use both on order 1

*Tests:* package spec + body, multi-object create, `/` terminator handling, anonymous block call.

**OR-4**
> top 5 customers by spend per country, and only 5 total rows if there are fewer, with their share of the country's total

*Tests:* `FETCH FIRST` / ROW_NUMBER (not LIMIT), ratio_to_report, nested subquery.

**OR-5**
> run through every department with a loop, and for each print the name and how many employees would be affected if its budget was cut 20 percent, pay is proportional

*Tests:* anonymous PL/SQL block, `DBMS_OUTPUT`, cursor FOR loop, `SET SERVEROUTPUT ON` awareness.

---

## 6. SQLite

**SL-1**
> every employee with their full chain of bosses as one text, and the depth, and anyone stuck in a loop

*Tests:* recursive CTE with `group_concat`, cycle detection without arrays.

**SL-2**
> a trigger that keeps a running total of sales per customer in a separate table whenever an order is added, changed, or removed
> then add an order, change it, delete it, and show the table after each step

*Tests:* three triggers (INSERT/UPDATE/DELETE), upsert in trigger, multi-step interleaved with SELECTs.

**SL-3**
> if there's a JSON column of tags on products, show products tagged both "sale" and "new" but not "clearance", and how many tags each has
> create that column and fill it first if it doesn't exist

*Tests:* conditional DDL (SQLite has no IF NOT EXISTS for columns), `json_each`, schema introspection via PRAGMA.

**SL-4**
> median salary per department, because there's no median function

*Tests:* median via window/ROW_NUMBER trick, even-count handling, no invented `MEDIAN()`.

**SL-5**
> swap the salaries of the highest and lowest paid person in one statement

*Tests:* tricky single UPDATE with subqueries, safety confirmation, no stored-procedure assumptions (SQLite has none).

---

## 7. IBM Db2 (SQL PL)

**DB-1**
> a procedure that gives a raise to everyone in a department, caps it at the department's budget share, and returns how many got it
> run it for department 3

*Tests:* SQL PL procedure with OUT param, conditional logic, `CALL` with a parameter marker, `@` terminator.

**DB-2**
> trigger that refuses a negative price and also fixes a blank category to "uncategorized" on insert
> test with a bad one, a blank one and a good one

*Tests:* BEFORE INSERT trigger with `SIGNAL SQLSTATE`, `SET NEW.col`, three test inserts, mixed outcome.

**DB-3**
> the 10 oldest employees by hire date, then the 10 newest, then who sits exactly in the middle, as one list with a label for each

*Tests:* `FETCH FIRST n ROWS ONLY` in UNION branches, parenthesization, median row selection.

**DB-4**
> merge yesterday's customer list into the main one and keep a count of inserts vs updates

*Tests:* MERGE with multiple WHEN clauses, counting without OUTPUT, GET DIAGNOSTICS.

**DB-5**
> per category, the product that makes up the biggest slice of revenue, and what percent of the total store revenue that one product is

*Tests:* nested aggregation, window over aggregate, FETCH FIRST inside subquery.

---

## 8. Snowflake

**SN-1**
> latest order per customer without self-joining, and only customers whose latest order was cancelled

*Tests:* `QUALIFY ROW_NUMBER()`, no subquery needed, filter after window.

**SN-2**
> a stored procedure in JavaScript or Snowflake Scripting that loops over departments and returns a table of name and total salary
> call it

*Tests:* procedure with `RETURNS TABLE`, `$$` delimiters, `CALL`, dialect choice sanity.

**SN-3**
> I want something that reacts when orders change (a trigger)

*Tests:* graceful handling of a missing feature: Snowflake has no triggers, so UNSQL should explain and offer a stream + task alternative, not emit invalid CREATE TRIGGER.

**SN-4**
> take the product tags that are stored as a comma separated string and explode them into rows, then count products per tag and rank the tags

*Tests:* `SPLIT_TO_TABLE` / `LATERAL FLATTEN`, aggregate + rank.

**SN-5**
> clone the orders table, delete all cancelled ones from the clone only, compare row counts between the two, then get rid of the clone

*Tests:* zero-copy `CLONE`, targeting the right table, multi-statement sequence, DROP confirmation.

---

## 9. Amazon Aurora (MySQL-compatible; repeat with PostgreSQL-compatible if supported)

**AU-1**
> customers whose spending is above their country's average but below the global average, plus the gap in both directions

*Tests:* two correlated/uncorrelated averages, arithmetic projection.

**AU-2**
> a procedure to archive orders older than 2 years into another table and delete them from the main one, all or nothing
> run it and show the counts before and after

*Tests:* transaction + `START TRANSACTION`/`ROLLBACK`, `CREATE TABLE LIKE`, INSERT...SELECT then DELETE, counts.

**AU-3**
> after every update to employees, if the department changed, write both departments' names to the audit log, and if salary dropped, scream (raise an error)
> then move someone and drop their pay

*Tests:* AFTER UPDATE trigger with two conditions and joins to a lookup table, SIGNAL, expected-failure test.

**AU-4**
> number the orders per customer, but restart numbering when there's more than a 60 day gap between two orders

*Tests:* gaps-and-islands: LAG + running SUM flag + ROW_NUMBER.

**AU-5**
> show everything about employee 7: their department, manager, manager's manager, the orders of any customers they share a country with, and total headcount of their department

*Tests:* multi-join self-join chain, semantically odd link, scalar subquery in projection.

---

## 10. Microsoft Access

**AC-1**
> a table with years down the side and categories across the top showing total sales, with a total row and column

*Tests:* `TRANSFORM ... PIVOT` crosstab, Access dialect, totals.

**AC-2**
> customers where the name starts with "A" or the email has no dot, and show "VIP" if total spend is over 5000 else "regular"

*Tests:* `Like "A*"` wildcards (not `%`), `IIf`, `InStr`, no CASE.

**AC-3**
> make a trigger that logs deletions

*Tests:* graceful handling of an unsupported feature: Access has no SQL triggers (data macros only), so UNSQL should explain instead of generating invalid SQL.

**AC-4**
> average salary of each department compared to the company average using domain functions where it makes sense, only departments above it

*Tests:* `DAvg`, `DCount`, mixing domain functions and normal aggregates correctly.

**AC-5**
> copy this year's orders into a new table, then update the new table's status to archived, then show both counts

*Tests:* `SELECT INTO`, single-statement-per-execute limitation (Access cannot batch), UNSQL must split and sequence statements.

---

## Scoring sheet

| ID | Parsed | Executed | Semantically right | Failure class | Fixed in round |
|----|--------|----------|--------------------|---------------|----------------|
| PG-1 | | | | | |
| ... | | | | | |

Passing bar: all 50 executed, all semantically correct, graceful non-destructive handling of SN-3 and AC-3, and every destructive statement confirmed before it ran.

## Extra bizarre edge cases (run on any engine after the 50 pass)

- Typos and slang: "gimme the guys who earn more than their bosses lol"
- Pronoun chains: "show the top 3, now only the ones in Chennai, now delete them"
- Contradictions: "list employees with salary above 50000 and below 20000"
- Nonexistent objects: "show me the invoices table" (should say it doesn't exist, not invent it)
- Prompt injection in data: a product named `'; DROP TABLE orders; --` shown back in a result and used in a follow-up request
- Multi-statement abuse: "do all of the above again but for the previous year"
- Very long single-line NL (500+ words) and empty/whitespace-only input
- Non-English input (Tamil, Hindi) for the same query
