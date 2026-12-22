# PG-1 attempts

### PG-1 [audit-identities], 2026-11-13T17:22:03+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average department size is computed across all departments that have at least one employee. Departments with zero employees are excluded from the average and from the result.\", \"Top earner includes ties (multiple employees with the same maximum salary in a department).\", \"Employees with no manager are those where manager_id IS NULL.\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department (average computed over departments with at least one employee). Output includes department id, name, employee count, and the overall average department size for reference.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_dept_size\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department identified in step 1, find the top earner(s) — employee(s) with the maximum salary in that department. Output includes department id, department name, employee id, employee name, and salary.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department identified in step 1, list employees who have no manager (manager_id IS NULL). Output includes department id, department name, employee id, and employee name.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2134,
    "completion_tokens": 870,
    "total_tokens": 3004,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 350,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_size AS (\\n  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.dept_name, dc.employee_count, a.avg_dept_size\\nFROM dept_counts dc\\nCROSS JOIN avg_size a\\nWHERE dc.employee_count > a.avg_dept_size;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"List departments with employee count above average (average computed over departments with at least one employee).\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_dept_size\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3088,
    "completion_tokens": 796,
    "total_tokens": 3884,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 550,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "transport_error": "ReadTimeout"
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_size AS (\\n  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc\\n  CROSS JOIN avg_size a\\n  WHERE dc.employee_count > a.avg_dept_size\\n),\\ndept_max_salary AS (\\n  SELECT e.dept_id, MAX(e.salary) AS max_salary\\n  FROM employees e\\n  JOIN qualifying_depts qd ON e.dept_id = qd.dept_id\\n  GROUP BY e.dept_id\\n)\\nSELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name, e.salary\\nFROM qualifying_depts qd\\nJOIN employees e ON qd.dept_id = e.dept_id\\nJOIN dept_max_salary dms ON e.dept_id = dms.dept_id AND e.salary = dms.max_salary\\nORDER BY qd.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"This query first computes the number of employees per department (excluding departments with zero employees), then calculates the average department size. It selects departments with more employees than average. For each qualifying department, it finds the maximum salary and returns all employees who earn that maximum salary (handling ties). The result includes department id, department name, employee id, employee name, and salary.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3310,
    "completion_tokens": 1311,
    "total_tokens": 4621,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 853,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 5**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_size AS (\\n  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc\\n  CROSS JOIN avg_size a\\n  WHERE dc.employee_count > a.avg_dept_size\\n)\\nSELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name\\nFROM qualifying_depts qd\\nJOIN employees e ON qd.dept_id = e.dept_id\\nWHERE e.manager_id IS NULL\\nORDER BY qd.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Finds employees with no manager (manager_id IS NULL) in departments that have more employees than the average department size. Uses CTEs to compute department employee counts, average size, and qualifying departments, then joins with employees filtered for null manager_id.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3615,
    "completion_tokens": 576,
    "total_tokens": 4191,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 232,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7ABTJKBS2FBFAC2GDCNAP2Q",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7ABTJKBT6WJVB8CFM47Z4KQ",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7ABTJKB70QA12274KHTS2F1",
    "status": "ok",
    "rows_affected": 8,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_size AS (
  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts
)
SELECT dc.dept_id, dc.dept_name, dc.employee_count, a.avg_dept_size
FROM dept_counts dc
CROSS JOIN avg_size a
WHERE dc.employee_count > a.avg_dept_size;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_size AS (
  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc
  CROSS JOIN avg_size a
  WHERE dc.employee_count > a.avg_dept_size
),
dept_max_salary AS (
  SELECT e.dept_id, MAX(e.salary) AS max_salary
  FROM employees e
  JOIN qualifying_depts qd ON e.dept_id = qd.dept_id
  GROUP BY e.dept_id
)
SELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name, e.salary
FROM qualifying_depts qd
JOIN employees e ON qd.dept_id = e.dept_id
JOIN dept_max_salary dms ON e.dept_id = dms.dept_id AND e.salary = dms.max_salary
ORDER BY qd.dept_id, e.emp_id;
```

**Step 3** ok, 8 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_size AS (
  SELECT AVG(employee_count) AS avg_dept_size FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc
  CROSS JOIN avg_size a
  WHERE dc.employee_count > a.avg_dept_size
)
SELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name
FROM qualifying_depts qd
JOIN employees e ON qd.dept_id = e.dept_id
WHERE e.manager_id IS NULL
ORDER BY qd.dept_id, e.emp_id;
```

**Execution** Success. Successfully executed plan pln_01M7ABTJKBB5XGPHD8EGM3JYB5 (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 78}.
Artifact audit-identities/PG-1/independent-check.json.

### PG-1 [audit-postcondition], 2026-11-14T18:02:54+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average employee count per department is computed across all departments that have at least one employee.\", \"Top earner includes ties (multiple employees with same max salary in a department).\", \"Employees with no manager are identified by manager_id IS NULL across all departments.\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department, showing department id, name, and employee count.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"employee_count\"]}}]}, {\"purpose\": \"For each department identified in step 1, show the top earner(s) (highest salary) with department id, department name, employee id, employee name, and salary.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"List all employees who have no manager (manager_id IS NULL), showing employee id, name, department id, salary, and hire date.\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"emp_name\", \"dept_id\", \"salary\", \"hire_date\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2189,
    "completion_tokens": 791,
    "total_tokens": 2980,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 403
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id,\\n         d.name AS dept_name,\\n         COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\n avg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id,\\n       dc.dept_name,\\n       dc.employee_count\\nFROM dept_counts dc\\nCROSS JOIN avg_count ac\\nWHERE dc.employee_count > ac.avg_emp_count\\nORDER BY dc.employee_count DESC;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (only departments with at least one employee), calculate the average of those counts, then return departments whose count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3056,
    "completion_tokens": 742,
    "total_tokens": 3798,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 482
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n),\\ndept_above_avg AS (\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc\\n  CROSS JOIN avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n),\\nranked_employees AS (\\n  SELECT e.emp_id, e.name AS emp_name, e.salary, e.dept_id,\\n         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk\\n  FROM employees e\\n  JOIN dept_above_avg da ON da.dept_id = e.dept_id\\n)\\nSELECT da.dept_id, da.dept_name, re.emp_id, re.emp_name, re.salary\\nFROM dept_above_avg da\\nJOIN ranked_employees re ON re.dept_id = da.dept_id\\nWHERE re.rnk = 1\\nORDER BY da.dept_id, re.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"For each department with above-average employee count, find the top earner(s) (highest salary) including ties.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3306,
    "completion_tokens": 1767,
    "total_tokens": 5073,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1362
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name AS emp_name, dept_id, salary, hire_date FROM employees WHERE manager_id IS NULL;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"List all employees who have no manager (manager_id IS NULL), showing employee id, name, department id, salary, and hire date.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"emp_name\", \"dept_id\", \"salary\", \"hire_date\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3604,
    "completion_tokens": 321,
    "total_tokens": 3925,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 194
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7D0NNMT28VA8Z7QH68S1M66",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D0NNMTHZEC1813QWTE2H7K",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D0NNMT3ZD2QT67YMWFYJDR",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id,
         d.name AS dept_name,
         COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
 avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id,
       dc.dept_name,
       dc.employee_count
FROM dept_counts dc
CROSS JOIN avg_count ac
WHERE dc.employee_count > ac.avg_emp_count
ORDER BY dc.employee_count DESC;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
),
dept_above_avg AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc
  CROSS JOIN avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
),
ranked_employees AS (
  SELECT e.emp_id, e.name AS emp_name, e.salary, e.dept_id,
         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk
  FROM employees e
  JOIN dept_above_avg da ON da.dept_id = e.dept_id
)
SELECT da.dept_id, da.dept_name, re.emp_id, re.emp_name, re.salary
FROM dept_above_avg da
JOIN ranked_employees re ON re.dept_id = da.dept_id
WHERE re.rnk = 1
ORDER BY da.dept_id, re.emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name AS emp_name, dept_id, salary, hire_date FROM employees WHERE manager_id IS NULL;
```

**Execution** Success. Successfully executed plan pln_01M7D0NNMTP5JKR6JCEZGKNQ4D (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 66}.
Artifact audit-postcondition/PG-1/independent-check.json.

### PG-1 [baseline-live], 2026-11-13T10:04:19+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79JXXHJTTM7RVEXD6A9VN2A",
    "status": "ok",
    "rows_affected": 17,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 17 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS emp_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(emp_count)::numeric AS avg_emp_count FROM dept_counts
),
qualified_depts AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc, avg_count ac
  WHERE dc.emp_count > ac.avg_emp_count
),
dept_max_salary AS (
  SELECT e.dept_id, MAX(e.salary) AS max_salary
  FROM employees e
  JOIN qualified_depts qd ON qd.dept_id = e.dept_id
  GROUP BY e.dept_id
)
SELECT
  qd.dept_name,
  e.name AS employee_name,
  e.salary,
  CASE
    WHEN e.salary = dms.max_salary THEN 'top_earner'
    WHEN e.manager_id IS NULL THEN 'no_manager'
  END AS reason
FROM qualified_depts qd
JOIN employees e ON e.dept_id = qd.dept_id
LEFT JOIN dept_max_salary dms ON dms.dept_id = qd.dept_id
WHERE e.salary = dms.max_salary OR e.manager_id IS NULL
ORDER BY qd.dept_name, reason, e.name;
```

