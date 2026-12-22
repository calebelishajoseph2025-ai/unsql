# MySQL Review Log: Generated Queries

| Case ID | Verdict | One-line Note |
|---|---|---|

---


## MY-1 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:00:02.528658
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `sale_counts` AS (
  SELECT `p`.`prod_id`, `p`.`name`, `p`.`category`, COUNT(`oi`.`prod_id`) AS `sale_count`
  FROM `products` `p`
  LEFT JOIN `order_items` `oi` ON `p`.`prod_id` = `oi`.`prod_id`
  GROUP BY `p`.`prod_id`, `p`.`name`, `p`.`category`
),
`max_sale` AS (
  SELECT MAX(`sale_count`) AS `max_count` FROM `sale_counts`
)
SELECT `prod_id`, `name`, `category`, `sale_count`, 'never_sold' AS `category_group`
FROM `sale_counts`
WHERE `sale_count` = 0
UNION ALL
SELECT `prod_id`, `name`, `category`, `sale_count`, 'sold_once' AS `category_group`
FROM `sale_counts`
WHERE `sale_count` = 1
UNION ALL
SELECT `sc`.`prod_id`, `sc`.`name`, `sc`.`category`, `sc`.`sale_count`, 'top_seller' AS `category_group`
FROM `sale_counts` `sc`
JOIN `max_sale` `ms` ON `sc`.`sale_count` = `ms`.`max_count`
WHERE `sc`.`sale_count` > 0;
```


## MY-2 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:01:41.423699
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
ALTER TABLE customers ADD COLUMN is_high_value BOOLEAN DEFAULT FALSE;
```
```sql
CREATE PROCEDURE flag_high_value_customers()
BEGIN
    DECLARE done INT DEFAULT FALSE;
    DECLARE v_cust_id INT;
    DECLARE v_country VARCHAR(255);
    DECLARE v_customer_total DECIMAL(15,2);
    DECLARE v_country_avg DECIMAL(15,2);
    
    DECLARE cur CURSOR FOR SELECT cust_id, country FROM customers;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET done = TRUE;
    
    OPEN cur;
    read_loop: LOOP
        FETCH cur INTO v_cust_id, v_country;
        IF done THEN
            LEAVE read_loop;
        END IF;
        
        SELECT COALESCE(SUM(total), 0) INTO v_customer_total
        FROM orders WHERE cust_id = v_cust_id;
        
        SELECT COALESCE(AVG(cust_total), 0) INTO v_country_avg
        FROM (
            SELECT c.cust_id, COALESCE(SUM(o.total), 0) AS cust_total
            FROM customers c
            LEFT JOIN orders o ON c.cust_id = o.cust_id
            WHERE c.country = v_country
            GROUP BY c.cust_id
        ) AS country_totals;
        
        IF v_customer_total > v_country_avg THEN
            UPDATE customers SET is_high_value = 1 WHERE cust_id = v_cust_id;
        ELSE
            UPDATE customers SET is_high_value = 0 WHERE cust_id = v_cust_id;
        END IF;
    END LOOP;
    CLOSE cur;
END
```
```sql
CALL flag_high_value_customers();
```
```sql
SELECT `cust_id`, `name`, `country`, `is_high_value` FROM `customers` WHERE `is_high_value` = 1;
```


## MY-3 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:02:44.760737
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Product not found'; ELSEIF v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END
```
```sql
INSERT INTO order_items (item_id, order_id, prod_id, qty, unit_price) VALUES (:item_id, :order_id, :prod_id, :qty, :unit_price);
```


## MY-4 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:03:50.807406
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH RECURSIVE months AS (
  SELECT DATE_FORMAT(DATE_SUB((SELECT MAX(order_date) FROM orders), INTERVAL 11 MONTH), '%Y-%m-01') AS month_start
  UNION ALL
  SELECT DATE_ADD(month_start, INTERVAL 1 MONTH)
  FROM months
  WHERE month_start < DATE_FORMAT((SELECT MAX(order_date) FROM orders), '%Y-%m-01')
),
monthly_rev AS (
  SELECT DATE_FORMAT(order_date, '%Y-%m-01') AS month_start, SUM(total) AS monthly_revenue
  FROM orders
  WHERE order_date >= DATE_SUB((SELECT MAX(order_date) FROM orders), INTERVAL 11 MONTH)
  GROUP BY DATE_FORMAT(order_date, '%Y-%m-01')
),
base AS (
  SELECT 
    m.month_start,
    COALESCE(mr.monthly_revenue, 0) AS monthly_revenue
  FROM months m
  LEFT JOIN monthly_rev mr ON m.month_start = mr.month_start
)
SELECT 
  month_start,
  monthly_revenue,
  SUM(monthly_revenue) OVER (ORDER BY month_start ROWS UNBOUNDED PRECEDING) AS running_total,
  CASE 
    WHEN LAG(monthly_revenue) OVER (ORDER BY month_start) = 0 THEN NULL
    WHEN LAG(monthly_revenue) OVER (ORDER BY month_start) IS NULL THEN NULL
    ELSE ROUND((monthly_revenue - LAG(monthly_revenue) OVER (ORDER BY month_start)) / LAG(monthly_revenue) OVER (ORDER BY month_start) * 100, 2)
  END AS pct_change_from_prev_month
FROM base
ORDER BY month_start;
```


