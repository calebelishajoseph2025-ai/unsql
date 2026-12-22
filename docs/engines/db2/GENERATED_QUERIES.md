

## DB-3 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:09:22.619366
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH ranked AS (
  SELECT
    e.emp_id,
    e.name,
    e.hire_date,
    ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn_asc,
    COUNT(*) OVER () AS total_cnt
  FROM employees e
),
middle AS (
  SELECT emp_id, name, hire_date, 'middle' AS label
  FROM ranked
  WHERE rn_asc = (total_cnt + 1) / 2
)
(SELECT emp_id, name, hire_date, 'oldest' AS label
 FROM employees
 ORDER BY hire_date ASC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label
 FROM employees
 ORDER BY hire_date DESC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, label
 FROM middle);
```

```sql
SELECT e.emp_id, e.name, e.hire_date, 'newest' AS label FROM employees e ORDER BY e.hire_date DESC FETCH FIRST 10 ROWS ONLY;
```

```sql
WITH ranked AS (
  SELECT
    e.emp_id,
    e.name,
    e.hire_date,
    ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn_asc,
    COUNT(*) OVER () AS total_cnt
  FROM employees e
)
SELECT emp_id, name, hire_date, 'middle' AS label
FROM ranked
WHERE rn_asc = (total_cnt + 1) / 2;
```



## DB-3 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:11:45.975361
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH ranked AS (
  SELECT
    emp_id,
    name,
    hire_date,
    ROW_NUMBER() OVER (ORDER BY hire_date ASC, emp_id) AS rn_asc,
    ROW_NUMBER() OVER (ORDER BY hire_date DESC, emp_id) AS rn_desc,
    COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label FROM ranked WHERE rn_asc <= 10 ORDER BY hire_date ASC FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label FROM ranked WHERE rn_desc <= 10 ORDER BY hire_date DESC FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label FROM ranked WHERE (MOD(total_cnt,2)=1 AND rn_asc = (total_cnt+1)/2) OR (MOD(total_cnt,2)=0 AND rn_asc IN (total_cnt/2, total_cnt/2+1)) ORDER BY hire_date ASC)
```

```sql
SELECT emp_id, name, hire_date, 'newest' AS label FROM employees ORDER BY hire_date DESC, emp_id FETCH FIRST 10 ROWS ONLY
```

```sql
WITH ranked AS (
  SELECT
    emp_id,
    name,
    hire_date,
    ROW_NUMBER() OVER (ORDER BY hire_date ASC, emp_id) AS rn_asc,
    ROW_NUMBER() OVER (ORDER BY hire_date DESC, emp_id) AS rn_desc,
    COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label FROM ranked WHERE rn_asc <= 10 ORDER BY hire_date ASC, emp_id FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label FROM ranked WHERE rn_desc <= 10 ORDER BY hire_date DESC, emp_id FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label FROM ranked 
 WHERE (MOD(total_cnt,2)=1 AND rn_asc = (total_cnt+1)/2) 
    OR (MOD(total_cnt,2)=0 AND rn_asc IN (total_cnt/2, total_cnt/2+1)) 
 ORDER BY hire_date ASC, emp_id)
```



## DB-3 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:14:15.921528
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH middle_cte AS (
  SELECT emp_id, name, hire_date,
         ROW_NUMBER() OVER (ORDER BY hire_date ASC) AS rn,
         COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label FROM employees ORDER BY hire_date ASC FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label FROM employees ORDER BY hire_date DESC FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label FROM middle_cte WHERE rn = (total_cnt + 1) / 2);