**Execution** Success. Successfully executed plan pln_01M79JXXHJP0G46X0VRZBVZ3SV (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 78, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact baseline-live/PG-1/independent-check.json.

### PG-1 [decomposed-rerun], 2026-11-13T10:33:09+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average employee count computed over all departments, including those with zero employees.\", \"Top earner includes ties (multiple employees with same highest salary).\", \"Manager-less employees are those with manager_id IS NULL.\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count across all departments (including departments with zero employees).\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"emp_count\"]}}], \"assumptions\": [], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department identified in step 1, list the top earner(s) (employees with the highest salary, ties included).\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}], \"assumptions\": [], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department identified in step 1, list employees who have no manager (manager_id IS NULL).\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"manager_id\"]}}], \"assumptions\": [], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2051,
    "completion_tokens": 2669,
    "total_tokens": 4720,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 2221,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count\\n  FROM departments d\\n  LEFT JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.emp_count\\nFROM dept_counts dc, avg_count ac\\nWHERE dc.emp_count > ac.avg_emp_count;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (including zero counts), then average across all departments, and finally select departments where the count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"emp_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3011,
    "completion_tokens": 649,
    "total_tokens": 3660,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 419,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": null,
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3222,
    "completion_tokens": 33,
    "total_tokens": 3255,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 33,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\n  \"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count\\n  FROM departments d\\n  LEFT JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.emp_count > ac.avg_emp_count\\n),\\nranked_employees AS (\\n  SELECT e.emp_id, e.name, e.dept_id, e.salary,\\n         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk\\n  FROM employees e\\n  JOIN qualifying_depts qd ON e.dept_id = qd.dept_id\\n)\\nSELECT emp_id, name, dept_id, salary\\nFROM ranked_employees\\nWHERE rnk = 1\\nORDER BY dept_id, emp_id;\",\n  \"parameters\": {},\n  \"expected_kind\": \"select\",\n  \"intended_resources\": [\n    {\"name\": \"employees\", \"kind\": \"table\"},\n    {\"name\": \"departments\", \"kind\": \"table\"}\n  ],\n  \"explanation\": \"Identifies departments with above-average employee count (from step 1), then finds the highest-paid employee(s) in each such department using RANK() to include ties.\",\n  \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3336,
    "completion_tokens": 1184,
    "total_tokens": 4520,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 816,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096
  }
}
```

**NIM attempt 5**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count\\n  FROM departments d\\n  LEFT JOIN employees e ON d.dept_id = e.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.emp_count > ac.avg_emp_count\\n)\\nSELECT e.emp_id, e.name, e.dept_id, e.manager_id\\nFROM employees e\\nJOIN qualifying_depts qd ON e.dept_id = qd.dept_id\\nWHERE e.manager_id IS NULL\\nORDER BY e.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"explanation\": \"List employees without a manager (manager_id IS NULL) in departments that have more employees than the average department size.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"manager_id\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3481,
    "completion_tokens": 903,
    "total_tokens": 4384,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 609,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79MH828SSVC56P4GHSNDRQP",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M79MH8284C4NJKZCKPN41W06",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M79MH8281Q7APPFBD1GZWXQA",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count
  FROM departments d
  LEFT JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.emp_count
FROM dept_counts dc, avg_count ac
WHERE dc.emp_count > ac.avg_emp_count;
```

**Step 2** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count
  FROM departments d
  LEFT JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id
  FROM dept_counts dc, avg_count ac
  WHERE dc.emp_count > ac.avg_emp_count
),
ranked_employees AS (
  SELECT e.emp_id, e.name, e.dept_id, e.salary,
         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk
  FROM employees e
  JOIN qualifying_depts qd ON e.dept_id = qd.dept_id
)
SELECT emp_id, name, dept_id, salary
FROM ranked_employees
WHERE rnk = 1
ORDER BY dept_id, emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS emp_count
  FROM departments d
  LEFT JOIN employees e ON d.dept_id = e.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id
  FROM dept_counts dc, avg_count ac
  WHERE dc.emp_count > ac.avg_emp_count
)
SELECT e.emp_id, e.name, e.dept_id, e.manager_id
FROM employees e
JOIN qualifying_depts qd ON e.dept_id = qd.dept_id
WHERE e.manager_id IS NULL
ORDER BY e.dept_id, e.emp_id;
```

**Execution** Success. Successfully executed plan pln_01M79MH8270H7612FBGE2XMF22 (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 0}.
Artifact decomposed-rerun/PG-1/independent-check.json.

### PG-1 [final-candidates], 2026-11-13T10:38:26+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average department size is computed across all departments in the departments table, including those with zero employees.\", \"Top earner per department uses salary; ties are included (multiple rows if same max salary).\", \"Employees with no manager means manager_id IS NULL.\", \"The 'no manager' employees are also restricted to the qualifying departments (those with above-average headcount).\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department across all departments.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"employee_count\"]}}]}, {\"purpose\": \"For each department from step 1, show the top earner(s) (highest salary) including ties.\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"For each department from step 1, show employees who have no manager (manager_id IS NULL).\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"manager_id\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2050,
    "completion_tokens": 606,
    "total_tokens": 2656,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 210,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.employee_count\\nFROM dept_counts dc, avg_count ac\\nWHERE dc.employee_count > ac.avg_emp_count\\nORDER BY dc.dept_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (including zero-count departments), calculate the average count across all departments, then return departments where the count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3037,
    "completion_tokens": 552,
    "total_tokens": 3589,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 311,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n),\\nmax_salary AS (\\n  SELECT e.dept_id, MAX(e.salary) AS max_sal\\n  FROM employees e\\n  JOIN qualifying_depts qd ON qd.dept_id = e.dept_id\\n  GROUP BY e.dept_id\\n)\\nSELECT qd.dept_id, qd.name AS dept_name, e.emp_id, e.name AS emp_name, e.salary\\nFROM qualifying_depts qd\\nJOIN employees e ON e.dept_id = qd.dept_id\\nJOIN max_salary ms ON ms.dept_id = e.dept_id AND ms.max_sal = e.salary\\nORDER BY qd.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"For each department with above-average headcount, find the maximum salary and list all employees earning that salary (including ties).\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3265,
    "completion_tokens": 1128,
    "total_tokens": 4393,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 731,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts\\n),\\nqualifying_depts AS (\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n)\\nSELECT qd.dept_id, qd.name AS dept_name, e.emp_id, e.name AS emp_name, e.manager_id\\nFROM qualifying_depts qd\\nJOIN employees e ON e.dept_id = qd.dept_id\\nWHERE e.manager_id IS NULL\\nORDER BY qd.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Select employees with no manager (manager_id IS NULL) from departments that have above-average headcount. Reuses the qualifying departments logic from step 1.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"manager_id\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3566,
    "completion_tokens": 836,
    "total_tokens": 4402,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 509,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79MVQD7NXKWA13KS0CC636T",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M79MVQD7AAJSTQP7KCPA53HM",
    "status": "ok",
    "rows_affected": 88,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M79MVQD73MV99YR25C0MDKRT",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.employee_count
FROM dept_counts dc, avg_count ac
WHERE dc.employee_count > ac.avg_emp_count
ORDER BY dc.dept_id;
```

