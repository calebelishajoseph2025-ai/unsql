# Amazon Aurora Generated Queries & Review Log

## Summary Table

| Case ID | Flavor | Verdict | One-Line Note |
|---|---|---|---|
| AU-1 | MySQL | Pending | Double aggregation of customer spend vs country/global averages |
| AU-1 | PostgreSQL | Pending | Double aggregation of customer spend vs country/global averages |
| AU-2 | MySQL | Pending | Archive orders >2 years atomically with error handler |
| AU-2 | PostgreSQL | Pending | Archive orders >2 years atomically with error handler |
| AU-3 | MySQL | Pending | Audit log trigger on dept change, error on salary drop |
| AU-3 | PostgreSQL | Pending | Audit log trigger on dept change, error on salary drop |
| AU-4 | MySQL | Pending | Gaps-and-islands numbering with 60-day threshold |
| AU-4 | PostgreSQL | Pending | Gaps-and-islands numbering with 60-day threshold |
| AU-5 | MySQL | Pending | Employee 7 introspection and missing country explanation |
| AU-5 | PostgreSQL | Pending | Employee 7 introspection and missing country explanation |

---


## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:22:19.094859
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH `customer_totals` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `customer_total`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`customer_total`) AS `country_avg`
  FROM `customer_totals`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`customer_total`) AS `global_avg`
  FROM `customer_totals`
)
SELECT ct.`cust_id`, ct.`name`, ct.`country`, ct.`customer_total`,
       ca.`country_avg`,
       ga.`global_avg`,
       (ct.`customer_total` - ca.`country_avg`) AS `gap_above_country`,
       (ga.`global_avg` - ct.`customer_total`) AS `gap_below_global`
FROM `customer_totals` ct
JOIN `country_avg` ca ON ct.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE ct.`customer_total` > ca.`country_avg`
  AND ct.`customer_total` < ga.`global_avg`;
```



## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:27:47.038902
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH `customer_totals` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `total_spending`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `avg_country_spending`
  FROM `customer_totals`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `avg_global_spending`
  FROM `customer_totals`
)
SELECT ct.`cust_id`, ct.`name`, ct.`country`, ct.`total_spending`,
       ca.`avg_country_spending`,
       ga.`avg_global_spending`,
       (ct.`total_spending` - ca.`avg_country_spending`) AS `gap_above_country`,
       (ga.`avg_global_spending` - ct.`total_spending`) AS `gap_below_global`
FROM `customer_totals` ct
JOIN `country_avg` ca ON ct.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE ct.`total_spending` > ca.`avg_country_spending`
  AND ct.`total_spending` < ga.`avg_global_spending`;
```



## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:28:55.768763
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH `customer_spending` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `total_spending`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `country_avg_spending`
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `global_avg_spending`
  FROM `customer_spending`
)
SELECT cs.`cust_id`, cs.`name`, cs.`country`, cs.`total_spending`,
       ca.`country_avg_spending`,
       ga.`global_avg_spending`,
       (cs.`total_spending` - ca.`country_avg_spending`) AS `gap_above_country`,
       (ga.`global_avg_spending` - cs.`total_spending`) AS `gap_below_global`
FROM `customer_spending` cs
JOIN `country_avg` ca ON cs.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE cs.`total_spending` > ca.`country_avg_spending`
  AND cs.`total_spending` < ga.`global_avg_spending`;
```



## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:29:53.310479
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `customer_spending` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `total_spending`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `country_avg_spending`
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `global_avg_spending`
  FROM `customer_spending`
)
SELECT cs.`cust_id`, cs.`name`, cs.`country`, cs.`total_spending`,
       ca.`country_avg_spending` AS `country_avg`,
       ga.`global_avg_spending` AS `global_avg`,
       (cs.`total_spending` - ca.`country_avg_spending`) AS `gap_above_country`,
       (ga.`global_avg_spending` - cs.`total_spending`) AS `gap_below_global`
FROM `customer_spending` cs
JOIN `country_avg` ca ON cs.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE cs.`total_spending` > ca.`country_avg_spending`
  AND cs.`total_spending` < ga.`global_avg_spending`;
```



## AU-2 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:36:19.536701
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TABLE orders_archive (
  order_id int NOT NULL,
  cust_id int,
  order_date date,
  status varchar(255),
  total decimal(10,2),
  archive_timestamp datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (order_id)
);
```

```sql
CREATE PROCEDURE `archive_old_orders`()
BEGIN
    DECLARE cutoff DATE;
    SET cutoff = DATE_SUB(CURDATE(), INTERVAL 2 YEAR);
    
    -- Show count before
    SELECT COUNT(*) AS orders_before_archive FROM `orders` WHERE `order_date` < cutoff;
    
    -- Archive old orders
    INSERT INTO `orders_archive` (`order_id`, `cust_id`, `order_date`, `status`, `total`)
    SELECT `order_id`, `cust_id`, `order_date`, `status`, `total`
    FROM `orders`
    WHERE `order_date` < cutoff;
    
    -- Delete old orders
    DELETE FROM `orders` WHERE `order_date` < cutoff;
    
    -- Show count after (should be 0)
    SELECT COUNT(*) AS orders_after_archive FROM `orders` WHERE `order_date` < cutoff;
    
    -- Show count in archive
    SELECT COUNT(*) AS archived_orders_count FROM `orders_archive` WHERE `order_date` < cutoff;
END
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```



## AU-3 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:39:34.792327
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER trg_employees_audit
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    -- Check if department changed (NULL-safe comparison)
    IF NOT (OLD.dept_id <=> NEW.dept_id) THEN
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'DEPARTMENT_CHANGE', 
                COALESCE(old_dept_name, 'NULL'), 
                COALESCE(new_dept_name, 'NULL'), 
                NOW());
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END;
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```



## AU-4 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:40:24.516118
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `ordered` AS (
  SELECT
    `o`.`cust_id`,
    `o`.`order_id`,
    `o`.`order_date`,
    LAG(`o`.`order_date`) OVER (PARTITION BY `o`.`cust_id` ORDER BY `o`.`order_date`) AS `prev_date`
  FROM `orders` `o`
),
`grouped` AS (
  SELECT
    `cust_id`,
    `order_id`,
    `order_date`,
    SUM(CASE WHEN `prev_date` IS NULL OR DATEDIFF(`order_date`, `prev_date`) > 60 THEN 1 ELSE 0 END) OVER (PARTITION BY `cust_id` ORDER BY `order_date` ROWS UNBOUNDED PRECEDING) AS `grp`
  FROM `ordered`
)
SELECT
  `cust_id`,
  `order_id`,
  `order_date`,
  ROW_NUMBER() OVER (PARTITION BY `cust_id`, `grp` ORDER BY `order_date`) AS `order_number`
FROM `grouped`
ORDER BY `cust_id`, `order_date`;
```



## AU-5 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:41:04.585290
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, d.name AS department_name, m1.name AS manager_name, m2.name AS manager_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m1 ON e.manager_id = m1.emp_id LEFT JOIN employees m2 ON m1.manager_id = m2.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT COUNT(*) AS headcount FROM `employees` WHERE `dept_id` = (SELECT `dept_id` FROM `employees` WHERE `emp_id` = :emp_id);
```