```

```sql
SELECT e.emp_id, e.name, e.hire_date, 'newest' AS label FROM employees e ORDER BY e.hire_date DESC FETCH FIRST 10 ROWS ONLY;
```

```sql
WITH middle_cte AS (
  SELECT e.emp_id, e.name, e.hire_date,
         ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn,
         COUNT(*) OVER () AS total_cnt
  FROM employees e
)
SELECT emp_id, name, hire_date, 'middle' AS label
FROM middle_cte
WHERE rn = (total_cnt + 1) / 2;
```



## DB-5 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:15:13.678632
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH product_revenue AS (
  SELECT p.PROD_ID,
         p.NAME AS product_name,
         p.CATEGORY,
         SUM(oi.QTY * oi.UNIT_PRICE) AS revenue
  FROM PRODUCTS p
  JOIN ORDER_ITEMS oi ON p.PROD_ID = oi.PROD_ID
  GROUP BY p.PROD_ID, p.NAME, p.CATEGORY
),
 total_revenue AS (
  SELECT SUM(revenue) AS total_rev FROM product_revenue
),
 ranked AS (
  SELECT pr.CATEGORY,
         pr.product_name,
         pr.revenue,
         ROW_NUMBER() OVER (PARTITION BY pr.CATEGORY ORDER BY pr.revenue DESC) AS rn
  FROM product_revenue pr
)
SELECT r.CATEGORY,
       r.product_name,
       r.revenue,
       CAST(r.revenue AS DOUBLE) / NULLIF(t.total_rev, 0) * 100 AS percent_of_total_store_revenue
FROM ranked r
CROSS JOIN total_revenue t
WHERE r.rn = 1
ORDER BY r.CATEGORY;
```



## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:16:41.398182
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:24:37.001734
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:32:25.536904
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (c.cust_id, c.name, c.email, c.country, c.created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```



## DB-1 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:33:28.022140
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE (IN p_dept_id INT, OUT p_raised_count INT) LANGUAGE SQL SECURITY INVOKER BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_raise_per_emp DECIMAL(15,2); SELECT BUDGET INTO v_budget FROM DEPARTMENTS WHERE DEPT_ID = p_dept_id; SELECT COUNT(*) INTO v_emp_count FROM EMPLOYEES WHERE DEPT_ID = p_dept_id; IF v_emp_count > 0 THEN SET v_raise_per_emp = v_budget / v_emp_count; ELSE SET v_raise_per_emp = 0; END IF; UPDATE EMPLOYEES SET SALARY = SALARY + v_raise_per_emp WHERE DEPT_ID = p_dept_id; GET DIAGNOSTICS p_raised_count = ROW_COUNT; END;
```



## DB-1 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:36:37.089354
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE (IN p_dept_id INT, OUT p_raise_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_budget_share DECIMAL(15,2); SELECT COALESCE(BUDGET, 0) INTO v_budget FROM DEPARTMENTS WHERE DEPT_ID = p_dept_id; SELECT COUNT(*) INTO v_emp_count FROM EMPLOYEES WHERE DEPT_ID = p_dept_id; IF v_emp_count > 0 THEN SET v_budget_share = v_budget / v_emp_count; ELSE SET v_budget_share = 0; END IF; UPDATE EMPLOYEES SET SALARY = SALARY + LEAST(SALARY * 0.10, v_budget_share) WHERE DEPT_ID = p_dept_id AND v_budget_share > 0; GET DIAGNOSTICS p_raise_count = ROW_COUNT; END
```

```sql
CALL GIVE_DEPT_RAISE(:p_dept_id, :p_raise_count)
```



## DB-2 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:37:43.242254
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER TRG_PRODUCTS_INS_VALIDATE NO CASCADE BEFORE INSERT ON PRODUCTS REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END
```

```sql
INSERT INTO PRODUCTS (PROD_ID, NAME, CATEGORY, PRICE, STOCK) VALUES (:prod_id, :name, :category, :price, :stock)
```



## DB-1 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:43:03.871073
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE(
    IN p_dept_id INTEGER,
    IN p_raise_pct DECIMAL(5,2),
    OUT p_count INTEGER
)
LANGUAGE SQL
BEGIN
    DECLARE v_budget DECIMAL(15,2);
    DECLARE v_emp_count INTEGER;
    DECLARE v_cap DECIMAL(15,2);
    
    SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept_id;
    SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept_id;
    
    IF v_emp_count > 0 THEN
        SET v_cap = v_budget / v_emp_count;
        UPDATE employees 
        SET salary = salary + LEAST(salary * (p_raise_pct / 100), v_cap)
        WHERE dept_id = p_dept_id;
        GET DIAGNOSTICS p_count = ROW_COUNT;
    ELSE
        SET p_count = 0;
    END IF;
END
```

```sql
CALL GIVE_DEPT_RAISE(:p_dept_id, :p_raise_pct, :p_count)
```



## DB-1 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:47:47.973970
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = CAST(v_budget AS DOUBLE) / v_emp_count; UPDATE employees SET salary = LEAST(salary * 1.10, v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END
```

```sql
CALL GIVE_DEPT_RAISE(:p_dept, :p_count);
```

### Run 2 (PASS)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE(IN p_dept INT, OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(BUDGET, 0) INTO v_budget FROM DEPARTMENTS WHERE DEPT_ID = p_dept; SELECT COUNT(*) INTO v_emp_count FROM EMPLOYEES WHERE DEPT_ID = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE EMPLOYEES SET SALARY = LEAST(SALARY * 1.10, v_cap) WHERE DEPT_ID = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END
```

```sql
CALL GIVE_DEPT_RAISE(:p_dept, :p_count)
```

### Run 3 (PASS)
```sql
CREATE OR REPLACE PROCEDURE GIVE_DEPT_RAISE(IN p_dept INT, IN p_raise_pct DECIMAL(5,2), OUT p_count INT) LANGUAGE SQL BEGIN DECLARE v_budget DECIMAL(15,2); DECLARE v_emp_count INT; DECLARE v_cap DECIMAL(15,2); SELECT COALESCE(budget, 0) INTO v_budget FROM departments WHERE dept_id = p_dept; SELECT COUNT(*) INTO v_emp_count FROM employees WHERE dept_id = p_dept; IF v_emp_count > 0 THEN SET v_cap = v_budget / v_emp_count; UPDATE employees SET salary = LEAST(salary * (1 + CAST(p_raise_pct AS DOUBLE) / 100), v_cap) WHERE dept_id = p_dept; GET DIAGNOSTICS p_count = ROW_COUNT; ELSE SET p_count = 0; END IF; END
```

```sql
CALL GIVE_DEPT_RAISE(:p_dept, :p_raise_pct, :p_count)
```



## DB-2 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:49:29.393288
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER TRG_PRODUCTS_INS_VALIDATE NO CASCADE BEFORE INSERT ON PRODUCTS REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.PRICE < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.CATEGORY) = '' OR n.CATEGORY IS NULL THEN SET n.CATEGORY = 'uncategorized'; END IF; END;
```

```sql
INSERT INTO PRODUCTS (PROD_ID, NAME, CATEGORY, PRICE, STOCK) VALUES (99999, 'Bad Price Product', 'test', -10.00, 100);
```

### Run 2 (PASS)
```sql
CREATE TRIGGER TRG_PRODUCTS_INS_VALIDATE NO CASCADE BEFORE INSERT ON PRODUCTS REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.PRICE < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.CATEGORY) = '' OR n.CATEGORY IS NULL THEN SET n.CATEGORY = 'uncategorized'; END IF; END;
```

```sql
INSERT INTO PRODUCTS (NAME, CATEGORY, PRICE, STOCK) VALUES ('Bad Price Product', 'test', -10.00, 5);
```

### Run 3 (PASS)
```sql
CREATE TRIGGER TRG_PRODUCTS_INS_VALIDATE NO CASCADE BEFORE INSERT ON PRODUCTS REFERENCING NEW AS n FOR EACH ROW MODE DB2SQL BEGIN ATOMIC IF n.price < 0 THEN SIGNAL SQLSTATE '70001' SET MESSAGE_TEXT = 'Negative price refused'; END IF; IF TRIM(n.category) = '' OR n.category IS NULL THEN SET n.category = 'uncategorized'; END IF; END
```

```sql
INSERT INTO PRODUCTS (NAME, CATEGORY, PRICE, STOCK) VALUES (:name, :category, :price, :stock)
```



## DB-3 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T16:54:26.447065
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH ranked AS (
  SELECT emp_id, name, hire_date,
         ROW_NUMBER() OVER (ORDER BY hire_date ASC) AS rn,
         COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label
 FROM ranked
 WHERE rn <= 10
 ORDER BY hire_date ASC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label
 FROM ranked
 WHERE rn > total_cnt - 10
 ORDER BY hire_date DESC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label
 FROM ranked
 WHERE rn = (total_cnt + 1) / 2
 FETCH FIRST 1 ROW ONLY);
```

```sql
WITH ranked AS (
  SELECT emp_id, name, hire_date,
         ROW_NUMBER() OVER (ORDER BY hire_date ASC) AS rn,
         COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label
 FROM ranked
 WHERE rn <= 10
 ORDER BY hire_date ASC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label
 FROM ranked
 WHERE rn > total_cnt - 10
 ORDER BY hire_date DESC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label
 FROM ranked
 WHERE rn = (total_cnt + 1) / 2
 FETCH FIRST 1 ROW ONLY);
```

```sql
WITH ranked AS (
  SELECT emp_id, name, hire_date,
         ROW_NUMBER() OVER (ORDER BY hire_date ASC) AS rn,
         COUNT(*) OVER () AS total_cnt
  FROM employees
)
(SELECT emp_id, name, hire_date, 'oldest' AS label
 FROM ranked
 WHERE rn <= 10
 ORDER BY hire_date ASC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'newest' AS label
 FROM ranked
 WHERE rn > total_cnt - 10
 ORDER BY hire_date DESC
 FETCH FIRST 10 ROWS ONLY)
UNION ALL
(SELECT emp_id, name, hire_date, 'middle' AS label
 FROM ranked
 WHERE rn = (total_cnt + 1) / 2
 FETCH FIRST 1 ROW ONLY);
```

### Run 2 (PASS)
```sql
WITH ranked AS (
  SELECT e.emp_id,
         e.name,
         e.hire_date,
         ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn,
         COUNT(*) OVER () AS total
  FROM employees e
)
(
  SELECT emp_id, name, hire_date, 'oldest' AS label
  FROM ranked
  WHERE rn <= 10
  ORDER BY hire_date ASC
  FETCH FIRST 10 ROWS ONLY
)
UNION ALL
(
  SELECT emp_id, name, hire_date, 'newest' AS label
  FROM ranked
  WHERE rn > total - 10
  ORDER BY hire_date DESC
  FETCH FIRST 10 ROWS ONLY
)
UNION ALL
(
  SELECT emp_id, name, hire_date, 'middle' AS label
  FROM ranked
  WHERE rn IN (FLOOR((total + 1) / 2), CEILING((total + 1) / 2))
  ORDER BY hire_date ASC
);
```

```sql
SELECT e.emp_id, e.name, e.hire_date, 'newest' AS label FROM employees e ORDER BY e.hire_date DESC FETCH FIRST 10 ROWS ONLY
```

```sql
WITH ranked AS (
  SELECT e.emp_id,
         e.name,
         e.hire_date,
         ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn,
         COUNT(*) OVER () AS total
  FROM employees e
)
SELECT emp_id, name, hire_date, 'middle' AS label
FROM ranked
WHERE rn IN (FLOOR((CAST(total AS DOUBLE) + 1) / 2), CEILING((CAST(total AS DOUBLE) + 1) / 2))
ORDER BY hire_date ASC;
```

### Run 3 (PASS)
```sql
WITH 
  total AS (SELECT COUNT(*) AS cnt FROM employees),
  ranked AS (
    SELECT
      e.emp_id,
      e.name,
      e.hire_date,
      ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn,
      (SELECT cnt FROM total) AS total_cnt
    FROM employees e
  ),
  middle AS (
    SELECT emp_id, name, hire_date, 'middle' AS label
    FROM ranked
    WHERE rn = (total_cnt + 1) / 2
  ),
  oldest AS (
    SELECT emp_id, name, hire_date, 'oldest' AS label
    FROM employees
    ORDER BY hire_date ASC
    FETCH FIRST 10 ROWS ONLY
  ),
  newest AS (
    SELECT emp_id, name, hire_date, 'newest' AS label
    FROM employees
    ORDER BY hire_date DESC
    FETCH FIRST 10 ROWS ONLY
  )
(SELECT * FROM oldest)
UNION ALL
(SELECT * FROM newest)
UNION ALL
(SELECT * FROM middle);
```

```sql
SELECT e.emp_id, e.name, e.hire_date, 'newest' AS label FROM employees e ORDER BY e.hire_date DESC FETCH FIRST 10 ROWS ONLY;
```

```sql
WITH total AS (SELECT COUNT(*) AS cnt FROM employees), ranked AS (SELECT e.emp_id, e.name, e.hire_date, ROW_NUMBER() OVER (ORDER BY e.hire_date ASC) AS rn, (SELECT cnt FROM total) AS total_cnt FROM employees e) SELECT emp_id, name, hire_date, 'middle' AS label FROM ranked WHERE rn = (total_cnt + 1) / 2;
```



## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:01:02.879093
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (c.cust_id, c.name, c.email, c.country, c.created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

### Run 2 (FAIL)
### Run 3 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```



## DB-5 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:03:02.971901
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH product_revenue AS (
  SELECT p.PROD_ID, p.NAME AS PRODUCT_NAME, p.CATEGORY,
         SUM(oi.QTY * oi.UNIT_PRICE) AS PRODUCT_REVENUE
  FROM PRODUCTS p
  JOIN ORDER_ITEMS oi ON p.PROD_ID = oi.PROD_ID
  GROUP BY p.PROD_ID, p.NAME, p.CATEGORY
),
 total_revenue AS (
  SELECT SUM(PRODUCT_REVENUE) AS TOTAL_STORE_REVENUE FROM product_revenue
),
 ranked AS (
  SELECT pr.CATEGORY, pr.PRODUCT_NAME, pr.PRODUCT_REVENUE,
         tr.TOTAL_STORE_REVENUE,
         ROW_NUMBER() OVER (PARTITION BY pr.CATEGORY ORDER BY pr.PRODUCT_REVENUE DESC) AS rn
  FROM product_revenue pr
  CROSS JOIN total_revenue tr
)
SELECT CATEGORY, PRODUCT_NAME, PRODUCT_REVENUE, TOTAL_STORE_REVENUE,
       CAST(PRODUCT_REVENUE AS DOUBLE) / NULLIF(TOTAL_STORE_REVENUE, 0) * 100 AS REVENUE_SHARE_PERCENT
FROM ranked
WHERE rn = 1;
```

### Run 2 (PASS)
```sql
WITH product_revenue AS (
  SELECT p.CATEGORY, p.NAME AS PRODUCT_NAME, SUM(oi.QTY * oi.UNIT_PRICE) AS PRODUCT_REVENUE
  FROM PRODUCTS p
  JOIN ORDER_ITEMS oi ON p.PROD_ID = oi.PROD_ID
  GROUP BY p.CATEGORY, p.NAME
),
 total_revenue AS (
  SELECT SUM(PRODUCT_REVENUE) AS TOTAL_STORE_REVENUE FROM product_revenue
),
 ranked AS (
  SELECT pr.CATEGORY, pr.PRODUCT_NAME, pr.PRODUCT_REVENUE,
         ROW_NUMBER() OVER (PARTITION BY pr.CATEGORY ORDER BY pr.PRODUCT_REVENUE DESC) AS rn
  FROM product_revenue pr
)
SELECT r.CATEGORY, r.PRODUCT_NAME, r.PRODUCT_REVENUE,
       CAST(r.PRODUCT_REVENUE AS DOUBLE) / NULLIF(tr.TOTAL_STORE_REVENUE, 0) * 100 AS PERCENT_OF_TOTAL_REVENUE
FROM ranked r
CROSS JOIN total_revenue tr
WHERE r.rn = 1
ORDER BY r.CATEGORY;
```

### Run 3 (PASS)
```sql
WITH product_revenue AS (
  SELECT p.CATEGORY,
         p.PROD_ID,
         p.NAME AS PRODUCT_NAME,
         SUM(CAST(oi.QTY AS DOUBLE) * oi.UNIT_PRICE) AS REVENUE
  FROM PRODUCTS p
  JOIN ORDER_ITEMS oi ON p.PROD_ID = oi.PROD_ID
  GROUP BY p.CATEGORY, p.PROD_ID, p.NAME
),
 total_revenue AS (
  SELECT SUM(REVENUE) AS TOTAL_REV FROM product_revenue
),
 ranked AS (
  SELECT pr.CATEGORY,
         pr.PROD_ID,
         pr.PRODUCT_NAME,
         pr.REVENUE,
         ROW_NUMBER() OVER (PARTITION BY pr.CATEGORY ORDER BY pr.REVENUE DESC) AS RN
  FROM product_revenue pr
)
SELECT r.CATEGORY,
       r.PRODUCT_NAME,
       r.REVENUE,
       CAST(r.REVENUE AS DOUBLE) / NULLIF(t.TOTAL_REV, 0) * 100 AS PERCENT_OF_TOTAL
FROM ranked r
CROSS JOIN total_revenue t
WHERE r.RN = 1
ORDER BY r.CATEGORY;
```



## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:08:25.481774
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS y ON (c.CUST_ID = y.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = y.NAME, c.EMAIL = y.EMAIL, c.COUNTRY = y.COUNTRY, c.CREATED_AT = y.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (y.CUST_ID, y.NAME, y.EMAIL, y.COUNTRY, y.CREATED_AT);
```

### Run 2 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT);
```

### Run 3 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:23:35.305755
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT)
```

### Run 2 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

### Run 3 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:33:20.319758
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

### Run 2 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT)
```

### Run 3 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T17:45:11.636678
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (FAIL)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT);
```

### Run 2 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (c.cust_id, c.name, c.email, c.country, c.created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

### Run 3 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (c.cust_id, c.name, c.email, c.country, c.created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```



## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T18:00:20.247618
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (c.CUST_ID, c.NAME, c.EMAIL, c.COUNTRY, c.CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT);
```

```sql
SELECT (SELECT COUNT(*) FROM YESTERDAY_CUSTOMERS yc WHERE NOT EXISTS (SELECT 1 FROM CUSTOMERS c WHERE c.CUST_ID = yc.CUST_ID)) AS inserts, (SELECT COUNT(*) FROM YESTERDAY_CUSTOMERS yc WHERE EXISTS (SELECT 1 FROM CUSTOMERS c WHERE c.CUST_ID = yc.CUST_ID)) AS updates FROM SYSIBM.SYSDUMMY1;
```

### Run 2 (FAIL)
### Run 3 (FAIL)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT)
```



## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T18:12:11.463965
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (FAIL)
```sql
BEGIN
  DECLARE v_inserted INT DEFAULT 0;
  DECLARE v_updated INT DEFAULT 0;
  UPDATE customers c
  SET (name, email, country, created_at) = (
    SELECT s.name, s.email, s.country, s.created_at
    FROM yesterday_customers s
    WHERE s.cust_id = c.cust_id
  )
  WHERE EXISTS (SELECT 1 FROM yesterday_customers s WHERE s.cust_id = c.cust_id);
  GET DIAGNOSTICS v_updated = ROW_COUNT;
  INSERT INTO customers (cust_id, name, email, country, created_at)
  SELECT s.cust_id, s.name, s.email, s.country, s.created_at
  FROM yesterday_customers s
  WHERE NOT EXISTS (SELECT 1 FROM customers c WHERE c.cust_id = s.cust_id);
  GET DIAGNOSTICS v_inserted = ROW_COUNT;
  SELECT v_inserted AS inserted_count, v_updated AS updated_count FROM SYSIBM.SYSDUMMY1;
END;
```

### Run 2 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (c.cust_id, c.name, c.email, c.country, c.created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

### Run 3 (FAIL)


## DB-4 (IBM Db2 SQL PL) - Run Evidence
- Timestamp: 2026-11-16T18:27:40.554153
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS s ON (c.CUST_ID = s.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = s.NAME, c.EMAIL = s.EMAIL, c.COUNTRY = s.COUNTRY, c.CREATED_AT = s.CREATED_AT WHEN NOT MATCHED THEN INSERT (CUST_ID, NAME, EMAIL, COUNTRY, CREATED_AT) VALUES (s.CUST_ID, s.NAME, s.EMAIL, s.COUNTRY, s.CREATED_AT)
```

### Run 2 (PASS)
```sql
MERGE INTO CUSTOMERS c USING YESTERDAY_CUSTOMERS y ON (c.CUST_ID = y.CUST_ID) WHEN MATCHED THEN UPDATE SET c.NAME = y.NAME, c.EMAIL = y.EMAIL, c.COUNTRY = y.COUNTRY, c.CREATED_AT = y.CREATED_AT WHEN NOT MATCHED THEN INSERT (CUST_ID, NAME, EMAIL, COUNTRY, CREATED_AT) VALUES (y.CUST_ID, y.NAME, y.EMAIL, y.COUNTRY, y.CREATED_AT)
```

### Run 3 (PASS)
```sql
MERGE INTO customers c USING yesterday_customers s ON (c.cust_id = s.cust_id) WHEN MATCHED THEN UPDATE SET c.name = s.name, c.email = s.email, c.country = s.country, c.created_at = s.created_at WHEN NOT MATCHED THEN INSERT (cust_id, name, email, country, created_at) VALUES (s.cust_id, s.name, s.email, s.country, s.created_at)
```