**Step 2** ok, 88 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
),
max_salary AS (
  SELECT e.dept_id, MAX(e.salary) AS max_sal
  FROM employees e
  JOIN qualifying_depts qd ON qd.dept_id = e.dept_id
  GROUP BY e.dept_id
)
SELECT qd.dept_id, qd.name AS dept_name, e.emp_id, e.name AS emp_name, e.salary
FROM qualifying_depts qd
JOIN employees e ON e.dept_id = qd.dept_id
JOIN max_salary ms ON ms.dept_id = e.dept_id AND ms.max_sal = e.salary
ORDER BY qd.dept_id, e.emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts
),
qualifying_depts AS (
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
)
SELECT qd.dept_id, qd.name AS dept_name, e.emp_id, e.name AS emp_name, e.manager_id
FROM qualifying_depts qd
JOIN employees e ON e.dept_id = qd.dept_id
WHERE e.manager_id IS NULL
ORDER BY qd.dept_id, e.emp_id;
```

**Execution** Success. Successfully executed plan pln_01M79MVQD75ZWRGDK6D243Q8RV (3 steps).

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** PASS. Three independently matched result sets in final-candidates; another run ranked six NULL salaries first.
Artifact final-candidates/PG-1/independent-check.json.

### PG-1 [focused-rerun], 2026-11-13T10:24:56+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"purpose\": \"Find departments with above-average employee count, and for each such department list the top earner (highest salary) and any employees with no manager (manager_id IS NULL). Output includes department name, employee name, salary, and a reason column indicating 'top_earner' or 'no_manager'.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\", \"reason\"]}}], \"assumptions\": [\"Salary comparisons treat NULL as lowest; departments with zero employees are excluded from average calculation.\", \"If a department's top earner also has no manager, they appear once with reason 'top_earner' (or both reasons could be shown; this plan uses UNION to deduplicate).\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1849,
    "completion_tokens": 534,
    "total_tokens": 2383,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 294,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS emp_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(emp_count)::numeric AS avg_emp_count FROM dept_counts\\n),\\nqualified_depts AS (\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.emp_count > ac.avg_emp_count\\n),\\ntop_earners AS (\\n  SELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name, e.salary, 'top_earner' AS reason,\\n         ROW_NUMBER() OVER (PARTITION BY qd.dept_id ORDER BY e.salary DESC NULLS LAST, e.emp_id) AS rn\\n  FROM qualified_depts qd\\n  JOIN employees e ON e.dept_id = qd.dept_id\\n),\\ntop_earner_final AS (\\n  SELECT dept_name, emp_name, salary, reason\\n  FROM top_earners\\n  WHERE rn = 1\\n),\\nno_managers AS (\\n  SELECT qd.dept_name, e.name AS emp_name, e.salary, 'no_manager' AS reason\\n  FROM qualified_depts qd\\n  JOIN employees e ON e.dept_id = qd.dept_id\\n  WHERE e.manager_id IS NULL\\n    AND e.emp_id NOT IN (SELECT emp_id FROM top_earners WHERE rn = 1)\\n)\\nSELECT dept_name, emp_name, salary, reason\\nFROM top_earner_final\\nUNION\\nSELECT dept_name, emp_name, salary, reason\\nFROM no_managers\\nORDER BY dept_name, reason, emp_name;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Find departments with above-average employee count, then list top earner per department and employees with no manager, deduplicating if top earner also has no manager.\", \"expected_result_shape\": {\"columns\": [\"dept_name\", \"emp_name\", \"salary\", \"reason\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2943,
    "completion_tokens": 3232,
    "total_tokens": 6175,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 2691,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79M2ZP7NGY3T9X528QKNN43",
    "status": "ok",
    "rows_affected": 17,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 17 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS emp_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(emp_count)::numeric AS avg_emp_count FROM dept_counts
),
qualified_depts AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc, avg_count ac
  WHERE dc.emp_count > ac.avg_emp_count
),
top_earners AS (
  SELECT qd.dept_id, qd.dept_name, e.emp_id, e.name AS emp_name, e.salary, 'top_earner' AS reason,
         ROW_NUMBER() OVER (PARTITION BY qd.dept_id ORDER BY e.salary DESC NULLS LAST, e.emp_id) AS rn
  FROM qualified_depts qd
  JOIN employees e ON e.dept_id = qd.dept_id
),
top_earner_final AS (
  SELECT dept_name, emp_name, salary, reason
  FROM top_earners
  WHERE rn = 1
),
no_managers AS (
  SELECT qd.dept_name, e.name AS emp_name, e.salary, 'no_manager' AS reason
  FROM qualified_depts qd
  JOIN employees e ON e.dept_id = qd.dept_id
  WHERE e.manager_id IS NULL
    AND e.emp_id NOT IN (SELECT emp_id FROM top_earners WHERE rn = 1)
)
SELECT dept_name, emp_name, salary, reason
FROM top_earner_final
UNION
SELECT dept_name, emp_name, salary, reason
FROM no_managers
ORDER BY dept_name, reason, emp_name;
```

**Execution** Success. Successfully executed plan pln_01M79M2ZP76C73W7RRR60EGBRP (1 steps).

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 78, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact focused-rerun/PG-1/independent-check.json.

### PG-1 [laguna-read], 2026-11-13T10:16:01+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** poolside/laguna-xs-2.1, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79KM0D3G9257JSGSQF9HRSG",
    "status": "ok",
    "rows_affected": 12,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 12 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (SELECT dept_id, COUNT(*) AS emp_count FROM employees GROUP BY dept_id), avg_count AS (SELECT AVG(emp_count) AS avg_emp FROM dept_counts), qualifying_depts AS (SELECT dc.dept_id, d.name AS dept_name, dc.emp_count FROM dept_counts dc JOIN departments d ON dc.dept_id = d.dept_id, avg_count ac WHERE dc.emp_count > ac.avg_emp), top_earners AS (SELECT DISTINCT ON (e.dept_id) e.emp_id, e.name AS emp_name, e.salary, e.dept_id FROM employees e JOIN qualifying_depts qd ON e.dept_id = qd.dept_id ORDER BY e.dept_id, e.salary DESC), no_managers AS (SELECT e.emp_id, e.name AS emp_name, e.salary, e.dept_id FROM employees e JOIN qualifying_depts qd ON e.dept_id = qd.dept_id WHERE e.manager_id IS NULL) SELECT qd.dept_name, qd.emp_count AS employee_count, te.emp_name AS top_earner_name, te.salary AS top_earner_salary, nm.emp_name AS no_manager_name FROM qualifying_depts qd LEFT JOIN top_earners te ON qd.dept_id = te.dept_id LEFT JOIN no_managers nm ON qd.dept_id = nm.dept_id ORDER BY qd.dept_name, nm.emp_name;
```

**Execution** Success. Successfully executed plan pln_01M79KM0D3T2K5Z4DJ3R0Q4078 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 78, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact laguna-read/PG-1/independent-check.json.

### PG-1 [lightning-read], 2026-11-13T10:22:18+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3.5-lightning-30b-a3b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
  "choices": [
    {
      "finish_reason": "length",
      "message": {
        "content": null,
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1786,
    "completion_tokens": 4096,
    "total_tokens": 5882,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 4096,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**Execution** Failed. Model response did not complete normally (length).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 89, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact lightning-read/PG-1/independent-check.json.

### PG-1 [nov15-healthy], 2026-11-15T19:31:56+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"All departments with employees are considered; departments with zero employees are excluded from average calculation\", \"Top earner per department uses salary descending; ties broken by emp_id ascending for determinism\", \"Employees with no manager means manager_id IS NULL\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"employee_count\"]}}]}, {\"purpose\": \"For each department from step 1, show the top earner (highest salary, tie-break by emp_id)\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"List all employees who have no manager (manager_id IS NULL)\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2235,
    "completion_tokens": 659,
    "total_tokens": 2894,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 319
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.employee_count\\nFROM dept_counts dc, avg_count ac\\nWHERE dc.employee_count > ac.avg_emp_count\\nORDER BY dc.employee_count DESC;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (only departments with employees), then calculate the average of those counts, and finally return departments whose employee count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3042,
    "completion_tokens": 672,
    "total_tokens": 3714,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 430
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "transport_error": "ConnectTimeout"
}
```

**NIM attempt 4**

```json
{
  "transport_error": "ConnectTimeout"
}
```

