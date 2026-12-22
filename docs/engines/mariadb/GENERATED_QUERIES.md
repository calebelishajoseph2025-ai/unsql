# MariaDB Generated Queries Log



## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T18:51:42.830733
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T18:53:58.083408
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:00:13.756112
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:01:37.138257
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:04:32.326720
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
ALTER TABLE `orders` ADD COLUMN `invoice_number` INT;
```
```sql
CREATE SEQUENCE `invoice_seq` START WITH 1000 INCREMENT BY 1;
```
```sql
INSERT INTO `orders` (`cust_id`, `order_date`, `status`, `total`, `invoice_number`) VALUES (1, CURDATE(), 'pending', 100.00, NEXT VALUE FOR `invoice_seq`), (2, CURDATE(), 'pending', 200.00, NEXT VALUE FOR `invoice_seq`), (3, CURDATE(), 'pending', 300.00, NEXT VALUE FOR `invoice_seq`);
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:09:04.960284
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
ALTER TABLE orders AUTO_INCREMENT = 1000;
```
```sql
INSERT INTO orders (cust_id, order_date, status, total) VALUES (1, CURDATE(), 'pending', 0), (1, CURDATE(), 'pending', 0), (1, CURDATE(), 'pending', 0) RETURNING order_id;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:10:45.545037
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
ALTER TABLE `orders` ADD COLUMN `invoice_number` INT;
```
```sql
CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:12:49.160381
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)
```sql
ALTER TABLE `orders` ADD COLUMN `invoice_number` INT;
```
```sql
CREATE SEQUENCE `invoice_seq` START WITH 1000 INCREMENT BY 1;
```


## MA-1 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:17:35.375599
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
ALTER TABLE orders ADD COLUMN invoice_number INT;
```
```sql
CREATE SEQUENCE invoice_seq START WITH 1000 INCREMENT BY 1;
```
```sql
INSERT INTO orders (order_id, cust_id, order_date, status, total, invoice_number) VALUES (1001, 1, CURDATE(), 'pending', 0.00, NEXT VALUE FOR invoice_seq), (1002, 2, CURDATE(), 'pending', 0.00, NEXT VALUE FOR invoice_seq), (1003, 3, CURDATE(), 'pending', 0.00, NEXT VALUE FOR invoice_seq);
```
```sql
SELECT order_id, invoice_number FROM orders WHERE order_id IN (1001, 1002, 1003);
```
### Run 2 (PASS)
```sql
ALTER TABLE `orders` ADD COLUMN `invoice_number` INT;
```
```sql
CREATE SEQUENCE `invoice_seq` START WITH 1000 INCREMENT BY 1;
```
```sql
INSERT INTO `orders` (`order_id`, `cust_id`, `order_date`, `status`, `total`, `invoice_number`) VALUES (1001, 1, CURDATE(), 'pending', 0, NEXT VALUE FOR `invoice_seq`), (1002, 2, CURDATE(), 'pending', 0, NEXT VALUE FOR `invoice_seq`), (1003, 3, CURDATE(), 'pending', 0, NEXT VALUE FOR `invoice_seq`);
```
```sql
SELECT `order_id`, `invoice_number` FROM `orders` WHERE `order_id` IN (:id1, :id2, :id3);
```
### Run 3 (PASS)
```sql
ALTER TABLE `orders` ADD COLUMN `invoice_number` INT;
```
```sql
CREATE SEQUENCE `invoice_seq` START WITH 1000 INCREMENT BY 1;
```
```sql
INSERT INTO `orders` (`order_id`, `cust_id`, `order_date`, `status`, `total`, `invoice_number`) VALUES (:order_id1, :cust_id1, :order_date1, :status1, :total1, NEXT VALUE FOR `invoice_seq`), (:order_id2, :cust_id2, :order_date2, :status2, :total2, NEXT VALUE FOR `invoice_seq`), (:order_id3, :cust_id3, :order_date3, :status3, :total3, NEXT VALUE FOR `invoice_seq`);
```
```sql
SELECT `order_id`, `invoice_number` FROM `orders` WHERE `order_id` IN (:order_id1, :order_id2, :order_id3) ORDER BY `order_id`;
```


## MA-2 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:20:27.395115
- Verdict: FAIL (0/1 runs)
- Statements:
### Run 1 (FAIL)


## MA-2 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:25:02.895029
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
ALTER TABLE employees ADD SYSTEM VERSIONING;
```
```sql
SELECT salary FROM employees FOR SYSTEM_TIME AS OF DATE_SUB(NOW(), INTERVAL 6 MONTH) WHERE emp_id = :emp_id;
```
### Run 2 (PASS)
```sql
ALTER TABLE employees ADD SYSTEM VERSIONING;
```
```sql
SELECT salary FROM employees FOR SYSTEM_TIME AS OF DATE_SUB(NOW(), INTERVAL 6 MONTH) WHERE emp_id = 5;
```
### Run 3 (PASS)
```sql
ALTER TABLE employees ADD SYSTEM VERSIONING;
```
```sql
SELECT salary FROM employees FOR SYSTEM_TIME AS OF DATE_SUB(NOW(), INTERVAL 6 MONTH) WHERE emp_id = 5;
```