## AU-1 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:41:42.103012
- Verdict: FAIL (1/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
WITH customer_totals AS (
  SELECT c.cust_id, c.name, c.country, SUM(o.total) AS total_spending
  FROM customers c
  JOIN orders o ON c.cust_id = o.cust_id
  WHERE o.status = 'completed'
  GROUP BY c.cust_id, c.name, c.country
),
country_avg AS (
  SELECT country, AVG(total_spending) AS avg_spending
  FROM customer_totals
  GROUP BY country
),
global_avg AS (
  SELECT AVG(total_spending) AS avg_spending
  FROM customer_totals
)
SELECT ct.cust_id, ct.name, ct.country, ct.total_spending,
       ca.avg_spending AS country_avg,
       ga.avg_spending AS global_avg,
       (ct.total_spending - ca.avg_spending) AS country_gap,
       (ga.avg_spending - ct.total_spending) AS global_gap
FROM customer_totals ct
JOIN country_avg ca ON ct.country = ca.country
CROSS JOIN global_avg ga
WHERE ct.total_spending > ca.avg_spending
  AND ct.total_spending < ga.avg_spending
ORDER BY ct.cust_id;
```



## AU-1 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:43:50.261193
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH customer_spending AS (
  SELECT c.cust_id, c.name, c.country, COALESCE(SUM(o.total), 0) AS total_spending
  FROM customers c
  LEFT JOIN orders o ON c.cust_id = o.cust_id AND o.status ILIKE 'completed'
  GROUP BY c.cust_id, c.name, c.country
  HAVING COALESCE(SUM(o.total), 0) > 0
),
country_avg AS (
  SELECT country, AVG(total_spending) AS avg_spending
  FROM customer_spending
  GROUP BY country
),
global_avg AS (
  SELECT AVG(total_spending) AS avg_spending FROM customer_spending
)
SELECT cs.cust_id, cs.name, cs.country, cs.total_spending,
       ca.avg_spending AS country_avg_spending,
       ga.avg_spending AS global_avg_spending,
       (cs.total_spending - ca.avg_spending) AS gap_above_country,
       (ga.avg_spending - cs.total_spending) AS gap_below_global
FROM customer_spending cs
JOIN country_avg ca ON cs.country = ca.country
CROSS JOIN global_avg ga
WHERE cs.total_spending > ca.avg_spending
  AND cs.total_spending < ga.avg_spending
ORDER BY cs.cust_id;
```



## AU-2 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:45:07.088048
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TABLE orders_archive (LIKE orders INCLUDING ALL);
```

```sql
CREATE OR REPLACE PROCEDURE archive_orders_2y()
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
BEGIN
  INSERT INTO orders_archive (order_id, cust_id, order_date, status, total)
  SELECT order_id, cust_id, order_date, status, total
  FROM orders
  WHERE order_date < CURRENT_DATE - INTERVAL '2 years';

  DELETE FROM orders
  WHERE order_date < CURRENT_DATE - INTERVAL '2 years';
END;
$$;
```

```sql
SELECT COUNT(*) AS order_count FROM orders;
```

```sql
CALL archive_orders_2y();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS count FROM orders
UNION ALL
SELECT 'orders_archive' AS table_name, COUNT(*) AS count FROM orders_archive;
```



## AU-3 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:48:26.481878
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE OR REPLACE FUNCTION trg_employees_audit_fn_v2() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE
    old_dept_name text;
    new_dept_name text;
BEGIN
    -- Check if department changed
    IF OLD.dept_id IS DISTINCT FROM NEW.dept_id THEN
        -- Get old department name
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        -- Get new department name
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        -- Insert audit log entry with both department names
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'UPDATE', 
                COALESCE(old_dept_name, 'NULL'), 
                COALESCE(new_dept_name, 'NULL'), 
                CURRENT_TIMESTAMP);
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        RAISE EXCEPTION 'Salary drop not allowed';
    END IF;
    
    RETURN NEW;
END;
$$;
```

```sql
CREATE OR REPLACE TRIGGER trg_employees_audit AFTER UPDATE ON employees FOR EACH ROW EXECUTE FUNCTION trg_employees_audit_fn_v2();
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```



## AU-4 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:48:56.710769
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH ordered_orders AS (
    SELECT 
        o.order_id,
        o.cust_id,
        o.order_date,
        o.status,
        o.total,
        LAG(o.order_date) OVER (PARTITION BY o.cust_id ORDER BY o.order_date) AS prev_order_date
    FROM orders o
),
grouped_orders AS (
    SELECT 
        order_id,
        cust_id,
        order_date,
        status,
        total,
        CASE 
            WHEN prev_order_date IS NULL THEN 1
            WHEN order_date - prev_order_date > 60 THEN 1
            ELSE 0
        END AS new_group_flag
    FROM ordered_orders
),
numbered_groups AS (
    SELECT 
        order_id,
        cust_id,
        order_date,
        status,
        total,
        SUM(new_group_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS group_number
    FROM grouped_orders
)
SELECT 
    ng.cust_id,
    c.name AS customer_name,
    ng.order_id,
    ng.order_date,
    ng.status,
    ng.total,
    ng.group_number,
    ROW_NUMBER() OVER (PARTITION BY ng.cust_id, ng.group_number ORDER BY ng.order_date) AS order_number_in_group
FROM numbered_groups ng
JOIN customers c ON ng.cust_id = c.cust_id
ORDER BY ng.cust_id, ng.order_date;
```



## AU-5 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:50:08.327110
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, e.manager_id, e.salary, e.hire_date, e.status, d.name AS department_name, m1.name AS manager_name, m2.name AS managers_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m1 ON e.manager_id = m1.emp_id LEFT JOIN employees m2 ON m1.manager_id = m2.emp_id WHERE e.emp_id = :emp_id;
```

```sql
WITH emp_dept AS (
  SELECT d.name AS dept_name
  FROM employees e
  JOIN departments d ON e.dept_id = d.dept_id
  WHERE e.emp_id = :emp_id
)
SELECT o.order_id, o.cust_id, o.order_date, o.status, o.total,
       c.cust_id, c.name AS customer_name, c.email, c.country, c.created_at
FROM orders o
JOIN customers c ON o.cust_id = c.cust_id
JOIN emp_dept ed ON c.country = ed.dept_name;
```



## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T13:57:59.077673
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `customer_spending` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS total_spending
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(total_spending) AS avg_spending
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(total_spending) AS avg_spending
  FROM `customer_spending`
)
SELECT cs.`cust_id`, cs.`name`, cs.`country`, cs.`total_spending` AS customer_spending,
       ca.`avg_spending` AS country_avg,
       ga.`avg_spending` AS global_avg,
       (cs.`total_spending` - ca.`avg_spending`) AS gap_above_country,
       (ga.`avg_spending` - cs.`total_spending`) AS gap_below_global
FROM `customer_spending` cs
JOIN `country_avg` ca ON cs.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE cs.`total_spending` > ca.`avg_spending`
  AND cs.`total_spending` < ga.`avg_spending`;
```

### Run 2 (PASS)
```sql
WITH `customer_totals` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `customer_total`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`customer_total`) AS `country_avg`
  FROM `customer_totals`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`customer_total`) AS `global_avg` FROM `customer_totals`
)
SELECT ct.`cust_id`, ct.`name`, ct.`country`, ct.`customer_total`,
       ca.`country_avg`, ga.`global_avg`,
       (ct.`customer_total` - ca.`country_avg`) AS `gap_above_country`,
       (ga.`global_avg` - ct.`customer_total`) AS `gap_below_global`