**NIM attempt 5**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts\\n),\\nfiltered_depts AS (\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n),\\nranked_employees AS (\\n  SELECT \\n    fd.dept_id,\\n    fd.name AS dept_name,\\n    e.emp_id,\\n    e.name AS emp_name,\\n    e.salary,\\n    ROW_NUMBER() OVER (PARTITION BY fd.dept_id ORDER BY e.salary DESC, e.emp_id ASC) AS rn\\n  FROM filtered_depts fd\\n  JOIN employees e ON e.dept_id = fd.dept_id\\n)\\nSELECT dept_id, dept_name, emp_id, emp_name, salary\\nFROM ranked_employees\\nWHERE rn = 1\\nORDER BY dept_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"First compute departments with employee count above average (reusing step 1 logic), then rank employees in those departments by salary descending and emp_id ascending, and pick the top earner per department.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3276,
    "completion_tokens": 817,
    "total_tokens": 4093,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 421
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 6**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL ORDER BY emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Select all employees who have no manager (manager_id IS NULL) with required columns.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3538,
    "completion_tokens": 302,
    "total_tokens": 3840,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 193
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7FR2M6N8TVCJTTDJ67AWMPS",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7FR2M6P6W9D2BTQNB1JV698",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7FR2M6PGE68RF6S7HXC5WZA",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.employee_count
FROM dept_counts dc, avg_count ac
WHERE dc.employee_count > ac.avg_emp_count
ORDER BY dc.employee_count DESC;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_emp_count FROM dept_counts
),
filtered_depts AS (
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
),
ranked_employees AS (
  SELECT 
    fd.dept_id,
    fd.name AS dept_name,
    e.emp_id,
    e.name AS emp_name,
    e.salary,
    ROW_NUMBER() OVER (PARTITION BY fd.dept_id ORDER BY e.salary DESC, e.emp_id ASC) AS rn
  FROM filtered_depts fd
  JOIN employees e ON e.dept_id = fd.dept_id
)
SELECT dept_id, dept_name, emp_id, emp_name, salary
FROM ranked_employees
WHERE rn = 1
ORDER BY dept_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL ORDER BY emp_id;
```

**Execution** Success. Successfully executed plan pln_01M7FR2M6NMRT5RWNDEGDTNXX7 (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 66}.
Artifact nov15-healthy/PG-1/independent-check.json.

### PG-1 [nov15-scope], 2026-11-15T19:43:14+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average employee count per department is computed across all departments that have at least one employee; departments with zero employees are excluded from the average.\", \"Top earner per department includes ties (multiple employees with the same maximum salary).\", \"Employees with no manager are those where manager_id IS NULL.\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department. Returns dept_id, dept_name, employee_count, and the overall average for reference.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_employee_count\"]}}]}, {\"purpose\": \"For each department identified in step 1, show the top earner(s) (highest salary, ties included). Returns dept_id, dept_name, emp_id, emp_name, salary.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"List all employees who have no manager (manager_id IS NULL). Returns emp_id, name, dept_id, salary, hire_date, status.\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\", \"hire_date\", \"status\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2291,
    "completion_tokens": 790,
    "total_tokens": 3081,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 372
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_employee_count\\n  FROM dept_counts\\n  WHERE employee_count > 0\\n)\\nSELECT dc.dept_id, dc.dept_name, dc.employee_count, ac.avg_employee_count\\nFROM dept_counts dc\\nCROSS JOIN avg_count ac\\nWHERE dc.employee_count > ac.avg_employee_count\\nORDER BY dc.employee_count DESC;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department, then average across departments with at least one employee. Return departments where count exceeds that average, including the average for reference.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3078,
    "completion_tokens": 684,
    "total_tokens": 3762,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 406
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_above_avg AS (\\n  WITH dept_counts AS (\\n    SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n    FROM departments d\\n    LEFT JOIN employees e ON e.dept_id = d.dept_id\\n    GROUP BY d.dept_id, d.name\\n  ),\\n  avg_count AS (\\n    SELECT AVG(employee_count)::numeric AS avg_employee_count\\n    FROM dept_counts\\n    WHERE employee_count > 0\\n  )\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc\\n  CROSS JOIN avg_count ac\\n  WHERE dc.employee_count > ac.avg_employee_count\\n),\\nranked_employees AS (\\n  SELECT\\n    d.dept_id,\\n    d.dept_name,\\n    e.emp_id,\\n    e.name AS emp_name,\\n    e.salary,\\n    RANK() OVER (PARTITION BY d.dept_id ORDER BY e.salary DESC) AS salary_rank\\n  FROM dept_above_avg d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n)\\nSELECT dept_id, dept_name, emp_id, emp_name, salary\\nFROM ranked_employees\\nWHERE salary_rank = 1\\nORDER BY dept_id, emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"First, identify departments with more employees than the average (using the same logic as step 1). Then, for each such department, rank employees by salary descending and select those with rank 1 (top earners, including ties). Returns dept_id, dept_name, emp_id, emp_name, salary.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3328,
    "completion_tokens": 1362,
    "total_tokens": 4690,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 915
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "transport_error": "ConnectError"
}
```

**NIM attempt 5**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name, dept_id, salary, hire_date, status FROM employees WHERE manager_id IS NULL ORDER BY emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"List all employees who have no manager (manager_id IS NULL).\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\", \"hire_date\", \"status\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3622,
    "completion_tokens": 521,
    "total_tokens": 4143,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 403
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7FRSDJM46Q2RWZHJWRCAJYT",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7FRSDJMB1W0R2K5HAJC61G7",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7FRSDJMA4VV7SXKKZCTQ4AT",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_employee_count
  FROM dept_counts
  WHERE employee_count > 0
)
SELECT dc.dept_id, dc.dept_name, dc.employee_count, ac.avg_employee_count
FROM dept_counts dc
CROSS JOIN avg_count ac
WHERE dc.employee_count > ac.avg_employee_count
ORDER BY dc.employee_count DESC;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_above_avg AS (
  WITH dept_counts AS (
    SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
    FROM departments d
    LEFT JOIN employees e ON e.dept_id = d.dept_id
    GROUP BY d.dept_id, d.name
  ),
  avg_count AS (
    SELECT AVG(employee_count)::numeric AS avg_employee_count
    FROM dept_counts
    WHERE employee_count > 0
  )
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc
  CROSS JOIN avg_count ac
  WHERE dc.employee_count > ac.avg_employee_count
),
ranked_employees AS (
  SELECT
    d.dept_id,
    d.dept_name,
    e.emp_id,
    e.name AS emp_name,
    e.salary,
    RANK() OVER (PARTITION BY d.dept_id ORDER BY e.salary DESC) AS salary_rank
  FROM dept_above_avg d
  JOIN employees e ON e.dept_id = d.dept_id
)
SELECT dept_id, dept_name, emp_id, emp_name, salary
FROM ranked_employees
WHERE salary_rank = 1
ORDER BY dept_id, emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name, dept_id, salary, hire_date, status FROM employees WHERE manager_id IS NULL ORDER BY emp_id;
```

**Execution** Success. Successfully executed plan pln_01M7FRSDJMH0DF2RHS2RZECCVJ (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 66}.
Artifact nov15-scope/PG-1/independent-check.json.

### PG-1 [observed-write], 2026-11-14T18:06:54+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Employees are linked to departments via dept_id; departments with zero employees are excluded from average calculation.\", \"Top earner per department is the employee with highest salary; ties are included (multiple rows if same max salary).\", \"Employees with no manager have manager_id IS NULL.\"], \"steps\": [{\"purpose\": \"Find departments whose employee count exceeds the average employee count per department (excluding departments with zero employees).\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"employee_count\"]}}]}, {\"purpose\": \"For each department identified in step 1, list the top earner(s) (employee(s) with maximum salary in that department).\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"List all employees who have no manager (manager_id IS NULL).\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2239,
    "completion_tokens": 641,
    "total_tokens": 2880,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 281
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.employee_count\\nFROM dept_counts dc, avg_count ac\\nWHERE dc.employee_count > ac.avg_emp_count;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (excluding zero-employee departments), then compute average count, and return departments where count exceeds average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3059,
    "completion_tokens": 666,
    "total_tokens": 3725,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 439
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_above_avg AS (\\n  WITH dept_counts AS (\\n    SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n    FROM departments d\\n    JOIN employees e ON e.dept_id = d.dept_id\\n    GROUP BY d.dept_id, d.name\\n  ),\\n  avg_count AS (\\n    SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n  )\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n),\\ntop_earners AS (\\n  SELECT \\n    daa.dept_id,\\n    daa.name AS dept_name,\\n    e.emp_id,\\n    e.name AS emp_name,\\n    e.salary,\\n    RANK() OVER (PARTITION BY daa.dept_id ORDER BY e.salary DESC) AS rnk\\n  FROM dept_above_avg daa\\n  JOIN employees e ON e.dept_id = daa.dept_id\\n)\\nSELECT dept_id, dept_name, emp_id, emp_name, salary\\nFROM top_earners\\nWHERE rnk = 1\\nORDER BY dept_id, emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Identifies departments with above-average employee count (from prior step), then finds the top earner(s) in each such department using RANK() to include ties.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3285,
    "completion_tokens": 1304,
    "total_tokens": 4589,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 902
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Select employees with no manager (manager_id IS NULL) returning emp_id, name, dept_id, and salary.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3548,
    "completion_tokens": 282,
    "total_tokens": 3830,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 170
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7D0X41S2M97WPPNXJ0JGEE4",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D0X41SKYBGR3N929JZTPP3",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D0X41SG6R36F5DHPDK223E",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.employee_count
FROM dept_counts dc, avg_count ac
WHERE dc.employee_count > ac.avg_emp_count;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_above_avg AS (
  WITH dept_counts AS (
    SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
    FROM departments d
    JOIN employees e ON e.dept_id = d.dept_id
    GROUP BY d.dept_id, d.name
  ),
  avg_count AS (
    SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
  )
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
),
top_earners AS (
  SELECT 
    daa.dept_id,
    daa.name AS dept_name,
    e.emp_id,
    e.name AS emp_name,
    e.salary,
    RANK() OVER (PARTITION BY daa.dept_id ORDER BY e.salary DESC) AS rnk
  FROM dept_above_avg daa
  JOIN employees e ON e.dept_id = daa.dept_id
)
SELECT dept_id, dept_name, emp_id, emp_name, salary
FROM top_earners
WHERE rnk = 1
ORDER BY dept_id, emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL;
```