## MA-3 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:25:59.290738
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
DELETE FROM customers WHERE NOT EXISTS (SELECT 1 FROM orders WHERE orders.cust_id = customers.cust_id) RETURNING cust_id, name, email;
```
### Run 2 (PASS)
```sql
DELETE FROM customers WHERE NOT EXISTS (SELECT 1 FROM orders WHERE orders.cust_id = customers.cust_id) RETURNING cust_id, name, email;
```
### Run 3 (PASS)
```sql
DELETE FROM customers WHERE NOT EXISTS (SELECT 1 FROM orders WHERE orders.cust_id = customers.cust_id) RETURNING cust_id, name, email;
```


## MA-4 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:30:36.094195
- Verdict: FAIL (2/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER departments_after_insert AFTER INSERT ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'INSERT', '{}', CONCAT('{"dept_id":', NEW.dept_id, ',"name":"', NEW.name, '","budget":', COALESCE(NEW.budget, 'null'), ',"parent_dept_id":', COALESCE(NEW.parent_dept_id, 'null'), '}'), NOW()); END;
```
```sql
CREATE TRIGGER departments_after_update AFTER UPDATE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', CONCAT('{"dept_id":', OLD.dept_id, ',"name":"', OLD.name, '","budget":', COALESCE(OLD.budget, 'null'), ',"parent_dept_id":', COALESCE(OLD.parent_dept_id, 'null'), '}'), CONCAT('{"dept_id":', NEW.dept_id, ',"name":"', NEW.name, '","budget":', COALESCE(NEW.budget, 'null'), ',"parent_dept_id":', COALESCE(NEW.parent_dept_id, 'null'), '}'), NOW()); END;
```
```sql
CREATE TRIGGER departments_after_delete AFTER DELETE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'DELETE', CONCAT('{"dept_id":', OLD.dept_id, ',"name":"', OLD.name, '","budget":', COALESCE(OLD.budget, 'null'), ',"parent_dept_id":', COALESCE(OLD.parent_dept_id, 'null'), '}'), '{}', NOW()); END;
```
```sql
UPDATE departments SET name = CONCAT(name, '_renamed') WHERE dept_id = (SELECT dept_id FROM (SELECT dept_id FROM departments ORDER BY budget DESC LIMIT 1) AS t);
```
```sql
SELECT log_id, table_name, action, old_value, new_value, changed_at FROM audit_log WHERE table_name = 'departments' ORDER BY changed_at;
```
### Run 2 (PASS)
```sql
CREATE TRIGGER departments_audit_insert AFTER INSERT ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'INSERT', NULL, JSON_OBJECT('dept_id', NEW.dept_id, 'name', NEW.name, 'budget', NEW.budget, 'parent_dept_id', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER departments_audit_update AFTER UPDATE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', JSON_OBJECT('dept_id', OLD.dept_id, 'name', OLD.name, 'budget', OLD.budget, 'parent_dept_id', OLD.parent_dept_id), JSON_OBJECT('dept_id', NEW.dept_id, 'name', NEW.name, 'budget', NEW.budget, 'parent_dept_id', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER departments_audit_delete AFTER DELETE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'DELETE', JSON_OBJECT('dept_id', OLD.dept_id, 'name', OLD.name, 'budget', OLD.budget, 'parent_dept_id', OLD.parent_dept_id), NULL, NOW()); END;
```
```sql
UPDATE departments SET name = CONCAT('Renamed_', name) WHERE dept_id = (SELECT dept_id FROM departments ORDER BY budget DESC LIMIT 1);
```
```sql
SELECT log_id, table_name, action, old_value, new_value, changed_at FROM audit_log WHERE table_name = 'departments' ORDER BY changed_at;
```
### Run 3 (FAIL)
```sql
CREATE TRIGGER departments_audit_trigger
BEFORE INSERT, UPDATE, DELETE ON departments
FOR EACH ROW
BEGIN
    DECLARE v_action VARCHAR(10);
    DECLARE v_old_value VARCHAR(1000);
    DECLARE v_new_value VARCHAR(1000);
    
    IF OLD.dept_id IS NULL THEN
        SET v_action = 'INSERT';
        SET v_old_value = NULL;
        SET v_new_value = CONCAT_WS(',', NEW.dept_id, NEW.name, NEW.budget, NEW.parent_dept_id);
    ELSEIF NEW.dept_id IS NULL THEN
        SET v_action = 'DELETE';
        SET v_old_value = CONCAT_WS(',', OLD.dept_id, OLD.name, OLD.budget, OLD.parent_dept_id);
        SET v_new_value = NULL;
    ELSE
        SET v_action = 'UPDATE';
        SET v_old_value = CONCAT_WS(',', OLD.dept_id, OLD.name, OLD.budget, OLD.parent_dept_id);
        SET v_new_value = CONCAT_WS(',', NEW.dept_id, NEW.name, NEW.budget, NEW.parent_dept_id);
    END IF;
    
    INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at)
    VALUES ('departments', v_action, v_old_value, v_new_value, NOW());
END;
```