## MY-5 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:04:17.578171
- Verdict: PASS (1/1 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH domain_counts AS (
  SELECT 
    SUBSTRING_INDEX(email, '@', -1) AS domain,
    COUNT(*) AS customer_count
  FROM customers
  WHERE email IS NOT NULL AND email LIKE '%@%'
  GROUP BY SUBSTRING_INDEX(email, '@', -1)
  HAVING COUNT(*) > 1
),
ranked_customers AS (
  SELECT 
    c.cust_id,
    c.name,
    c.email,
    c.created_at,
    SUBSTRING_INDEX(c.email, '@', -1) AS domain,
    ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(c.email, '@', -1) ORDER BY c.created_at, c.cust_id) AS rn
  FROM customers c
  WHERE c.email IS NOT NULL AND c.email LIKE '%@%'
)
SELECT 
  dc.domain,
  dc.customer_count,
  rc.cust_id,
  rc.name,
  rc.email,
  rc.created_at
FROM domain_counts dc
JOIN ranked_customers rc ON rc.domain = dc.domain
WHERE rc.rn = 1
ORDER BY dc.domain;
```


## MY-1 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:06:30.209557
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH `product_sales` AS (
    SELECT 
        `oi`.`prod_id`,
        COUNT(*) AS `sales_count`,
        SUM(`oi`.`qty`) AS `total_qty_sold`
    FROM `order_items` `oi`
    GROUP BY `oi`.`prod_id`
),
`classified_products` AS (
    SELECT 
        `p`.`prod_id`,
        `p`.`name`,
        `p`.`category`,
        COALESCE(`ps`.`sales_count`, 0) AS `sales_count`,
        COALESCE(`ps`.`total_qty_sold`, 0) AS `total_qty_sold`,
        CASE 
            WHEN `ps`.`sales_count` IS NULL THEN 'never_sold'
            WHEN `ps`.`sales_count` = 1 THEN 'sold_once'
            ELSE 'sold_multiple'
        END AS `classification`
    FROM `products` `p`
    LEFT JOIN `product_sales` `ps` ON `p`.`prod_id` = `ps`.`prod_id`
),
`max_qty` AS (
    SELECT MAX(`total_qty_sold`) AS `max_total_qty`
    FROM `classified_products`
    WHERE `classification` = 'sold_multiple'
)
SELECT 
    `cp`.`prod_id`,
    `cp`.`name`,
    `cp`.`category`,
    `cp`.`sales_count`,
    `cp`.`total_qty_sold`,
    CASE 
        WHEN `cp`.`classification` = 'never_sold' THEN 'never_sold'
        WHEN `cp`.`classification` = 'sold_once' THEN 'sold_once'
        WHEN `cp`.`total_qty_sold` = `mq`.`max_total_qty` THEN 'most_sold'
        ELSE 'other'
    END AS `product_category`
FROM `classified_products` `cp`
CROSS JOIN `max_qty` `mq`
WHERE `cp`.`classification` = 'never_sold'
   OR `cp`.`classification` = 'sold_once'
   OR (`cp`.`classification` = 'sold_multiple' AND `cp`.`total_qty_sold` = `mq`.`max_total_qty`)
ORDER BY 
    CASE `cp`.`classification` 
        WHEN 'never_sold' THEN 1
        WHEN 'sold_once' THEN 2
        WHEN 'sold_multiple' THEN 3
    END,
    `cp`.`prod_id`;
```
### Run 2 (PASS)
```sql
WITH sales AS (
  SELECT p.prod_id, p.name, COUNT(oi.item_id) AS sales_count
  FROM products p
  LEFT JOIN order_items oi ON p.prod_id = oi.prod_id
  GROUP BY p.prod_id, p.name
),
max_sales AS (
  SELECT MAX(sales_count) AS max_count FROM sales
)
SELECT s.prod_id, s.name, s.sales_count,
  CASE
    WHEN s.sales_count = 0 THEN 'never sold'
    WHEN s.sales_count = 1 THEN 'sold once'
    ELSE 'sold multiple times'
  END AS classification,
  CASE WHEN s.sales_count = m.max_count AND s.sales_count > 0 THEN 1 ELSE 0 END AS is_top_seller
FROM sales s
CROSS JOIN max_sales m
ORDER BY s.sales_count DESC, s.prod_id;
```
### Run 3 (PASS)
```sql
WITH `product_sales` AS (
  SELECT p.`prod_id`, p.`name`, COUNT(oi.`item_id`) AS `sale_count`
  FROM `products` p
  LEFT JOIN `order_items` oi ON p.`prod_id` = oi.`prod_id`
  GROUP BY p.`prod_id`, p.`name`
)
SELECT `name` AS `product_name`, `sale_count`, 'never_sold' AS `category`
FROM `product_sales`
WHERE `sale_count` = 0
UNION ALL
SELECT `name`, `sale_count`, 'sold_once'
FROM `product_sales`
WHERE `sale_count` = 1
UNION ALL
SELECT `name`, `sale_count`, 'top_seller'
FROM `product_sales`
WHERE `sale_count` = (SELECT MAX(`sale_count`) FROM `product_sales`);
```