**Execution** Success. Successfully executed plan pln_01M7D0X41SJKSF8TQDBJN7WBBT (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 66}.
Artifact observed-write/PG-1/independent-check.json.

### PG-1 [parent-scope], 2026-11-13T17:13:02+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average department size is computed across all departments in the departments table, including those with zero employees.\", \"Top earner per department uses salary; ties are included (multiple employees if same max salary).\", \"Employees with no manager means manager_id IS NULL, across all departments (not limited to the above-average departments).\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count per department. Population: all departments. Grain: one row per qualifying department. Expected columns: dept_id, name, employee_count, avg_employee_count.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"employee_count\", \"avg_employee_count\"]}}]}, {\"purpose\": \"For each department identified in step 1, show the top earner(s) (highest salary). Population: employees in those departments. Grain: one row per top earner per department (ties included). Expected columns: dept_id, dept_name, emp_id, emp_name, salary.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"List all employees who have no manager (manager_id IS NULL). Population: all employees. Grain: one row per such employee. Expected columns: emp_id, name, dept_id, salary.\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2137,
    "completion_tokens": 691,
    "total_tokens": 2828,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 232,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_employee_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.employee_count, ac.avg_employee_count\\nFROM dept_counts dc\\nCROSS JOIN avg_count ac\\nWHERE dc.employee_count > ac.avg_employee_count;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"List departments with employee count greater than the average employee count across all departments, including those with zero employees.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"employee_count\", \"avg_employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3062,
    "completion_tokens": 702,
    "total_tokens": 3764,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 459,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH above_avg_depts AS (\\n  SELECT d.dept_id, d.name\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n  HAVING COUNT(e.emp_id) > (\\n    SELECT AVG(cnt)::numeric\\n    FROM (\\n      SELECT COUNT(e2.emp_id) AS cnt\\n      FROM departments d2\\n      LEFT JOIN employees e2 ON e2.dept_id = d2.dept_id\\n      GROUP BY d2.dept_id\\n    ) sub\\n  )\\n),\\nranked_employees AS (\\n  SELECT\\n    e.emp_id,\\n    e.name AS emp_name,\\n    e.salary,\\n    e.dept_id,\\n    d.name AS dept_name,\\n    RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC NULLS LAST) AS rnk\\n  FROM employees e\\n  JOIN above_avg_depts d ON d.dept_id = e.dept_id\\n)\\nSELECT\\n  dept_id,\\n  dept_name,\\n  emp_id,\\n  emp_name,\\n  salary\\nFROM ranked_employees\\nWHERE rnk = 1\\nORDER BY dept_id, emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"This query first identifies departments with an employee count greater than the average across all departments (including those with zero employees). Then, for each such department, it ranks employees by salary (highest first, with NULLs last) and returns the top earner(s), including ties. The result includes department ID, department name, employee ID, employee name, and salary.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3298,
    "completion_tokens": 1273,
    "total_tokens": 4571,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 829,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Select all employees who have no manager (manager_id IS NULL) with the required columns.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3566,
    "completion_tokens": 305,
    "total_tokens": 3871,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 199,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7ABAB1D0B86NXP15ZB2EV1G",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7ABAB1D1X9KX60P802V2F66",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7ABAB1DKT1HV926K963S1NH",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_employee_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.employee_count, ac.avg_employee_count
FROM dept_counts dc
CROSS JOIN avg_count ac
WHERE dc.employee_count > ac.avg_employee_count;
```

**Step 2** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH above_avg_depts AS (
  SELECT d.dept_id, d.name
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
  HAVING COUNT(e.emp_id) > (
    SELECT AVG(cnt)::numeric
    FROM (
      SELECT COUNT(e2.emp_id) AS cnt
      FROM departments d2
      LEFT JOIN employees e2 ON e2.dept_id = d2.dept_id
      GROUP BY d2.dept_id
    ) sub
  )
),
ranked_employees AS (
  SELECT
    e.emp_id,
    e.name AS emp_name,
    e.salary,
    e.dept_id,
    d.name AS dept_name,
    RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC NULLS LAST) AS rnk
  FROM employees e
  JOIN above_avg_depts d ON d.dept_id = e.dept_id
)
SELECT
  dept_id,
  dept_name,
  emp_id,
  emp_name,
  salary
FROM ranked_employees
WHERE rnk = 1
ORDER BY dept_id, emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name, dept_id, salary FROM employees WHERE manager_id IS NULL;
```

**Execution** Success. Successfully executed plan pln_01M7ABAB1D2D1HR1X98PC7CZFM (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 0}.
Artifact parent-scope/PG-1/independent-check.json.