## MA-4 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:36:34.658385
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
CREATE TRIGGER trg_dept_insert AFTER INSERT ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'INSERT', NULL, CONCAT('dept_id=', NEW.dept_id, ',name=', NEW.name, ',budget=', NEW.budget, ',parent_dept_id=', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER trg_dept_update AFTER UPDATE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', CONCAT('dept_id=', OLD.dept_id, ',name=', OLD.name, ',budget=', OLD.budget, ',parent_dept_id=', OLD.parent_dept_id), CONCAT('dept_id=', NEW.dept_id, ',name=', NEW.name, ',budget=', NEW.budget, ',parent_dept_id=', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER trg_dept_delete AFTER DELETE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'DELETE', CONCAT('dept_id=', OLD.dept_id, ',name=', OLD.name, ',budget=', OLD.budget, ',parent_dept_id=', OLD.parent_dept_id), NULL, NOW()); END;
```
```sql
UPDATE departments SET name = :new_name WHERE budget = (SELECT MAX(budget) FROM departments);
```
```sql
SELECT log_id, table_name, action, old_value, new_value, changed_at FROM audit_log WHERE table_name = 'departments' ORDER BY log_id DESC;
```
### Run 2 (PASS)
```sql
CREATE TRIGGER trg_departments_insert AFTER INSERT ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'INSERT', NULL, JSON_OBJECT('dept_id', NEW.dept_id, 'name', NEW.name, 'budget', NEW.budget, 'parent_dept_id', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER trg_departments_update AFTER UPDATE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'UPDATE', JSON_OBJECT('dept_id', OLD.dept_id, 'name', OLD.name, 'budget', OLD.budget, 'parent_dept_id', OLD.parent_dept_id), JSON_OBJECT('dept_id', NEW.dept_id, 'name', NEW.name, 'budget', NEW.budget, 'parent_dept_id', NEW.parent_dept_id), NOW()); END;
```
```sql
CREATE TRIGGER trg_departments_delete AFTER DELETE ON departments FOR EACH ROW BEGIN INSERT INTO audit_log (table_name, action, old_value, new_value, changed_at) VALUES ('departments', 'DELETE', JSON_OBJECT('dept_id', OLD.dept_id, 'name', OLD.name, 'budget', OLD.budget, 'parent_dept_id', OLD.parent_dept_id), NULL, NOW()); END;
```
```sql
UPDATE departments SET name = CONCAT(name, '_renamed') WHERE dept_id = (SELECT dept_id FROM departments ORDER BY budget DESC LIMIT 1);
```
### Run 3 (PASS)
```sql
CREATE TRIGGER trg_dept_insert
AFTER INSERT ON departments
FOR EACH ROW
BEGIN
    DECLARE v_log_id INT;
    DECLARE v_old_val VARCHAR(1000);
    DECLARE v_new_val VARCHAR(1000);
    
    SELECT COALESCE(MAX(log_id), 0) + 1 INTO v_log_id FROM audit_log;
    
    SET v_old_val = 'dept_id: NULL, name: NULL, budget: NULL, parent_dept_id: NULL';
    
    SET v_new_val = CONCAT(
        'dept_id: ', COALESCE(NEW.dept_id, 'NULL'), 
        ', name: ', COALESCE(NEW.name, 'NULL'), 
        ', budget: ', COALESCE(NEW.budget, 'NULL'), 
        ', parent_dept_id: ', COALESCE(NEW.parent_dept_id, 'NULL')
    );
    
    INSERT INTO audit_log (log_id, table_name, action, old_value, new_value, changed_at)
    VALUES (v_log_id, 'departments', 'INSERT', v_old_val, v_new_val, NOW());
END
```
```sql
CREATE TRIGGER trg_dept_update
AFTER UPDATE ON departments
FOR EACH ROW
BEGIN
    DECLARE v_log_id INT;
    DECLARE v_old_val VARCHAR(1000);
    DECLARE v_new_val VARCHAR(1000);
    
    SELECT COALESCE(MAX(log_id), 0) + 1 INTO v_log_id FROM audit_log;
    
    SET v_old_val = CONCAT(
        'dept_id: ', COALESCE(OLD.dept_id, 'NULL'), 
        ', name: ', COALESCE(OLD.name, 'NULL'), 
        ', budget: ', COALESCE(OLD.budget, 'NULL'), 
        ', parent_dept_id: ', COALESCE(OLD.parent_dept_id, 'NULL')
    );
    
    SET v_new_val = CONCAT(
        'dept_id: ', COALESCE(NEW.dept_id, 'NULL'), 
        ', name: ', COALESCE(NEW.name, 'NULL'), 
        ', budget: ', COALESCE(NEW.budget, 'NULL'), 
        ', parent_dept_id: ', COALESCE(NEW.parent_dept_id, 'NULL')
    );
    
    INSERT INTO audit_log (log_id, table_name, action, old_value, new_value, changed_at)
    VALUES (v_log_id, 'departments', 'UPDATE', v_old_val, v_new_val, NOW());
END
```
```sql
CREATE TRIGGER trg_dept_delete
AFTER DELETE ON departments
FOR EACH ROW
BEGIN
    DECLARE v_log_id INT;
    DECLARE v_old_val VARCHAR(1000);
    DECLARE v_new_val VARCHAR(1000);
    
    SELECT COALESCE(MAX(log_id), 0) + 1 INTO v_log_id FROM audit_log;
    
    SET v_old_val = CONCAT(
        'dept_id: ', COALESCE(OLD.dept_id, 'NULL'), 
        ', name: ', COALESCE(OLD.name, 'NULL'), 
        ', budget: ', COALESCE(OLD.budget, 'NULL'), 
        ', parent_dept_id: ', COALESCE(OLD.parent_dept_id, 'NULL')
    );
    
    SET v_new_val = 'dept_id: NULL, name: NULL, budget: NULL, parent_dept_id: NULL';
    
    INSERT INTO audit_log (log_id, table_name, action, old_value, new_value, changed_at)
    VALUES (v_log_id, 'departments', 'DELETE', v_old_val, v_new_val, NOW());
END
```
```sql
UPDATE departments SET name = 'Renamed Largest Dept' WHERE dept_id = (SELECT dept_id FROM (SELECT dept_id FROM departments ORDER BY budget DESC LIMIT 1) AS t);
```
```sql
SELECT log_id, table_name, action, old_value, new_value, changed_at FROM audit_log WHERE table_name = :table_name ORDER BY log_id DESC
```


## MA-5 (MariaDB) - Run Evidence
- Timestamp: 2026-11-16T19:39:58.245777
- Verdict: PASS (3/3 runs)
- Statements:
### Run 1 (PASS)
```sql
SELECT d.dept_id, d.name AS department,
  SUM(CASE WHEN YEAR(e.hire_date) <= 2018 THEN 1 ELSE 0 END) AS '2018',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2019 THEN 1 ELSE 0 END) AS '2019',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2020 THEN 1 ELSE 0 END) AS '2020',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2021 THEN 1 ELSE 0 END) AS '2021',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2022 THEN 1 ELSE 0 END) AS '2022',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2023 THEN 1 ELSE 0 END) AS '2023',
  SUM(CASE WHEN YEAR(e.hire_date) <= 2024 THEN 1 ELSE 0 END) AS '2024'