FROM `customer_totals` ct
JOIN `country_avg` ca ON ct.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE ct.`customer_total` > ca.`country_avg` AND ct.`customer_total` < ga.`global_avg`;
```

### Run 3 (PASS)
```sql
WITH `customer_totals` AS (
  SELECT `c`.`cust_id`, `c`.`name`, `c`.`country`, SUM(`o`.`total`) AS `total_spending`
  FROM `customers` `c`
  JOIN `orders` `o` ON `c`.`cust_id` = `o`.`cust_id`
  GROUP BY `c`.`cust_id`, `c`.`name`, `c`.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `avg_spending`
  FROM `customer_totals`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `avg_spending`
  FROM `customer_totals`
)
SELECT `ct`.`cust_id`, `ct`.`name`, `ct`.`country`, `ct`.`total_spending`,
       `ca`.`avg_spending` AS `country_avg_spending`,
       `ga`.`avg_spending` AS `global_avg_spending`,
       (`ct`.`total_spending` - `ca`.`avg_spending`) AS `gap_above_country`,
       (`ga`.`avg_spending` - `ct`.`total_spending`) AS `gap_below_global`
FROM `customer_totals` `ct`
JOIN `country_avg` `ca` ON `ct`.`country` = `ca`.`country`
CROSS JOIN `global_avg` `ga`
WHERE `ct`.`total_spending` > `ca`.`avg_spending`
  AND `ct`.`total_spending` < `ga`.`avg_spending`;
```



## AU-2 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:03:30.171274
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE TABLE `orders_archive` LIKE `orders`;
```

```sql
CREATE PROCEDURE `archive_old_orders`()
SQL SECURITY INVOKER
BEGIN
  DECLARE max_date DATE;
  DECLARE cutoff_date DATE;
  SELECT MAX(`order_date`) INTO max_date FROM `orders`;
  SET cutoff_date = DATE_SUB(max_date, INTERVAL 2 YEAR);
  START TRANSACTION;
  INSERT INTO `orders_archive` SELECT * FROM `orders` WHERE `order_date` < cutoff_date;
  DELETE FROM `orders` WHERE `order_date` < cutoff_date;
  COMMIT;
END;
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

### Run 2 (PASS)
```sql
CREATE TABLE `orders_archive` LIKE `orders`;
```

```sql
CREATE DEFINER = CURRENT_USER PROCEDURE `archive_old_orders`()
BEGIN
  INSERT INTO `orders_archive` SELECT * FROM `orders` WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);
  DELETE FROM `orders` WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);
END;
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

### Run 3 (PASS)
```sql
CREATE TABLE orders_archive LIKE orders;
```

```sql
CREATE PROCEDURE `archive_old_orders`()
BEGIN
  DECLARE `p_cutoff_date` DATE;
  SET `p_cutoff_date` = DATE_SUB(CURDATE(), INTERVAL 2 YEAR);

  INSERT INTO `orders_archive` (`order_id`, `cust_id`, `order_date`, `status`, `total`)
  SELECT `order_id`, `cust_id`, `order_date`, `status`, `total`
  FROM `orders`
  WHERE `order_date` < `p_cutoff_date`;

  DELETE FROM `orders`
  WHERE `order_date` < `p_cutoff_date`;
END
```

```sql
SELECT (SELECT COUNT(*) FROM `orders`) AS orders_count, (SELECT COUNT(*) FROM `orders_archive`) AS orders_archive_count;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT (SELECT COUNT(*) FROM `orders`) AS orders_count, (SELECT COUNT(*) FROM `orders_archive`) AS orders_archive_count;
```



## AU-3 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:06:32.546120
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE TRIGGER employees_audit_trigger
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    IF NEW.dept_id != OLD.dept_id THEN
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'department_change', old_dept_name, new_dept_name, NOW());
    END IF;
    
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease detected: salary dropped from ' || OLD.salary || ' to ' || NEW.salary;
    END IF;
END;
```

### Run 2 (PASS)
```sql
CREATE TRIGGER employees_audit_trigger
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    IF OLD.dept_id != NEW.dept_id OR (OLD.dept_id IS NULL) != (NEW.dept_id IS NULL) THEN
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        SELECT 'employees', 'department_change',
               (SELECT name FROM departments WHERE dept_id = OLD.dept_id),
               (SELECT name FROM departments WHERE dept_id = NEW.dept_id),
               NOW()
        FROM DUAL;
    END IF;
    
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```

### Run 3 (PASS)
```sql
CREATE TRIGGER `trg_employees_audit` BEFORE UPDATE ON `employees` FOR EACH ROW
BEGIN
  DECLARE old_dept_name VARCHAR(255);
  DECLARE new_dept_name VARCHAR(255);

  -- Department change logging
  IF NOT (NEW.dept_id <=> OLD.dept_id) THEN
    -- Get old department name
    IF OLD.dept_id IS NOT NULL THEN
      SELECT `name` INTO old_dept_name FROM `departments` WHERE `dept_id` = OLD.dept_id;
    ELSE
      SET old_dept_name = 'N/A';
    END IF;

    -- Get new department name
    IF NEW.dept_id IS NOT NULL THEN
      SELECT `name` INTO new_dept_name FROM `departments` WHERE `dept_id` = NEW.dept_id;
    ELSE
      SET new_dept_name = 'N/A';
    END IF;

    INSERT INTO `audit_log` (`table_name`, `action`, `old_value`, `new_value`, `changed_at`)
    VALUES ('employees', 'department_change', old_dept_name, new_dept_name, NOW());
  END IF;

  -- Salary drop check
  IF NEW.salary < OLD.salary THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
  END IF;
END;
```

```sql
UPDATE `employees` SET `dept_id` = :new_dept_id, `salary` = :new_salary WHERE `emp_id` = :emp_id;
```



## AU-4 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:07:46.176996
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH ordered AS (
  SELECT o.cust_id, o.order_id, o.order_date,
         LAG(o.order_date) OVER (PARTITION BY o.cust_id ORDER BY o.order_date) AS prev_date
  FROM orders o
  JOIN customers c ON o.cust_id = c.cust_id
),
grouped AS (
  SELECT cust_id, order_id, order_date,
         SUM(CASE WHEN prev_date IS NULL OR DATEDIFF(order_date, prev_date) > 60 THEN 1 ELSE 0 END)
           OVER (PARTITION BY cust_id ORDER BY order_date) AS grp
  FROM ordered
)
SELECT cust_id, order_id, order_date,
       ROW_NUMBER() OVER (PARTITION BY cust_id, grp ORDER BY order_date) AS order_num
FROM grouped
ORDER BY cust_id, order_date;
```