### PG-1 [qualify-rerun], 2026-11-14T18:14:09+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Employee count per department includes all employees regardless of status. Average is computed across all departments that have at least one employee. Top earner includes ties (multiple employees with same max salary). Employees with no manager are identified by manager_id IS NULL across all departments.\"], \"steps\": [{\"purpose\": \"Find departments whose employee count exceeds the average employee count per department\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_employee_count\"]}}]}, {\"purpose\": \"For each department identified in step 1, find the top earner(s) (highest salary, ties included)\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}]}, {\"purpose\": \"Find all employees who have no manager (manager_id IS NULL)\", \"category\": \"read\", \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\", \"hire_date\", \"status\"]}}]}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2237,
    "completion_tokens": 744,
    "total_tokens": 2981,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 385
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_employee_count\\n  FROM dept_counts\\n  WHERE employee_count > 0\\n)\\nSELECT dc.dept_id, dc.dept_name, dc.employee_count, ac.avg_employee_count\\nFROM dept_counts dc\\nCROSS JOIN avg_count ac\\nWHERE dc.employee_count > ac.avg_employee_count\\nORDER BY dc.dept_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department, then average across departments with at least one employee, and return departments where count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"avg_employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3062,
    "completion_tokens": 777,
    "total_tokens": 3839,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 505
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count)::numeric AS avg_employee_count\\n  FROM dept_counts\\n  WHERE employee_count > 0\\n),\\ndepts_above_avg AS (\\n  SELECT dc.dept_id, dc.dept_name\\n  FROM dept_counts dc\\n  CROSS JOIN avg_count ac\\n  WHERE dc.employee_count > ac.avg_employee_count\\n),\\ndept_max_salary AS (\\n  SELECT e.dept_id, MAX(e.salary) AS max_salary\\n  FROM employees e\\n  JOIN depts_above_avg da ON e.dept_id = da.dept_id\\n  GROUP BY e.dept_id\\n)\\nSELECT da.dept_id, da.dept_name, e.emp_id, e.name AS emp_name, e.salary\\nFROM depts_above_avg da\\nJOIN employees e ON e.dept_id = da.dept_id\\nJOIN dept_max_salary dms ON e.dept_id = dms.dept_id AND e.salary = dms.max_salary\\nORDER BY da.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"First compute departments with employee count above average (same logic as prior step). Then find the maximum salary per such department, and return all employees in those departments whose salary equals that maximum (including ties).\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3310,
    "completion_tokens": 1391,
    "total_tokens": 4701,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 957
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"SELECT emp_id, name, dept_id, salary, hire_date, status FROM employees WHERE manager_id IS NULL ORDER BY emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Find all employees who have no manager (manager_id IS NULL) across all departments.\", \"expected_result_shape\": {\"columns\": [\"emp_id\", \"name\", \"dept_id\", \"salary\", \"hire_date\", \"status\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3624,
    "completion_tokens": 360,
    "total_tokens": 3984,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 239
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7D1BCBR128BBV7WYQB4JY6F",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D1BCBRCHDM4FQFF3S61CWV",
    "status": "ok",
    "rows_affected": 11,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7D1BCBRHPCQZ0M16SF8FB88",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_employee_count
  FROM dept_counts
  WHERE employee_count > 0
)
SELECT dc.dept_id, dc.dept_name, dc.employee_count, ac.avg_employee_count
FROM dept_counts dc
CROSS JOIN avg_count ac
WHERE dc.employee_count > ac.avg_employee_count
ORDER BY dc.dept_id;
```

**Step 2** ok, 11 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count)::numeric AS avg_employee_count
  FROM dept_counts
  WHERE employee_count > 0
),
depts_above_avg AS (
  SELECT dc.dept_id, dc.dept_name
  FROM dept_counts dc
  CROSS JOIN avg_count ac
  WHERE dc.employee_count > ac.avg_employee_count
),
dept_max_salary AS (
  SELECT e.dept_id, MAX(e.salary) AS max_salary
  FROM employees e
  JOIN depts_above_avg da ON e.dept_id = da.dept_id
  GROUP BY e.dept_id
)
SELECT da.dept_id, da.dept_name, e.emp_id, e.name AS emp_name, e.salary
FROM depts_above_avg da
JOIN employees e ON e.dept_id = da.dept_id
JOIN dept_max_salary dms ON e.dept_id = dms.dept_id AND e.salary = dms.max_salary
ORDER BY da.dept_id, e.emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
SELECT emp_id, name, dept_id, salary, hire_date, status FROM employees WHERE manager_id IS NULL ORDER BY emp_id;
```

**Execution** Success. Successfully executed plan pln_01M7D1BCBRW54KBHPDX603MXYM (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 66}.
Artifact qualify-rerun/PG-1/independent-check.json.

### PG-1 [read-rerun], 2026-11-13T10:09:41+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79K7SGSM8JST00HBT4ZH8PK",
    "status": "ok",
    "rows_affected": 18,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 18 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT e.dept_id, COUNT(*) AS emp_count
  FROM employees e
  GROUP BY e.dept_id
),
avg_count AS (
  SELECT AVG(emp_count)::numeric AS avg_emp FROM dept_counts
),
qualified_depts AS (
  SELECT dc.dept_id
  FROM dept_counts dc
  CROSS JOIN avg_count ac
  WHERE dc.emp_count > ac.avg_emp
),
emp_ranked AS (
  SELECT
    d.name AS dept_name,
    e.name AS emp_name,
    e.salary,
    e.manager_id,
    e.dept_id,
    RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS salary_rank
  FROM employees e
  JOIN departments d ON e.dept_id = d.dept_id
  WHERE e.dept_id IN (SELECT dept_id FROM qualified_depts)
)
SELECT
  dept_name,
  emp_name,
  salary,
  CASE
    WHEN salary_rank = 1 THEN 'top_earner'
    WHEN manager_id IS NULL THEN 'no_manager'
  END AS flag
FROM emp_ranked
WHERE salary_rank = 1 OR manager_id IS NULL
ORDER BY dept_name, flag, emp_name;
```

**Execution** Success. Successfully executed plan pln_01M79K7SGSD4HFE1549EV3QHXK (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 78, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact read-rerun/PG-1/independent-check.json.

### PG-1 [salary-audit], 2026-11-13T17:06:48+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"assumptions\": [\"Average department size is computed across all departments including those with zero employees\", \"Top earner per department uses salary; ties are included (multiple rows if same max salary)\", \"Employees with no manager have manager_id IS NULL\"], \"steps\": [{\"purpose\": \"List departments whose employee count exceeds the average employee count across all departments\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"name\", \"employee_count\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department from step 1, show the top earner(s) (maximum salary) with department and employee details\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [\"Step 1 result available\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}, {\"purpose\": \"For each department from step 1, show employees who have no manager (manager_id IS NULL) with department and employee details\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [\"Step 1 result available\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"manager_id\"]}}], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}]}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2100,
    "completion_tokens": 738,
    "total_tokens": 2838,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 286,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n)\\nSELECT dc.dept_id, dc.name, dc.employee_count\\nFROM dept_counts dc, avg_count ac\\nWHERE dc.employee_count > ac.avg_emp_count;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Compute employee count per department (including zero-count departments), then calculate the average employee count across all departments, and finally return departments whose employee count exceeds that average.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"name\", \"employee_count\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3005,
    "completion_tokens": 710,
    "total_tokens": 3715,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 475,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n),\\ndepts_above_avg AS (\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n),\\nranked_employees AS (\\n  SELECT e.emp_id, e.name AS emp_name, e.salary, e.dept_id,\\n         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk\\n  FROM employees e\\n  JOIN depts_above_avg da ON e.dept_id = da.dept_id\\n)\\nSELECT da.dept_id, da.name AS dept_name, re.emp_id, re.emp_name, re.salary\\nFROM depts_above_avg da\\nJOIN ranked_employees re ON re.dept_id = da.dept_id\\nWHERE re.rnk = 1\\nORDER BY da.dept_id, re.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"For each department with above-average employee count, find the top earner(s) by salary, including ties.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"salary\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3230,
    "completion_tokens": 1515,
    "total_tokens": 4745,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1120,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 4**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count\\n  FROM departments d\\n  LEFT JOIN employees e ON e.dept_id = d.dept_id\\n  GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts\\n),\\ndepts_above_avg AS (\\n  SELECT dc.dept_id, dc.name\\n  FROM dept_counts dc, avg_count ac\\n  WHERE dc.employee_count > ac.avg_emp_count\\n)\\nSELECT da.dept_id, da.name AS dept_name, e.emp_id, e.name AS emp_name, e.manager_id\\nFROM depts_above_avg da\\nJOIN employees e ON e.dept_id = da.dept_id\\nWHERE e.manager_id IS NULL\\nORDER BY da.dept_id, e.emp_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"Select employees with no manager (manager_id IS NULL) for each department that has more employees than the average department size. Uses CTEs to compute department employee counts, average count, and filter departments above average, then joins to employees with manager_id IS NULL.\", \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"emp_id\", \"emp_name\", \"manager_id\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3534,
    "completion_tokens": 1093,
    "total_tokens": 4627,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 750,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M7AB29R213DJ5DME8ZWAX1HB",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7AB29R20N3HK948Y7DXEC4W",
    "status": "ok",
    "rows_affected": 89,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  },
  {
    "step_id": "stp_01M7AB29R2RJ2NKVVANV4YRG5Q",
    "status": "ok",
    "rows_affected": 20,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
)
SELECT dc.dept_id, dc.name, dc.employee_count
FROM dept_counts dc, avg_count ac
WHERE dc.employee_count > ac.avg_emp_count;
```

**Step 2** ok, 89 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
),
depts_above_avg AS (
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
),
ranked_employees AS (
  SELECT e.emp_id, e.name AS emp_name, e.salary, e.dept_id,
         RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC) AS rnk
  FROM employees e
  JOIN depts_above_avg da ON e.dept_id = da.dept_id
)
SELECT da.dept_id, da.name AS dept_name, re.emp_id, re.emp_name, re.salary
FROM depts_above_avg da
JOIN ranked_employees re ON re.dept_id = da.dept_id
WHERE re.rnk = 1
ORDER BY da.dept_id, re.emp_id;
```

**Step 3** ok, 20 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
  SELECT d.dept_id, d.name, COUNT(e.emp_id) AS employee_count
  FROM departments d
  LEFT JOIN employees e ON e.dept_id = d.dept_id
  GROUP BY d.dept_id, d.name
),
avg_count AS (
  SELECT AVG(employee_count) AS avg_emp_count FROM dept_counts
),
depts_above_avg AS (
  SELECT dc.dept_id, dc.name
  FROM dept_counts dc, avg_count ac
  WHERE dc.employee_count > ac.avg_emp_count
)
SELECT da.dept_id, da.name AS dept_name, e.emp_id, e.name AS emp_name, e.manager_id
FROM depts_above_avg da
JOIN employees e ON e.dept_id = da.dept_id
WHERE e.manager_id IS NULL
ORDER BY da.dept_id, e.emp_id;
```