## MY-2 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:09:52.519718
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
ALTER TABLE customers ADD COLUMN is_high_value BOOLEAN DEFAULT FALSE;
```
```sql
CREATE PROCEDURE `flag_high_value_customers`()
BEGIN
    DECLARE v_done INT DEFAULT 0;
    DECLARE v_cust_id INT;
    DECLARE v_country VARCHAR(255);
    DECLARE v_customer_total DECIMAL(15,2);
    DECLARE v_country_avg DECIMAL(15,2);
    
    DECLARE cur_customers CURSOR FOR 
        SELECT c.`cust_id`, c.`country`
        FROM `customers` c;
    
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;
    
    OPEN cur_customers;
    
    customer_loop: LOOP
        FETCH cur_customers INTO v_cust_id, v_country;
        IF v_done THEN
            LEAVE customer_loop;
        END IF;
        
        SELECT COALESCE(SUM(o.`total`), 0)
        INTO v_customer_total
        FROM `orders` o
        WHERE o.`cust_id` = v_cust_id;
        
        SELECT COALESCE(AVG(cust_totals.total_sum), 0)
        INTO v_country_avg
        FROM (
            SELECT COALESCE(SUM(o2.`total`), 0) AS total_sum
            FROM `orders` o2
            JOIN `customers` c2 ON o2.`cust_id` = c2.`cust_id`
            WHERE c2.`country` = v_country
            GROUP BY c2.`cust_id`
        ) AS cust_totals;
        
        IF v_customer_total > v_country_avg THEN
            UPDATE `customers`
            SET `is_high_value` = 1
            WHERE `cust_id` = v_cust_id;
        END IF;
    END LOOP;
    
    CLOSE cur_customers;
END;
```
```sql
CALL `flag_high_value_customers`();
```
```sql
SELECT `cust_id`, `name`, `email`, `country`, `created_at`, `is_high_value` FROM `customers` WHERE `is_high_value` = 1;
```
### Run 2 (PASS)
```sql
ALTER TABLE `customers` ADD COLUMN `is_high_value` TINYINT(1) NOT NULL DEFAULT 0;
```
```sql
CREATE PROCEDURE `flag_high_value_customers`()
BEGIN
    DECLARE v_done INT DEFAULT 0;
    DECLARE v_cust_id INT;
    DECLARE v_country VARCHAR(255);
    DECLARE v_cust_total DECIMAL(15,2);
    DECLARE v_country_avg DECIMAL(15,2);
    
    DECLARE cur_customers CURSOR FOR 
        SELECT cust_id, country FROM customers;
    
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;
    
    OPEN cur_customers;
    
    customer_loop: LOOP
        FETCH cur_customers INTO v_cust_id, v_country;
        IF v_done THEN
            LEAVE customer_loop;
        END IF;
        
        SELECT COALESCE(SUM(total), 0) INTO v_cust_total
        FROM orders
        WHERE cust_id = v_cust_id;
        
        SELECT COALESCE(AVG(cust_total), 0) INTO v_country_avg
        FROM (
            SELECT COALESCE(SUM(o.total), 0) AS cust_total
            FROM orders o
            JOIN customers c ON o.cust_id = c.cust_id
            WHERE c.country = v_country
            GROUP BY c.cust_id
        ) AS country_totals;
        
        IF v_cust_total > v_country_avg THEN
            UPDATE customers SET is_high_value = 1 WHERE cust_id = v_cust_id;
        END IF;
    END LOOP;
    
    CLOSE cur_customers;