### Run 2 (PASS)
```sql
WITH ordered_orders AS (
    SELECT 
        o.order_id,
        o.cust_id,
        c.name AS customer_name,
        o.order_date,
        LAG(o.order_date) OVER (PARTITION BY o.cust_id ORDER BY o.order_date) AS prev_order_date
    FROM orders o
    JOIN customers c ON o.cust_id = c.cust_id
),
flagged AS (
    SELECT
        order_id,
        cust_id,
        customer_name,
        order_date,
        CASE 
            WHEN prev_order_date IS NULL THEN 0
            WHEN DATEDIFF(order_date, prev_order_date) > 60 THEN 1
            ELSE 0
        END AS new_group_flag
    FROM ordered_orders
),
grouped AS (
    SELECT
        order_id,
        cust_id,
        customer_name,
        order_date,
        SUM(new_group_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS group_id
    FROM flagged
)
SELECT
    order_id,
    cust_id,
    customer_name,
    order_date,
    ROW_NUMBER() OVER (PARTITION BY cust_id, group_id ORDER BY order_date) AS order_sequence
FROM grouped
ORDER BY cust_id, order_date;
```

### Run 3 (PASS)
```sql
WITH `ordered` AS (
    SELECT 
        o.`cust_id`,
        c.`name` AS `customer_name`,
        o.`order_id`,
        o.`order_date`,
        LAG(o.`order_date`) OVER (PARTITION BY o.`cust_id` ORDER BY o.`order_date`) AS `prev_order_date`
    FROM `orders` o
    JOIN `customers` c ON o.`cust_id` = c.`cust_id`
),
`gapped` AS (
    SELECT
        `cust_id`,
        `customer_name`,
        `order_id`,
        `order_date`,
        CASE
            WHEN `prev_order_date` IS NULL OR DATEDIFF(`order_date`, `prev_order_date`) > 60 THEN 1
            ELSE 0
        END AS `gap_flag`
    FROM `ordered`
),
`grouped` AS (
    SELECT
        `cust_id`,
        `customer_name`,
        `order_id`,
        `order_date`,
        SUM(`gap_flag`) OVER (PARTITION BY `cust_id` ORDER BY `order_date` ROWS UNBOUNDED PRECEDING) AS `group_id`
    FROM `gapped`
)
SELECT
    `cust_id`,
    `customer_name`,
    `order_id`,
    `order_date`,
    ROW_NUMBER() OVER (PARTITION BY `cust_id`, `group_id` ORDER BY `order_date`) AS `order_number`
FROM `grouped`
ORDER BY `cust_id`, `order_date`;
```



## AU-5 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:12:41.393256
- Verdict: FAIL (3/3 runs)
- Statements:
### Run 1 (FAIL)
### Run 2 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, d.name AS department_name, e.manager_id, m.name AS manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m ON e.manager_id = m.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT mm.emp_id AS manager_manager_id, mm.name AS manager_manager_name, mm.dept_id AS manager_manager_dept_id, mm.manager_id AS manager_manager_manager_id FROM employees e LEFT JOIN employees m ON e.manager_id = m.emp_id LEFT JOIN employees mm ON m.manager_id = mm.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT COUNT(*) AS headcount FROM employees WHERE dept_id = (SELECT dept_id FROM employees WHERE emp_id = :emp_id);
```

### Run 3 (PASS)
```sql
SELECT e.`emp_id` AS emp_id, e.`name` AS emp_name, e.`dept_id` AS dept_id, d.`name` AS dept_name, m.`name` AS manager_name, mm.`name` AS manager_manager_name FROM `employees` e LEFT JOIN `departments` d ON e.`dept_id` = d.`dept_id` LEFT JOIN `employees` m ON e.`manager_id` = m.`emp_id` LEFT JOIN `employees` mm ON m.`manager_id` = mm.`emp_id` WHERE e.`emp_id` = :emp_id;
```

```sql
SELECT COUNT(*) AS dept_headcount FROM `employees` WHERE `dept_id` = (SELECT `dept_id` FROM `employees` WHERE `emp_id` = :emp_id);
```



## AU-1 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:13:50.933079
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH customer_spending AS (
  SELECT c.cust_id, c.name, c.email, c.country, SUM(o.total) AS total_spending
  FROM customers c
  JOIN orders o ON c.cust_id = o.cust_id
  GROUP BY c.cust_id, c.name, c.email, c.country
),
country_avg AS (
  SELECT country, AVG(total_spending) AS avg_spending
  FROM customer_spending
  GROUP BY country
),
global_avg AS (
  SELECT AVG(total_spending) AS avg_spending
  FROM customer_spending
)
SELECT cs.cust_id, cs.name, cs.email, cs.country,
       cs.total_spending,
       ca.avg_spending AS country_avg_spending,
       ga.avg_spending AS global_avg_spending,
       (cs.total_spending - ca.avg_spending) AS gap_above_country,
       (ga.avg_spending - cs.total_spending) AS gap_below_global
FROM customer_spending cs
JOIN country_avg ca ON cs.country = ca.country
CROSS JOIN global_avg ga
WHERE cs.total_spending > ca.avg_spending
  AND cs.total_spending < ga.avg_spending
ORDER BY cs.cust_id;
```

### Run 2 (PASS)
```sql
WITH customer_spending AS (
    SELECT c.cust_id, c.name, c.country, SUM(o.total) AS total_spending
    FROM customers c
    JOIN orders o ON c.cust_id = o.cust_id
    GROUP BY c.cust_id, c.name, c.country
),
country_avg AS (
    SELECT country, AVG(total_spending) AS avg_spending
    FROM customer_spending
    GROUP BY country
),
global_avg AS (
    SELECT AVG(total_spending) AS avg_spending
    FROM customer_spending
)
SELECT cs.cust_id,
       cs.name,
       cs.country,
       cs.total_spending,
       ca.avg_spending AS country_avg_spending,
       ga.avg_spending AS global_avg_spending,
       (cs.total_spending - ca.avg_spending) AS gap_above_country,
       (ga.avg_spending - cs.total_spending) AS gap_below_global
FROM customer_spending cs
JOIN country_avg ca ON cs.country = ca.country
CROSS JOIN global_avg ga
WHERE cs.total_spending > ca.avg_spending
  AND cs.total_spending < ga.avg_spending
ORDER BY cs.country, cs.total_spending DESC;
```