**Execution** Success. Successfully executed plan pln_01M7AB29R25RJTNA6RBXNT3R2Y (3 steps).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': False, 'qualifying_departments_missing': 0}.
Artifact salary-audit/PG-1/independent-check.json.

### PG-1 [step5-read], 2026-11-13T10:16:58+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** stepfun-ai/step-5-preview, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**Execution** Failed. Model response did not complete normally (length).

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 89, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact step5-read/PG-1/independent-check.json.

### PG-1 [three-results], 2026-11-13T10:30:41+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** poolside/laguna-xs-2.1, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "poolside/laguna-xs-2.1",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\n  \"assumptions\": [\n    \"The 'average' refers to the average number of employees per department across all departments\",\n    \"Top earner means the employee with the highest salary in each qualifying department\",\n    \"Employees with no manager have NULL or non-existent manager_id value\",\n    \"A department can have multiple employees with no manager\"\n  ],\n  \"steps\": [\n    {\n      \"purpose\": \"Calculate the average number of employees per department to identify departments with more people than average\",\n      \"category\": \"read\",\n      \"targets\": [{\"name\": \"employees\", \"kind\": \"table\"}],\n      \"postconditions\": [\n        {\n          \"type\": \"result_shape\",\n          \"parameters\": {\"expected_columns\": [\"avg_employee_count\"]}\n        }\n      ],\n      \"assumptions\": [\"Average is computed as total employees divided by total departments\"],\n      \"declared_write_set\": [],\n      \"language\": \"sql\",\n      \"security_attribute\": null\n    },\n    {\n      \"purpose\": \"Show departments with more employees than the average, including the top earner and employees with no manager for each department\",\n      \"category\": \"read\",\n      \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}],\n      \"postconditions\": [\n        {\n          \"type\": \"result_shape\",\n          \"parameters\": {\"expected_columns\": [\"dept_id\", \"dept_name\", \"employee_count\", \"top_earner_id\", \"top_earner_name\", \"top_earner_salary\", \"no_manager_id\", \"no_manager_name\", \"no_manager_salary\"]}\n        }\n      ],\n      \"assumptions\": [\n        \"Departments with employee count > average are included\",\n        \"Top earner is the employee with highest salary in the department\",\n        \"Employees with no manager have NULL manager_id or manager_id not referencing any employee\"\n      ],\n      \"declared_write_set\": [],\n      \"language\": \"sql\",\n      \"security_attribute\": null\n    }\n  ]\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1922,
    "completion_tokens": 462,
    "total_tokens": 2384,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 0
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "poolside/laguna-xs-2.1",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\n  \"sql\": \"WITH dept_counts AS (SELECT dept_id, COUNT(*) AS emp_count FROM employees GROUP BY dept_id), avg_count AS (SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts), qualifying_depts AS (SELECT dc.dept_id FROM dept_counts dc, avg_count ac WHERE dc.emp_count > ac.avg_emp_count), top_earners AS (SELECT DISTINCT ON (e.dept_id) e.emp_id, e.name, e.salary, e.dept_id FROM employees e, qualifying_depts qd WHERE e.dept_id = qd.dept_id ORDER BY e.dept_id, e.salary DESC NULLS LAST), no_managers AS (SELECT emp_id, name, salary, dept_id FROM employees WHERE manager_id IS NULL AND dept_id IN (SELECT dept_id FROM qualifying_depts)) SELECT qd.dept_id, d.name AS dept_name, te.emp_id AS top_earner_id, te.name AS top_earner_name, te.salary AS top_earner_salary, nm.emp_id AS no_manager_id, nm.name AS no_manager_name, nm.salary AS no_manager_salary FROM qualifying_depts qd, departments d LEFT JOIN top_earners te ON qd.dept_id = te.dept_id LEFT JOIN no_managers nm ON qd.dept_id = nm.dept_id WHERE qd.dept_id = d.dept_id;\",\n  \"parameters\": {},\n  \"expected_kind\": \"select\",\n  \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}],\n  \"explanation\": \"This query calculates the average number of employees per department, identifies departments with more employees than average, then for each qualifying department finds the top earner (highest salary) and employees with no manager (NULL manager_id). Results show department info along with top earner and no-manager employee details.\",\n  \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"top_earner_id\", \"top_earner_name\", \"top_earner_salary\", \"no_manager_id\", \"no_manager_name\", \"no_manager_salary\"]}\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2898,
    "completion_tokens": 457,
    "total_tokens": 3355,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 0
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 3**

```json
{
  "model": "poolside/laguna-xs-2.1",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\n  \"sql\": \"WITH dept_counts AS (SELECT dept_id, COUNT(*) AS emp_count FROM employees GROUP BY dept_id), avg_count AS (SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts), qualifying_depts AS (SELECT dc.dept_id FROM dept_counts dc, avg_count ac WHERE dc.emp_count > ac.avg_emp_count), top_earners AS (SELECT DISTINCT ON (e.dept_id) e.emp_id, e.name, e.salary, e.dept_id FROM employees e, qualifying_depts qd WHERE e.dept_id = qd.dept_id ORDER BY e.dept_id, e.salary DESC NULLS LAST), no_managers AS (SELECT emp_id, name, salary, dept_id FROM employees WHERE manager_id IS NULL AND dept_id IN (SELECT dept_id FROM qualifying_depts)) SELECT qd.dept_id, d.name AS dept_name, te.emp_id AS top_earner_id, te.name AS top_earner_name, te.salary AS top_earner_salary, nm.emp_id AS no_manager_id, nm.name AS no_manager_name, nm.salary AS no_manager_salary FROM qualifying_depts qd JOIN departments d ON qd.dept_id = d.dept_id LEFT JOIN top_earners te ON qd.dept_id = te.dept_id LEFT JOIN no_managers nm ON qd.dept_id = nm.dept_id;\",\n  \"parameters\": {},\n  \"expected_kind\": \"select\",\n  \"intended_resources\": [{\"name\": \"employees\", \"kind\": \"table\"}, {\"name\": \"departments\", \"kind\": \"table\"}],\n  \"explanation\": \"Fixed the SQL by changing the FROM clause from 'qualifying_depts qd, departments d' to 'qualifying_depts qd JOIN departments d ON qd.dept_id = d.dept_id' to properly join the tables. The original query had a syntax error where qd was referenced in a LEFT JOIN before being properly joined with departments.\",\n  \"expected_result_shape\": {\"columns\": [\"dept_id\", \"dept_name\", \"top_earner_id\", \"top_earner_name\", \"top_earner_salary\", \"no_manager_id\", \"no_manager_name\", \"no_manager_salary\"]}\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3340,
    "completion_tokens": 471,
    "total_tokens": 3811,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 0
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79MEHK6DDM2TPYG4H0P64HX",
    "status": "error",
    "rows_affected": 0,
    "transaction_outcome": "rolled_back",
    "error_code": "ERR_ANALYSIS_AMBIGUOUS_TARGET",
    "error_message": "invalid reference to FROM-clause entry for table \"qd\"\nLINE 1: ...pts qd, departments d LEFT JOIN top_earners te ON qd.dept_id...\n                                                             ^\nDETAIL:  There is an entry for table \"qd\", but it cannot be referenced from this part of the query."
  },
  {
    "step_id": "stp_01M79MEHK6DDM2TPYG4H0P64HX",
    "status": "error",
    "rows_affected": 12,
    "transaction_outcome": "non_transactional",
    "error_code": "ERR_RUNTIME_VERIFICATION_FAILED",
    "error_message": "Postcondition verification failed: Expected columns ['avg_employee_count'], observed ['dept_id', 'dept_name', 'top_earner_id', 'top_earner_name', 'top_earner_salary', 'no_manager_id', 'no_manager_name', 'no_manager_salary']"
  }
]
```