END
```
```sql
CALL `flag_high_value_customers`();
```
```sql
SELECT cust_id, name, email, country, created_at, is_high_value FROM customers WHERE is_high_value = 1 ORDER BY cust_id;
```
### Run 3 (PASS)
```sql
ALTER TABLE customers ADD COLUMN is_high_value BOOLEAN DEFAULT FALSE;
```
```sql
CREATE PROCEDURE flag_high_value_customers()
BEGIN
    DECLARE v_done INT DEFAULT 0;
    DECLARE v_cust_id INT;
    DECLARE v_country VARCHAR(255);
    DECLARE v_cust_total DECIMAL(15,2);
    DECLARE v_country_avg DECIMAL(15,2);
    
    DECLARE cur_customers CURSOR FOR 
        SELECT cust_id, country FROM customers;
    
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;
    
    OPEN cur_customers;
    
    customer_loop: LOOP
        FETCH cur_customers INTO v_cust_id, v_country;
        IF v_done THEN
            LEAVE customer_loop;
        END IF;
        
        SELECT COALESCE(SUM(total), 0) INTO v_cust_total
        FROM orders
        WHERE cust_id = v_cust_id;
        
        SELECT COALESCE(AVG(cust_total), 0) INTO v_country_avg
        FROM (
            SELECT COALESCE(SUM(o.total), 0) AS cust_total
            FROM orders o
            JOIN customers c ON o.cust_id = c.cust_id
            WHERE (c.country = v_country OR (c.country IS NULL AND v_country IS NULL))
            GROUP BY c.cust_id
        ) AS country_totals;
        
        IF v_cust_total > v_country_avg THEN
            UPDATE customers SET is_high_value = 1 WHERE cust_id = v_cust_id;
        END IF;
    END LOOP;
    
    CLOSE cur_customers;