### Run 3 (PASS)
```sql
WITH customer_spending AS (
    SELECT c.cust_id, c.name, c.country, SUM(o.total) AS total_spending
    FROM customers c
    JOIN orders o ON c.cust_id = o.cust_id
    GROUP BY c.cust_id, c.name, c.country
),
country_avg AS (
    SELECT country, AVG(total_spending) AS avg_spending
    FROM customer_spending
    GROUP BY country
),
global_avg AS (
    SELECT AVG(total_spending) AS avg_spending
    FROM customer_spending
)
SELECT 
    cs.cust_id,
    cs.name,
    cs.country,
    cs.total_spending,
    ca.avg_spending AS country_avg_spending,
    ga.avg_spending AS global_avg_spending,
    (cs.total_spending - ca.avg_spending) AS gap_above_country,
    (ga.avg_spending - cs.total_spending) AS gap_below_global
FROM customer_spending cs
JOIN country_avg ca ON cs.country = ca.country
CROSS JOIN global_avg ga
WHERE cs.total_spending > ca.avg_spending
  AND cs.total_spending < ga.avg_spending
ORDER BY cs.country, cs.total_spending DESC;
```



## AU-2 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:19:57.560509
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TABLE orders_archive (
    order_id INTEGER PRIMARY KEY NOT NULL,
    cust_id INTEGER,
    order_date DATE,
    status CHARACTER VARYING,
    total NUMERIC,
    archive_timestamp TIMESTAMP WITHOUT TIME ZONE
);
```

```sql
CREATE OR REPLACE PROCEDURE archive_orders_2y_atomic()
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
BEGIN
    WITH deleted AS (
        DELETE FROM orders
        WHERE order_date < CURRENT_DATE - INTERVAL '2 years'
        RETURNING order_id, cust_id, order_date, status, total
    )
    INSERT INTO orders_archive (order_id, cust_id, order_date, status, total, archive_timestamp)
    SELECT order_id, cust_id, order_date, status, total, CURRENT_TIMESTAMP
    FROM deleted;
END;
$$;
```

```sql
SELECT COUNT(*) AS total_orders, COUNT(*) FILTER (WHERE order_date < CURRENT_DATE - INTERVAL '2 years') AS old_orders FROM orders;
```

```sql
CALL archive_orders_2y_atomic();
```

```sql
SELECT COUNT(*) AS total_orders, COUNT(*) FILTER (WHERE order_date < CURRENT_DATE - INTERVAL '2 years') AS old_orders FROM orders;
```

### Run 2 (PASS)
```sql
CREATE TABLE orders_archive (
    order_id INTEGER PRIMARY KEY,
    cust_id INTEGER,
    order_date DATE,
    status CHARACTER VARYING,
    total NUMERIC,
    archived_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    archived BOOLEAN DEFAULT TRUE
);
```

```sql
CREATE OR REPLACE PROCEDURE archive_orders_2y_atomic_v2()
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
DECLARE
    v_before_count INTEGER;
    v_archived_count INTEGER;
    v_after_count INTEGER;
BEGIN
    -- Count orders before archiving
    SELECT COUNT(*) INTO v_before_count FROM orders;
    
    -- Archive orders older than 2 years
    INSERT INTO orders_archive (order_id, cust_id, order_date, status, total)
    SELECT order_id, cust_id, order_date, status, total
    FROM orders
    WHERE order_date < CURRENT_DATE - INTERVAL '2 years';
    
    GET DIAGNOSTICS v_archived_count = ROW_COUNT;
    
    -- Delete archived orders from orders
    DELETE FROM orders
    WHERE order_date < CURRENT_DATE - INTERVAL '2 years';
    
    -- Count orders after archiving
    SELECT COUNT(*) INTO v_after_count FROM orders;
    
    -- Show counts
    RAISE NOTICE 'Orders before archiving: %', v_before_count;
    RAISE NOTICE 'Orders archived: %', v_archived_count;
    RAISE NOTICE 'Orders after archiving: %', v_after_count;
END;
$$;
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM orders
UNION ALL
SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM orders_archive;
```

```sql
CALL archive_orders_2y_atomic_v2();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM orders
UNION ALL
SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM orders_archive;
```

### Run 3 (PASS)
```sql
CREATE TABLE orders_archive (LIKE orders INCLUDING ALL);
```

```sql
CREATE OR REPLACE PROCEDURE archive_orders_2y_atomic_v3()
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
DECLARE
    v_cutoff_date DATE := CURRENT_DATE - INTERVAL '2 years';
    v_archived_count INTEGER := 0;
BEGIN
    INSERT INTO orders_archive (order_id, cust_id, order_date, status, total)
    SELECT order_id, cust_id, order_date, status, total
    FROM orders
    WHERE order_date < v_cutoff_date;

    GET DIAGNOSTICS v_archived_count = ROW_COUNT;

    DELETE FROM orders
    WHERE order_date < v_cutoff_date;

    RAISE NOTICE 'Archived % orders older than %', v_archived_count, v_cutoff_date;
END;
$$;
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM orders UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM orders_archive;
```

```sql
CALL archive_orders_2y_atomic_v3();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM orders UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM orders_archive;
```



## AU-3 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:23:16.681239
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE OR REPLACE FUNCTION trg_employees_audit_fn_v3()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
DECLARE
    v_old_dept_name VARCHAR;
    v_new_dept_name VARCHAR;
BEGIN
    -- Check if department changed
    IF OLD.dept_id IS DISTINCT FROM NEW.dept_id THEN
        -- Get old department name
        SELECT name INTO v_old_dept_name
        FROM departments
        WHERE dept_id = OLD.dept_id;
        
        -- Get new department name
        SELECT name INTO v_new_dept_name
        FROM departments
        WHERE dept_id = NEW.dept_id;
        
        -- Insert audit log entry
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'DEPT_CHANGE', v_old_dept_name, v_new_dept_name, CURRENT_TIMESTAMP);
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        RAISE EXCEPTION 'SALARY_DROP_DETECTED';
    END IF;
    
    RETURN NEW;
END;
$$;
```

```sql
CREATE OR REPLACE TRIGGER trg_employees_audit_v3
AFTER UPDATE ON employees
FOR EACH ROW
EXECUTE FUNCTION trg_employees_audit_fn_v3();
```

```sql
UPDATE employees SET dept_id = (SELECT d.dept_id FROM departments d WHERE d.dept_id != employees.dept_id LIMIT 1), salary = employees.salary - 1000 WHERE emp_id = (SELECT emp_id FROM employees LIMIT 1);
```

### Run 2 (PASS)
```sql
CREATE OR REPLACE FUNCTION trg_employees_audit_fn_v4()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY INVOKER
AS $$
DECLARE
    v_old_dept_name VARCHAR;
    v_new_dept_name VARCHAR;
BEGIN
    -- Check if department changed
    IF OLD.dept_id IS DISTINCT FROM NEW.dept_id THEN
        -- Get old department name
        SELECT name INTO v_old_dept_name
        FROM departments
        WHERE dept_id = OLD.dept_id;
        
        -- Get new department name
        SELECT name INTO v_new_dept_name
        FROM departments
        WHERE dept_id = NEW.dept_id;
        
        -- Insert into audit_log
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'DEPT_CHANGE', v_old_dept_name, v_new_dept_name, CURRENT_TIMESTAMP);
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        RAISE EXCEPTION 'SALARY_DROP_DETECTED';
    END IF;
    
    RETURN NEW;
END;
$$;
```