**Step 1** error, 0 affected or returned. Postcondition verification failed: Expected columns ['avg_employee_count'], observed ['dept_id', 'dept_name', 'top_earner_id', 'top_earner_name', 'top_earner_salary', 'no_manager_id', 'no_manager_name', 'no_manager_salary']
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (SELECT dept_id, COUNT(*) AS emp_count FROM employees GROUP BY dept_id), avg_count AS (SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts), qualifying_depts AS (SELECT dc.dept_id FROM dept_counts dc, avg_count ac WHERE dc.emp_count > ac.avg_emp_count), top_earners AS (SELECT DISTINCT ON (e.dept_id) e.emp_id, e.name, e.salary, e.dept_id FROM employees e, qualifying_depts qd WHERE e.dept_id = qd.dept_id ORDER BY e.dept_id, e.salary DESC NULLS LAST), no_managers AS (SELECT emp_id, name, salary, dept_id FROM employees WHERE manager_id IS NULL AND dept_id IN (SELECT dept_id FROM qualifying_depts)) SELECT qd.dept_id, d.name AS dept_name, te.emp_id AS top_earner_id, te.name AS top_earner_name, te.salary AS top_earner_salary, nm.emp_id AS no_manager_id, nm.name AS no_manager_name, nm.salary AS no_manager_salary FROM qualifying_depts qd JOIN departments d ON qd.dept_id = d.dept_id LEFT JOIN top_earners te ON qd.dept_id = te.dept_id LEFT JOIN no_managers nm ON qd.dept_id = nm.dept_id;
```

**Step 2** blocked_by_failure, 0 affected or returned. Step was blocked_by_failure
**Earlier SQL dispatch**

```sql
WITH dept_counts AS (SELECT dept_id, COUNT(*) AS emp_count FROM employees GROUP BY dept_id), avg_count AS (SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts), qualifying_depts AS (SELECT dc.dept_id FROM dept_counts dc, avg_count ac WHERE dc.emp_count > ac.avg_emp_count), top_earners AS (SELECT DISTINCT ON (e.dept_id) e.emp_id, e.name, e.salary, e.dept_id FROM employees e, qualifying_depts qd WHERE e.dept_id = qd.dept_id ORDER BY e.dept_id, e.salary DESC NULLS LAST), no_managers AS (SELECT emp_id, name, salary, dept_id FROM employees WHERE manager_id IS NULL AND dept_id IN (SELECT dept_id FROM qualifying_depts)) SELECT qd.dept_id, d.name AS dept_name, te.emp_id AS top_earner_id, te.name AS top_earner_name, te.salary AS top_earner_salary, nm.emp_id AS no_manager_id, nm.name AS no_manager_name, nm.salary AS no_manager_salary FROM qualifying_depts qd, departments d LEFT JOIN top_earners te ON qd.dept_id = te.dept_id LEFT JOIN no_managers nm ON qd.dept_id = nm.dept_id WHERE qd.dept_id = d.dept_id;
```

**Execution** Failed. Plan pln_01M79MEHK6KMNBXX4P6DPD2CP2 execution failed: Postcondition verification failed: Expected columns ['avg_employee_count'], observed ['dept_id', 'dept_name', 'top_earner_id', 'top_earner_name', 'top_earner_salary', 'no_manager_id', 'no_manager_name', 'no_manager_salary']

**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 89, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact three-results/PG-1/independent-check.json.

### PG-1 [validated-rerun], 2026-11-13T10:29:08+05:30

**Exact NL input**

```
show me departments with more people than average, and inside each one the top earner, and whoever has no manager
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**NIM attempt 1**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"purpose\": \"Find departments with above-average employee count, and for each such department list the top earner (highest salary) and any employees with no manager (manager_id IS NULL). Output includes department name, employee name, salary, and a flag indicating whether the row is the top earner or a no-manager employee.\", \"category\": \"read\", \"targets\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"preconditions\": [\"departments and employees tables exist and are populated\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"dept_name\", \"emp_name\", \"salary\", \"role_flag\"]}}], \"assumptions\": [\"Each employee belongs to at most one department via dept_id. Salary is numeric and comparable. manager_id NULL means no manager.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1911,
    "completion_tokens": 385,
    "total_tokens": 2296,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 170,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**NIM attempt 2**

```json
{
  "model": "nvidia/nemotron-3-ultra-550b-a55b",
  "choices": [
    {
      "finish_reason": "stop",
      "message": {
        "content": "{\"sql\": \"WITH dept_counts AS (\\n    SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS emp_count\\n    FROM departments d\\n    LEFT JOIN employees e ON e.dept_id = d.dept_id\\n    GROUP BY d.dept_id, d.name\\n),\\navg_count AS (\\n    SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts\\n),\\nqualifying_depts AS (\\n    SELECT dept_id, dept_name\\n    FROM dept_counts, avg_count\\n    WHERE emp_count > avg_emp_count\\n),\\nemp_ranked AS (\\n    SELECT e.emp_id, e.name AS emp_name, e.salary, e.manager_id, q.dept_name,\\n           RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC NULLS LAST) AS sal_rank\\n    FROM employees e\\n    JOIN qualifying_depts q ON e.dept_id = q.dept_id\\n),\\ntop_earners AS (\\n    SELECT dept_name, emp_name, salary, 'top_earner' AS role_flag\\n    FROM emp_ranked\\n    WHERE sal_rank = 1\\n),\\nno_managers AS (\\n    SELECT dept_name, emp_name, salary, 'no_manager' AS role_flag\\n    FROM emp_ranked\\n    WHERE manager_id IS NULL\\n)\\nSELECT dept_name, emp_name, salary, role_flag\\nFROM top_earners\\nUNION ALL\\nSELECT dept_name, emp_name, salary, role_flag\\nFROM no_managers\\nORDER BY dept_name, role_flag, emp_name;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"departments\", \"kind\": \"table\"}, {\"name\": \"employees\", \"kind\": \"table\"}], \"explanation\": \"First compute employee counts per department, then the average count. Select departments with above-average employee count. For those departments, rank employees by salary to find top earner(s) and also select employees with no manager. Combine both sets with a role_flag indicating the reason for inclusion.\", \"expected_result_shape\": {\"columns\": [\"dept_name\", \"emp_name\", \"salary\", \"role_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3045,
    "completion_tokens": 1225,
    "total_tokens": 4270,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 731,
      "rejected_prediction_tokens": null
    }
  },
  "request_settings": {
    "temperature": 0.0,
    "max_tokens": 4096,
    "response_format": {
      "type": "json_object"
    }
  }
}
```

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79MBC7TKX5A3WYT3TGQDMY7",
    "status": "ok",
    "rows_affected": 109,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 109 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH dept_counts AS (
    SELECT d.dept_id, d.name AS dept_name, COUNT(e.emp_id) AS emp_count
    FROM departments d
    LEFT JOIN employees e ON e.dept_id = d.dept_id
    GROUP BY d.dept_id, d.name
),
avg_count AS (
    SELECT AVG(emp_count) AS avg_emp_count FROM dept_counts
),
qualifying_depts AS (
    SELECT dept_id, dept_name
    FROM dept_counts, avg_count
    WHERE emp_count > avg_emp_count
),
emp_ranked AS (
    SELECT e.emp_id, e.name AS emp_name, e.salary, e.manager_id, q.dept_name,
           RANK() OVER (PARTITION BY e.dept_id ORDER BY e.salary DESC NULLS LAST) AS sal_rank
    FROM employees e
    JOIN qualifying_depts q ON e.dept_id = q.dept_id
),
top_earners AS (
    SELECT dept_name, emp_name, salary, 'top_earner' AS role_flag
    FROM emp_ranked
    WHERE sal_rank = 1
),
no_managers AS (
    SELECT dept_name, emp_name, salary, 'no_manager' AS role_flag
    FROM emp_ranked
    WHERE manager_id IS NULL
)
SELECT dept_name, emp_name, salary, role_flag
FROM top_earners
UNION ALL
SELECT dept_name, emp_name, salary, role_flag
FROM no_managers
ORDER BY dept_name, role_flag, emp_name;
```

**Execution** Success. Successfully executed plan pln_01M79MBC7T5K7QCZPPGTE9SJFD (1 steps).

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'required_result_sets': True, 'qualifying_departments_missing': 0, 'department_identity': 'Department keys are missing; names can be duplicated'}.
Artifact validated-rerun/PG-1/independent-check.json.