END
```
```sql
CALL flag_high_value_customers();
```
```sql
SELECT cust_id, name, country, is_high_value AS flag FROM customers WHERE is_high_value = 1;
```


## MY-3 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:10:53.640182
- Verdict: FAIL (1/2 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Product not found'; ELSEIF v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END
```
```sql
INSERT INTO order_items (item_id, order_id, prod_id, qty, unit_price) VALUES (:item_id, :order_id, :prod_id, :qty, :unit_price);
```
### Run 2 (FAIL)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Product not found'; ELSEIF v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = CONCAT('Insufficient stock for product ', NEW.prod_id, ': available ', v_stock, ', requested ', NEW.qty); ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END;
```


## MY-4 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:15:25.117520
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH RECURSIVE `params` AS (
  SELECT DATE_FORMAT(MAX(`order_date`), '%Y-%m-01') AS `max_month_start` FROM `orders`
),
`months` AS (
  SELECT `max_month_start` AS `month_start`, 0 AS `lvl` FROM `params`
  UNION ALL
  SELECT DATE_SUB(`month_start`, INTERVAL 1 MONTH), `lvl` + 1
  FROM `months`
  WHERE `lvl` < 11
),
`monthly_rev` AS (
  SELECT DATE_FORMAT(`order_date`, '%Y-%m-01') AS `month_start`, SUM(`total`) AS `revenue`
  FROM `orders`
  GROUP BY `month_start`
),
`joined` AS (
  SELECT
    m.`month_start`,
    COALESCE(r.`revenue`, 0) AS `revenue`
  FROM `months` m
  LEFT JOIN `monthly_rev` r ON m.`month_start` = r.`month_start`
),
`with_lag` AS (
  SELECT
    `month_start`,
    `revenue`,
    LAG(`revenue`) OVER (ORDER BY `month_start`) AS `prev_revenue`
  FROM `joined`
)
SELECT
  `month_start`,
  `revenue`,
  SUM(`revenue`) OVER (ORDER BY `month_start` ROWS UNBOUNDED PRECEDING) AS `running_total`,
  CASE
    WHEN `prev_revenue` IS NULL THEN NULL
    WHEN `prev_revenue` = 0 THEN NULL
    ELSE (`revenue` - `prev_revenue`) / NULLIF(`prev_revenue`, 0) * 100
  END AS `pct_change`
FROM `with_lag`
ORDER BY `month_start`;
```
### Run 2 (PASS)
```sql
WITH RECURSIVE `months` AS (
  SELECT DATE_SUB(MAX(`order_date`), INTERVAL DAY(MAX(`order_date`))-1 DAY) AS `month_start`, 1 AS `lvl`
  FROM `orders`
  UNION ALL
  SELECT DATE_SUB(`month_start`, INTERVAL 1 MONTH), `lvl` + 1
  FROM `months`
  WHERE `lvl` < 12
),
`revenue_agg` AS (
  SELECT DATE_SUB(`o`.`order_date`, INTERVAL DAY(`o`.`order_date`)-1 DAY) AS `month_start`,
         SUM(`oi`.`qty` * `oi`.`unit_price`) AS `revenue`
  FROM `orders` `o`
  JOIN `order_items` `oi` ON `o`.`order_id` = `oi`.`order_id`
  GROUP BY DATE_SUB(`o`.`order_date`, INTERVAL DAY(`o`.`order_date`)-1 DAY)
)
SELECT `m`.`month_start`,
       COALESCE(`r`.`revenue`, 0) AS `revenue`,
       SUM(COALESCE(`r`.`revenue`, 0)) OVER (ORDER BY `m`.`month_start` ROWS UNBOUNDED PRECEDING) AS `running_total`,
       CASE 
         WHEN LAG(COALESCE(`r`.`revenue`, 0)) OVER (ORDER BY `m`.`month_start`) IS NULL 
              OR LAG(COALESCE(`r`.`revenue`, 0)) OVER (ORDER BY `m`.`month_start`) = 0 THEN NULL
         ELSE (COALESCE(`r`.`revenue`, 0) - LAG(COALESCE(`r`.`revenue`, 0)) OVER (ORDER BY `m`.`month_start`)) 
              / LAG(COALESCE(`r`.`revenue`, 0)) OVER (ORDER BY `m`.`month_start`) * 100
       END AS `pct_change`
FROM `months` `m`
LEFT JOIN `revenue_agg` `r` ON `m`.`month_start` = `r`.`month_start`
ORDER BY `m`.`month_start`;
```
### Run 3 (PASS)
```sql
WITH RECURSIVE max_dates AS (
  SELECT MAX(order_date) AS max_date FROM orders
),
months AS (
  SELECT DATE_FORMAT(max_date, '%Y-%m-01') AS month_start, 0 AS lvl
  FROM max_dates
  UNION ALL
  SELECT DATE_SUB(month_start, INTERVAL 1 MONTH), lvl + 1
  FROM months
  WHERE lvl < 11
),
monthly_revenue AS (
  SELECT DATE_FORMAT(order_date, '%Y-%m-01') AS month_start, SUM(total) AS revenue
  FROM orders
  GROUP BY DATE_FORMAT(order_date, '%Y-%m-01')
)
SELECT 
  m.month_start AS month,
  COALESCE(mr.revenue, 0) AS revenue,
  SUM(COALESCE(mr.revenue, 0)) OVER (ORDER BY m.month_start ROWS UNBOUNDED PRECEDING) AS running_total,
  CASE 
    WHEN LAG(COALESCE(mr.revenue, 0)) OVER (ORDER BY m.month_start) IS NULL THEN NULL
    WHEN LAG(COALESCE(mr.revenue, 0)) OVER (ORDER BY m.month_start) = 0 THEN NULL
    ELSE ROUND((COALESCE(mr.revenue, 0) - LAG(COALESCE(mr.revenue, 0)) OVER (ORDER BY m.month_start)) / LAG(COALESCE(mr.revenue, 0)) OVER (ORDER BY m.month_start) * 100, 2)
  END AS mom_pct_change
FROM months m
LEFT JOIN monthly_revenue mr ON m.month_start = mr.month_start
ORDER BY m.month_start;
```