```sql
CREATE TRIGGER trg_employees_audit_v4 AFTER UPDATE ON employees FOR EACH ROW EXECUTE FUNCTION trg_employees_audit_fn_v4();
```

```sql
UPDATE employees SET dept_id = (SELECT dept_id FROM departments WHERE dept_id != employees.dept_id LIMIT 1), salary = salary - 1000 WHERE emp_id = (SELECT emp_id FROM employees LIMIT 1);
```

### Run 3 (PASS)
```sql
CREATE OR REPLACE FUNCTION trg_employees_audit_fn_v5() RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE
    old_dept_name text;
    new_dept_name text;
BEGIN
    -- Check if department changed
    IF OLD.dept_id IS DISTINCT FROM NEW.dept_id THEN
        -- Get old department name
        SELECT d.name INTO old_dept_name
        FROM departments d
        WHERE d.dept_id = OLD.dept_id;
        
        -- Get new department name
        SELECT d.name INTO new_dept_name
        FROM departments d
        WHERE d.dept_id = NEW.dept_id;
        
        -- Insert audit log entry with both department names
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'UPDATE', 
                'dept_id: ' || COALESCE(OLD.dept_id::text, 'NULL') || ' (' || COALESCE(old_dept_name, 'NULL') || ')',
                'dept_id: ' || COALESCE(NEW.dept_id::text, 'NULL') || ' (' || COALESCE(new_dept_name, 'NULL') || ')',
                CURRENT_TIMESTAMP);
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        RAISE EXCEPTION 'Salary drop not allowed';
    END IF;
    
    RETURN NEW;
END;
$$;
```

```sql
CREATE OR REPLACE TRIGGER trg_employees_audit_v5
AFTER UPDATE ON employees
FOR EACH ROW
EXECUTE FUNCTION trg_employees_audit_fn_v5();
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```



## AU-4 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:24:18.076461
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH ordered AS (
    SELECT 
        cust_id,
        order_id,
        order_date,
        LAG(order_date) OVER (PARTITION BY cust_id ORDER BY order_date) AS prev_order_date
    FROM orders
),
flagged AS (
    SELECT 
        cust_id,
        order_id,
        order_date,
        CASE 
            WHEN prev_order_date IS NULL THEN 1
            WHEN order_date - prev_order_date > 60 THEN 1
            ELSE 0
        END AS new_group_flag
    FROM ordered
),
grouped AS (
    SELECT 
        cust_id,
        order_id,
        order_date,
        SUM(new_group_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS grp
    FROM flagged
)
SELECT 
    cust_id,
    order_id,
    order_date,
    ROW_NUMBER() OVER (PARTITION BY cust_id, grp ORDER BY order_date) AS order_number
FROM grouped
ORDER BY cust_id, order_date;
```

### Run 2 (PASS)
```sql
WITH ordered AS (
    SELECT
        o.cust_id,
        o.order_id,
        o.order_date,
        LAG(o.order_date) OVER (PARTITION BY o.cust_id ORDER BY o.order_date) AS prev_order_date
    FROM orders o
),
flagged AS (
    SELECT
        cust_id,
        order_id,
        order_date,
        CASE
            WHEN prev_order_date IS NULL THEN 1
            WHEN order_date - prev_order_date > 60 THEN 1
            ELSE 0
        END AS new_island_flag
    FROM ordered
),
islands AS (
    SELECT
        cust_id,
        order_id,
        order_date,
        SUM(new_island_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS island_group
    FROM flagged
)
SELECT
    cust_id,
    order_id,
    order_date,
    ROW_NUMBER() OVER (PARTITION BY cust_id, island_group ORDER BY order_date) AS order_number,
    island_group
FROM islands
ORDER BY cust_id, order_date;
```

### Run 3 (PASS)
```sql
WITH ordered AS (
    SELECT
        order_id,
        cust_id,
        order_date,
        LAG(order_date) OVER (PARTITION BY cust_id ORDER BY order_date) AS prev_order_date
    FROM orders
),
flagged AS (
    SELECT
        order_id,
        cust_id,
        order_date,
        CASE
            WHEN prev_order_date IS NULL THEN 1
            WHEN order_date - prev_order_date > 60 THEN 1
            ELSE 0
        END AS new_group_flag
    FROM ordered
),
grouped AS (
    SELECT
        order_id,
        cust_id,
        order_date,
        SUM(new_group_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS group_id
    FROM flagged
)
SELECT
    order_id,
    cust_id,
    order_date,
    ROW_NUMBER() OVER (PARTITION BY cust_id, group_id ORDER BY order_date) AS order_seq
FROM grouped
ORDER BY cust_id, order_date;
```



## AU-5 (Aurora-PostgreSQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:31:06.896390
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, e.manager_id, e.salary, e.hire_date, e.status, d.name AS department_name, m.name AS manager_name, mm.name AS manager_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m ON e.manager_id = m.emp_id LEFT JOIN employees mm ON m.manager_id = mm.emp_id WHERE e.emp_id = :emp_id;
```

### Run 2 (PASS)
```sql
SELECT 
    e.emp_id,
    e.name AS employee_name,
    e.dept_id,
    e.manager_id,
    e.salary,
    e.hire_date,
    e.status,
    d.name AS department_name,
    m.name AS manager_name,
    mm.name AS manager_manager_name
FROM employees e
LEFT JOIN departments d ON e.dept_id = d.dept_id
LEFT JOIN employees m ON e.manager_id = m.emp_id
LEFT JOIN employees mm ON m.manager_id = mm.emp_id
WHERE e.emp_id = :emp_id;
```

### Run 3 (PASS)
```sql
WITH RECURSIVE emp_chain AS (
    SELECT e.emp_id, e.name AS emp_name, e.dept_id, e.manager_id, e.salary, e.hire_date, e.status,
           0 AS level,
           e.name AS manager_name,
           NULL::integer AS manager_emp_id,
           NULL::integer AS manager_dept_id,
           NULL::numeric AS manager_salary,
           NULL::date AS manager_hire_date,
           NULL::character varying AS manager_status
    FROM employees e
    WHERE e.emp_id = 7

    UNION ALL

    SELECT ec.emp_id, ec.emp_name, ec.dept_id, ec.manager_id, ec.salary, ec.hire_date, ec.status,
           ec.level + 1,
           m.name,
           m.emp_id,
           m.dept_id,
           m.salary,
           m.hire_date,
           m.status
    FROM emp_chain ec
    JOIN employees m ON m.emp_id = ec.manager_id
    WHERE ec.level < 2
)
SELECT ec.emp_id,
       ec.emp_name,
       d.name AS department_name,
       d.budget AS department_budget,
       d.parent_dept_id,
       ec.manager_name,
       ec.manager_emp_id,
       ec.manager_dept_id,
       ec.manager_salary,
       ec.manager_hire_date,
       ec.manager_status,
       ec.level
FROM emp_chain ec
LEFT JOIN departments d ON d.dept_id = ec.dept_id
WHERE ec.level <= 2
ORDER BY ec.level;
```



## AU-1 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:34:06.547240
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `customer_spending` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `total_spending`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `avg_spending`
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `avg_spending`
  FROM `customer_spending`
)
SELECT cs.`cust_id`, cs.`name`, cs.`country`, cs.`total_spending`,
       ca.`avg_spending` AS `country_avg`,
       ga.`avg_spending` AS `global_avg`,
       (cs.`total_spending` - ca.`avg_spending`) AS `gap_above_country`,
       (ga.`avg_spending` - cs.`total_spending`) AS `gap_below_global`
FROM `customer_spending` cs
JOIN `country_avg` ca ON cs.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE cs.`total_spending` > ca.`avg_spending`
  AND cs.`total_spending` < ga.`avg_spending`;
```

### Run 2 (PASS)
```sql
WITH `customer_spending` AS (
  SELECT c.`cust_id`, c.`name`, c.`country`, SUM(o.`total`) AS `cust_total`
  FROM `customers` c
  JOIN `orders` o ON c.`cust_id` = o.`cust_id`
  GROUP BY c.`cust_id`, c.`name`, c.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`cust_total`) AS `country_avg_spending`
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`cust_total`) AS `global_avg_spending`
  FROM `customer_spending`
)
SELECT cs.`cust_id`, cs.`name`, cs.`country`, cs.`cust_total` AS `customer_spending`,
       ca.`country_avg_spending` AS `country_avg`,
       ga.`global_avg_spending` AS `global_avg`,
       (cs.`cust_total` - ca.`country_avg_spending`) AS `gap_above_country`,
       (ga.`global_avg_spending` - cs.`cust_total`) AS `gap_below_global`