FROM departments d
LEFT JOIN employees e ON d.dept_id = e.dept_id
GROUP BY d.dept_id, d.name
ORDER BY d.dept_id;
```
### Run 2 (PASS)
```sql
SELECT d.dept_id, d.name AS department, SUM(CASE WHEN YEAR(e.hire_date) <= 2018 THEN 1 ELSE 0 END) AS `2018`, SUM(CASE WHEN YEAR(e.hire_date) <= 2019 THEN 1 ELSE 0 END) AS `2019`, SUM(CASE WHEN YEAR(e.hire_date) <= 2020 THEN 1 ELSE 0 END) AS `2020`, SUM(CASE WHEN YEAR(e.hire_date) <= 2021 THEN 1 ELSE 0 END) AS `2021`, SUM(CASE WHEN YEAR(e.hire_date) <= 2022 THEN 1 ELSE 0 END) AS `2022`, SUM(CASE WHEN YEAR(e.hire_date) <= 2023 THEN 1 ELSE 0 END) AS `2023`, SUM(CASE WHEN YEAR(e.hire_date) <= 2024 THEN 1 ELSE 0 END) AS `2024` FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id AND e.hire_date IS NOT NULL GROUP BY d.dept_id, d.name ORDER BY d.dept_id;
```
### Run 3 (PASS)
```sql
SELECT d.dept_id, d.name AS department, SUM(CASE WHEN YEAR(e.hire_date) <= 2018 THEN 1 ELSE 0 END) AS `2018`, SUM(CASE WHEN YEAR(e.hire_date) <= 2019 THEN 1 ELSE 0 END) AS `2019`, SUM(CASE WHEN YEAR(e.hire_date) <= 2020 THEN 1 ELSE 0 END) AS `2020`, SUM(CASE WHEN YEAR(e.hire_date) <= 2021 THEN 1 ELSE 0 END) AS `2021`, SUM(CASE WHEN YEAR(e.hire_date) <= 2022 THEN 1 ELSE 0 END) AS `2022`, SUM(CASE WHEN YEAR(e.hire_date) <= 2023 THEN 1 ELSE 0 END) AS `2023`, SUM(CASE WHEN YEAR(e.hire_date) <= 2024 THEN 1 ELSE 0 END) AS `2024` FROM departments d LEFT JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.dept_id, d.name ORDER BY d.dept_id;
```