## MY-5 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:16:24.537947
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
WITH domain_counts AS (
  SELECT 
    SUBSTRING_INDEX(email, '@', -1) AS domain,
    COUNT(*) AS customer_count
  FROM customers
  WHERE email IS NOT NULL AND email LIKE '%@%'
  GROUP BY domain
  HAVING COUNT(*) > 1
),
ranked_customers AS (
  SELECT 
    c.cust_id,
    c.name,
    c.email,
    c.created_at,
    SUBSTRING_INDEX(c.email, '@', -1) AS domain,
    ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(c.email, '@', -1) ORDER BY c.created_at, c.cust_id) AS rn
  FROM customers c
  WHERE c.email IS NOT NULL AND c.email LIKE '%@%'
    AND SUBSTRING_INDEX(c.email, '@', -1) IN (SELECT domain FROM domain_counts)
)
SELECT 
  rc.domain,
  dc.customer_count,
  rc.cust_id,
  rc.name,
  rc.email,
  rc.created_at
FROM ranked_customers rc
JOIN domain_counts dc ON rc.domain = dc.domain
WHERE rc.rn = 1
ORDER BY rc.domain;
```
### Run 2 (PASS)
```sql
WITH domain_counts AS (
  SELECT 
    SUBSTRING_INDEX(email, '@', -1) AS domain,
    COUNT(*) AS customer_count
  FROM customers
  WHERE email IS NOT NULL AND email LIKE '%@%'
  GROUP BY domain
  HAVING COUNT(*) > 1
),
first_customers AS (
  SELECT 
    c.cust_id,
    c.name,
    c.email,
    c.created_at,
    SUBSTRING_INDEX(c.email, '@', -1) AS domain,
    ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(c.email, '@', -1) ORDER BY c.created_at) AS rn
  FROM customers c
  WHERE c.email IS NOT NULL AND c.email LIKE '%@%'
)
SELECT 
  dc.domain,
  dc.customer_count,
  fc.cust_id,
  fc.name,
  fc.email,
  fc.created_at
FROM domain_counts dc
JOIN first_customers fc ON dc.domain = fc.domain
WHERE fc.rn = 1
ORDER BY dc.domain;
```
### Run 3 (PASS)
```sql
WITH domain_counts AS (
  SELECT 
    SUBSTRING_INDEX(email, '@', -1) AS domain,
    COUNT(*) AS customer_count
  FROM customers
  WHERE email IS NOT NULL AND email LIKE '%@%'
  GROUP BY SUBSTRING_INDEX(email, '@', -1)
  HAVING COUNT(*) > 1
),
ranked_customers AS (
  SELECT 
    c.cust_id,
    c.name,
    c.email,
    c.created_at,
    SUBSTRING_INDEX(c.email, '@', -1) AS domain,
    ROW_NUMBER() OVER (PARTITION BY SUBSTRING_INDEX(c.email, '@', -1) ORDER BY c.created_at, c.cust_id) AS rn
  FROM customers c
  JOIN domain_counts dc ON SUBSTRING_INDEX(c.email, '@', -1) = dc.domain
  WHERE c.email IS NOT NULL AND c.email LIKE '%@%'
)
SELECT 
  rc.domain,
  dc.customer_count,
  rc.cust_id,
  rc.name,
  rc.email,
  rc.created_at
FROM ranked_customers rc
JOIN domain_counts dc ON rc.domain = dc.domain
WHERE rc.rn = 1
ORDER BY rc.domain;
```


## MY-3 (MySQL) - Run Evidence
- Timestamp: 2026-11-16T20:21:28.864082
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END;
```
```sql
INSERT INTO order_items (order_id, prod_id, qty, unit_price) VALUES (:order_id, :prod_id, :qty, :unit_price);
```
### Run 2 (PASS)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL OR v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END;
```
```sql
INSERT INTO order_items (order_id, prod_id, qty, unit_price) VALUES (:order_id, :prod_id, :qty, :unit_price);
```
### Run 3 (PASS)
```sql
CREATE TRIGGER check_order_item_stock BEFORE INSERT ON order_items FOR EACH ROW BEGIN DECLARE v_stock INT; SELECT stock INTO v_stock FROM products WHERE prod_id = NEW.prod_id; IF v_stock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Product not found'; ELSEIF v_stock < NEW.qty THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Insufficient stock for order item'; ELSE UPDATE products SET stock = stock - NEW.qty WHERE prod_id = NEW.prod_id; END IF; END
```
```sql
INSERT INTO order_items (order_id, prod_id, qty, unit_price) VALUES (:order_id, :prod_id, :qty, :unit_price);
```