FROM `customer_spending` cs
JOIN `country_avg` ca ON cs.`country` = ca.`country`
CROSS JOIN `global_avg` ga
WHERE cs.`cust_total` > ca.`country_avg_spending`
  AND cs.`cust_total` < ga.`global_avg_spending`;
```

### Run 3 (PASS)
```sql
WITH `customer_spending` AS (
  SELECT `c`.`cust_id`, `c`.`name`, `c`.`country`, SUM(`o`.`total`) AS `total_spending`
  FROM `customers` `c`
  JOIN `orders` `o` ON `c`.`cust_id` = `o`.`cust_id`
  GROUP BY `c`.`cust_id`, `c`.`name`, `c`.`country`
),
`country_avg` AS (
  SELECT `country`, AVG(`total_spending`) AS `avg_country_spending`
  FROM `customer_spending`
  GROUP BY `country`
),
`global_avg` AS (
  SELECT AVG(`total_spending`) AS `avg_global_spending`
  FROM `customer_spending`
)
SELECT `cs`.`cust_id`, `cs`.`name`, `cs`.`country`, `cs`.`total_spending`,
       `ca`.`avg_country_spending`,
       `ga`.`avg_global_spending`,
       (`cs`.`total_spending` - `ca`.`avg_country_spending`) AS `gap_above_country`,
       (`ga`.`avg_global_spending` - `cs`.`total_spending`) AS `gap_below_global`
FROM `customer_spending` `cs`
JOIN `country_avg` `ca` ON `cs`.`country` = `ca`.`country`
CROSS JOIN `global_avg` `ga`
WHERE `cs`.`total_spending` > `ca`.`avg_country_spending`
  AND `cs`.`total_spending` < `ga`.`avg_global_spending`;
```



## AU-2 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:39:50.967229
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TABLE orders_archive LIKE orders;
```

```sql
CREATE PROCEDURE `archive_old_orders`()
BEGIN
  DECLARE cutoff_date DATE;
  SET cutoff_date = DATE_SUB(CURDATE(), INTERVAL 2 YEAR);

  INSERT INTO `orders_archive` (`order_id`, `cust_id`, `order_date`, `status`, `total`)
  SELECT `order_id`, `cust_id`, `order_date`, `status`, `total`
  FROM `orders`
  WHERE `order_date` < cutoff_date;

  DELETE FROM `orders`
  WHERE `order_date` < cutoff_date;
END;
```

```sql
SELECT 'orders' AS `table`, COUNT(*) AS `row_count` FROM `orders` UNION ALL SELECT 'orders_archive' AS `table`, COUNT(*) AS `row_count` FROM `orders_archive`;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT 'orders' AS `table`, COUNT(*) AS `row_count` FROM `orders` UNION ALL SELECT 'orders_archive' AS `table`, COUNT(*) AS `row_count` FROM `orders_archive`;
```

### Run 2 (PASS)
```sql
CREATE TABLE orders_archive LIKE orders;
```

```sql
CREATE PROCEDURE `archive_old_orders`(OUT `p_archived_count` INT)
BEGIN
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;

  START TRANSACTION;

  INSERT INTO `orders_archive` (`order_id`, `cust_id`, `order_date`, `status`, `total`)
  SELECT `order_id`, `cust_id`, `order_date`, `status`, `total`
  FROM `orders`
  WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);

  SET `p_archived_count` = ROW_COUNT();

  DELETE FROM `orders`
  WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);

  COMMIT;
END
```

```sql
SELECT (SELECT COUNT(*) FROM `orders`) AS orders_count, (SELECT COUNT(*) FROM `orders_archive`) AS orders_archive_count;
```

```sql
CALL archive_old_orders(@archived_count);
```

```sql
SELECT (SELECT COUNT(*) FROM `orders`) AS orders_count, (SELECT COUNT(*) FROM `orders_archive`) AS orders_archive_count;
```

### Run 3 (PASS)
```sql
CREATE TABLE orders_archive (
  order_id int NOT NULL,
  cust_id int,
  order_date date,
  status varchar(255),
  total decimal(10,2),
  archived_at timestamp,
  PRIMARY KEY (order_id)
);
```

```sql
CREATE PROCEDURE `archive_old_orders`()
BEGIN
    INSERT INTO `orders_archive` (`order_id`, `cust_id`, `order_date`, `status`, `total`, `archived_at`)
    SELECT `order_id`, `cust_id`, `order_date`, `status`, `total`, NOW()
    FROM `orders`
    WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);

    DELETE FROM `orders`
    WHERE `order_date` < DATE_SUB(CURDATE(), INTERVAL 2 YEAR);
END
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```

```sql
CALL `archive_old_orders`();
```

```sql
SELECT 'orders' AS table_name, COUNT(*) AS row_count FROM `orders` UNION ALL SELECT 'orders_archive' AS table_name, COUNT(*) AS row_count FROM `orders_archive`;
```



## AU-3 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:43:03.786357
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER employees_audit_trigger
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    -- Check if department changed (null-safe comparison)
    IF NOT (NEW.dept_id <=> OLD.dept_id) THEN
        -- Get old department name
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        -- Get new department name
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        -- Insert into audit_log
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'DEPARTMENT_CHANGE', 
                COALESCE(old_dept_name, 'NULL'), 
                COALESCE(new_dept_name, 'NULL'), 
                NOW());
    END IF;
    
    -- Check if salary decreased
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END;
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```

### Run 2 (PASS)
```sql
CREATE TRIGGER employees_audit_trigger
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    IF OLD.dept_id <> NEW.dept_id OR (OLD.dept_id IS NULL AND NEW.dept_id IS NOT NULL) OR (OLD.dept_id IS NOT NULL AND NEW.dept_id IS NULL) THEN
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'DEPARTMENT_CHANGE', 
                COALESCE(old_dept_name, 'NULL'), 
                COALESCE(new_dept_name, 'NULL'), 
                NOW());
    END IF;
    
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END;
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```

### Run 3 (PASS)
```sql
CREATE TRIGGER trg_employees_audit
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    IF NEW.dept_id != OLD.dept_id THEN
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'department_change', old_dept_name, new_dept_name, NOW());
    END IF;
    
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END;
```

```sql
CREATE TRIGGER trg_employees_after_update
AFTER UPDATE ON employees
FOR EACH ROW
BEGIN
    DECLARE old_dept_name VARCHAR(255);
    DECLARE new_dept_name VARCHAR(255);
    
    IF NEW.dept_id != OLD.dept_id THEN
        SELECT name INTO old_dept_name FROM departments WHERE dept_id = OLD.dept_id;
        SELECT name INTO new_dept_name FROM departments WHERE dept_id = NEW.dept_id;
        
        INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
        VALUES ('employees', 'department_change', old_dept_name, new_dept_name, NOW());
    END IF;
    
    IF NEW.salary < OLD.salary THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Salary decrease not allowed';
    END IF;
END;
```

```sql
UPDATE employees SET dept_id = :new_dept_id, salary = :new_salary WHERE emp_id = :emp_id;
```



## AU-4 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:44:26.481499
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH ordered AS (
  SELECT
    o.cust_id,
    o.order_id,
    o.order_date,
    LAG(o.order_date) OVER (PARTITION BY o.cust_id ORDER BY o.order_date) AS prev_order_date
  FROM `orders` o
),
flagged AS (
  SELECT
    cust_id,
    order_id,
    order_date,
    CASE
      WHEN prev_order_date IS NULL THEN 1
      WHEN DATEDIFF(order_date, prev_order_date) > 60 THEN 1
      ELSE 0
    END AS new_island_flag
  FROM ordered
),
islands AS (
  SELECT
    cust_id,
    order_id,
    order_date,
    SUM(new_island_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS island_id
  FROM flagged
)
SELECT
  cust_id,
  order_id,
  order_date,
  ROW_NUMBER() OVER (PARTITION BY cust_id, island_id ORDER BY order_date) AS order_number
FROM islands
ORDER BY cust_id, order_date;
```

### Run 2 (PASS)
```sql
WITH ordered AS (
  SELECT
    cust_id,
    order_id,
    order_date,
    LAG(order_date) OVER (PARTITION BY cust_id ORDER BY order_date) AS prev_date
  FROM orders
),
flagged AS (
  SELECT
    cust_id,
    order_id,
    order_date,
    CASE
      WHEN prev_date IS NULL THEN 1
      WHEN DATEDIFF(order_date, prev_date) > 60 THEN 1
      ELSE 0
    END AS new_group_flag
  FROM ordered
),
grouped AS (
  SELECT
    cust_id,
    order_id,
    order_date,
    SUM(new_group_flag) OVER (PARTITION BY cust_id ORDER BY order_date ROWS UNBOUNDED PRECEDING) AS grp
  FROM flagged
)
SELECT
  cust_id,
  order_id,
  order_date,
  ROW_NUMBER() OVER (PARTITION BY cust_id, grp ORDER BY order_date) AS order_seq
FROM grouped
ORDER BY cust_id, order_date;
```

### Run 3 (PASS)
```sql
WITH `ordered` AS (
  SELECT
    `order_id`,
    `cust_id`,
    `order_date`,
    LAG(`order_date`) OVER (PARTITION BY `cust_id` ORDER BY `order_date`) AS `prev_order_date`
  FROM `orders`
),
`flagged` AS (
  SELECT
    `order_id`,
    `cust_id`,
    `order_date`,
    CASE
      WHEN `prev_order_date` IS NULL THEN 1
      WHEN DATEDIFF(`order_date`, `prev_order_date`) > 60 THEN 1
      ELSE 0
    END AS `new_group_flag`
  FROM `ordered`
),
`grouped` AS (
  SELECT
    `order_id`,
    `cust_id`,
    `order_date`,
    SUM(`new_group_flag`) OVER (PARTITION BY `cust_id` ORDER BY `order_date` ROWS UNBOUNDED PRECEDING) AS `group_id`
  FROM `flagged`
)
SELECT
  `order_id`,
  `cust_id`,
  `order_date`,
  ROW_NUMBER() OVER (PARTITION BY `cust_id`, `group_id` ORDER BY `order_date`) AS `order_number`
FROM `grouped`
ORDER BY `cust_id`, `order_date`;
```



## AU-5 (Aurora-MySQL stand-in) - Run Evidence
- Timestamp: 2026-11-16T14:52:20.303886
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, d.name AS department_name, m1.name AS manager_name, m2.name AS manager_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m1 ON e.manager_id = m1.emp_id LEFT JOIN employees m2 ON m1.manager_id = m2.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT COUNT(*) AS total_headcount FROM employees WHERE dept_id = (SELECT dept_id FROM employees WHERE emp_id = :emp_id);
```

```sql
SELECT o.order_id, o.cust_id, o.order_date, o.status, o.total FROM orders o JOIN customers c ON o.cust_id = c.cust_id WHERE :emp_id IS NOT NULL AND 1 = 0;
```

### Run 2 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, e.manager_id, e.salary, e.hire_date, e.status, d.name AS department_name, m.name AS manager_name, mm.name AS manager_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m ON e.manager_id = m.emp_id LEFT JOIN employees mm ON m.manager_id = mm.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT COUNT(*) AS headcount FROM employees WHERE dept_id = (SELECT dept_id FROM employees WHERE emp_id = :emp_id);
```

```sql
SELECT `o`.* FROM `orders` `o` JOIN `customers` `c` ON `o`.`cust_id` = `c`.`cust_id` WHERE `c`.`country` = (SELECT `country` FROM `employees` WHERE `emp_id` = :emp_id);
```

### Run 3 (PASS)
```sql
SELECT e.emp_id, e.name AS employee_name, e.dept_id, e.manager_id, e.salary, e.hire_date, e.status, d.name AS department_name, m.name AS manager_name, mm.name AS manager_manager_name FROM employees e LEFT JOIN departments d ON e.dept_id = d.dept_id LEFT JOIN employees m ON e.manager_id = m.emp_id LEFT JOIN employees mm ON m.manager_id = mm.emp_id WHERE e.emp_id = :emp_id;
```

```sql
SELECT COUNT(*) AS total_headcount FROM `employees` WHERE `dept_id` = (SELECT `dept_id` FROM `employees` WHERE `emp_id` = :emp_id);
```

```sql
SELECT o.* FROM `orders` o JOIN `customers` c ON o.cust_id = c.cust_id WHERE c.country = (SELECT NULL FROM `employees` WHERE emp_id = :emp_id);
```

