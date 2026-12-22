# PG-4 attempts

### PG-4 [audit-identities], 2026-11-13T17:24:17+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 orders (most recent first) side by side with the day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days relative to the maximum order date in the orders table.\", \"category\": \"read\", \"targets\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"preconditions\": [\"orders table has order_date and cust_id columns\", \"customers table has cust_id and name columns\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"customer_name\", \"order_date_1\", \"order_date_2\", \"order_date_3\", \"gap_1_2_days\", \"gap_2_3_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"Maximum order date in orders table is used as anchor for 90-day inactivity window\", \"Order dates are not null\", \"Customers with fewer than 2 orders are excluded\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2156,
    "completion_tokens": 888,
    "total_tokens": 3044,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 627,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT\\n    o.cust_id,\\n    o.order_date,\\n    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered AS (\\n  SELECT cust_id\\n  FROM ranked_orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT\\n    ro.cust_id,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order_date_1,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order_date_2,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order_date_3\\n  FROM ranked_orders ro\\n  JOIN filtered f ON ro.cust_id = f.cust_id\\n  WHERE ro.rn <= 3\\n  GROUP BY ro.cust_id\\n),\\nmax_date AS (\\n  SELECT MAX(order_date) AS max_order_date FROM orders\\n)\\nSELECT\\n  p.cust_id,\\n  c.name AS customer_name,\\n  p.order_date_1,\\n  p.order_date_2,\\n  p.order_date_3,\\n  (p.order_date_1 - p.order_date_2) AS gap_1_2_days,\\n  (p.order_date_2 - p.order_date_3) AS gap_2_3_days,\\n  CASE WHEN (md.max_order_date - p.order_date_1) > 90 THEN true ELSE false END AS inactive_90d_flag\\nFROM pivoted p\\nJOIN customers c ON p.cust_id = c.cust_id\\nCROSS JOIN max_date md\\nORDER BY p.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"explanation\": \"For each customer with at least 2 orders, retrieve their last 3 order dates (most recent first), compute day gaps between consecutive orders, and flag if the most recent order is older than 90 days relative to the maximum order date in the orders table.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"customer_name\", \"order_date_1\", \"order_date_2\", \"order_date_3\", \"gap_1_2_days\", \"gap_2_3_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3148,
    "completion_tokens": 1784,
    "total_tokens": 4932,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1226,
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
    "step_id": "stp_01M7AC37EPHVKJX2BQE3NW7XEC",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT
    o.cust_id,
    o.order_date,
    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered AS (
  SELECT cust_id
  FROM ranked_orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT
    ro.cust_id,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order_date_1,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order_date_2,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order_date_3
  FROM ranked_orders ro
  JOIN filtered f ON ro.cust_id = f.cust_id
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
),
max_date AS (
  SELECT MAX(order_date) AS max_order_date FROM orders
)
SELECT
  p.cust_id,
  c.name AS customer_name,
  p.order_date_1,
  p.order_date_2,
  p.order_date_3,
  (p.order_date_1 - p.order_date_2) AS gap_1_2_days,
  (p.order_date_2 - p.order_date_3) AS gap_2_3_days,
  CASE WHEN (md.max_order_date - p.order_date_1) > 90 THEN true ELSE false END AS inactive_90d_flag
FROM pivoted p
JOIN customers c ON p.cust_id = c.cust_id
CROSS JOIN max_date md
ORDER BY p.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7AC37EPYT5XHRNDGDV6S3T2 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact audit-identities/PG-4/independent-check.json.

### PG-4 [audit-postcondition], 2026-11-14T18:04:38+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"Retrieve each customer with at least 2 orders, showing their last 3 orders (most recent first) side by side with the day gaps between consecutive orders, and a flag indicating if the customer has not ordered in the last 90 days.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders.order_date is not null for relevant rows\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"cust_name\", \"order1_id\", \"order1_date\", \"order1_total\", \"order2_id\", \"order2_date\", \"order2_total\", \"order3_id\", \"order3_date\", \"order3_total\", \"gap1_days\", \"gap2_days\", \"inactive_90_flag\"]}}], \"assumptions\": [\"Current date anchor is CURRENT_DATE for 90-day inactivity check.\", \"Order dates are unique per customer; if ties exist, row_number ordering is deterministic by order_id.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2253,
    "completion_tokens": 1059,
    "total_tokens": 3312,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 793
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT\\n    o.cust_id,\\n    o.order_id,\\n    o.order_date,\\n    o.total,\\n    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn\\n  FROM orders o\\n),\\nfiltered_customers AS (\\n  SELECT cust_id\\n  FROM ranked_orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT\\n    c.cust_id,\\n    c.name AS cust_name,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.total END) AS order1_total,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.total END) AS order2_total,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.total END) AS order3_total\\n  FROM customers c\\n  JOIN filtered_customers fc ON c.cust_id = fc.cust_id\\n  LEFT JOIN ranked_orders ro ON c.cust_id = ro.cust_id AND ro.rn <= 3\\n  GROUP BY c.cust_id, c.name\\n)\\nSELECT\\n  p.cust_id,\\n  p.cust_name,\\n  p.order1_id,\\n  p.order1_date,\\n  p.order1_total,\\n  p.order2_id,\\n  p.order2_date,\\n  p.order2_total,\\n  p.order3_id,\\n  p.order3_date,\\n  p.order3_total,\\n  (p.order1_date - p.order2_date) AS gap1_days,\\n  (p.order2_date - p.order3_date) AS gap2_days,\\n  CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_flag\\nFROM pivoted p\\nORDER BY p.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve each customer with at least 2 orders, show their last 3 orders side by side with day gaps between consecutive orders, and flag customers inactive for 90 days. Uses window functions to rank orders per customer, filters to customers with >=2 orders, pivots the top 3 orders via conditional aggregation, computes gaps as date differences, and sets inactive flag based on most recent order date relative to CURRENT_DATE.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"cust_name\", \"order1_id\", \"order1_date\", \"order1_total\", \"order2_id\", \"order2_date\", \"order2_total\", \"order3_id\", \"order3_date\", \"order3_total\", \"gap1_days\", \"gap2_days\", \"inactive_90_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3168,
    "completion_tokens": 1895,
    "total_tokens": 5063,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1122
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
    "step_id": "stp_01M7D0T2CDT65WHZ497FQPPN1Q",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT
    o.cust_id,
    o.order_id,
    o.order_date,
    o.total,
    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn
  FROM orders o
),
filtered_customers AS (
  SELECT cust_id
  FROM ranked_orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT
    c.cust_id,
    c.name AS cust_name,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
    MAX(CASE WHEN ro.rn = 1 THEN ro.total END) AS order1_total,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
    MAX(CASE WHEN ro.rn = 2 THEN ro.total END) AS order2_total,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date,
    MAX(CASE WHEN ro.rn = 3 THEN ro.total END) AS order3_total
  FROM customers c
  JOIN filtered_customers fc ON c.cust_id = fc.cust_id
  LEFT JOIN ranked_orders ro ON c.cust_id = ro.cust_id AND ro.rn <= 3
  GROUP BY c.cust_id, c.name
)
SELECT
  p.cust_id,
  p.cust_name,
  p.order1_id,
  p.order1_date,
  p.order1_total,
  p.order2_id,
  p.order2_date,
  p.order2_total,
  p.order3_id,
  p.order3_date,
  p.order3_total,
  (p.order1_date - p.order2_date) AS gap1_days,
  (p.order2_date - p.order3_date) AS gap2_days,
  CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_flag
FROM pivoted p
ORDER BY p.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7D0T2CD5ZX8E7CG44QQP8ZX (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact audit-postcondition/PG-4/independent-check.json.

### PG-4 [baseline-live], 2026-11-13T10:05:57+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79K0SYCK91Q0GP4VQYP8MMF",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, o.order_date, o.order_id,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn
  FROM orders o
),
customer_order_counts AS (
  SELECT cust_id, COUNT(*) AS order_cnt
  FROM orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT ro.cust_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date
  FROM ranked_orders ro
  JOIN customer_order_counts coc ON ro.cust_id = coc.cust_id
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
),
anchor AS (
  SELECT max(order_date) AS max_order_date FROM orders
)
SELECT c.cust_id, c.name, c.email, c.country,
       p.order1_date, p.order2_date, p.order3_date,
       (p.order1_date - p.order2_date) AS gap1_days,
       (p.order2_date - p.order3_date) AS gap2_days,
       CASE WHEN p.order1_date < a.max_order_date - INTERVAL '90 days' THEN true ELSE false END AS inactive_flag
FROM pivoted p
JOIN customers c ON p.cust_id = c.cust_id
CROSS JOIN anchor a
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M79K0SYCBA9C627MFX2HZA8B (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact baseline-live/PG-4/independent-check.json.

### PG-4 [decomposed-rerun], 2026-11-13T10:35:44+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, retrieve their last 3 orders (most recent first) with gaps in days between consecutive orders, and flag customers whose most recent order is older than 90 days.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders table has order_date column\", \"customers table has cust_id primary key\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90_days_flag\"]}}], \"assumptions\": [\"Using CURRENT_DATE as reference for 90-day inactivity\", \"Orders are sorted by order_date descending\", \"Gaps computed as difference in days between consecutive order dates\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2069,
    "completion_tokens": 1111,
    "total_tokens": 3180,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 873,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered AS (\\n  SELECT ro.cust_id, ro.order_date, ro.rn\\n  FROM ranked_orders ro\\n  WHERE ro.rn <= 3\\n),\\naggregated AS (\\n  SELECT f.cust_id,\\n         MAX(CASE WHEN f.rn = 1 THEN f.order_date END) AS order_1_date,\\n         MAX(CASE WHEN f.rn = 2 THEN f.order_date END) AS order_2_date,\\n         MAX(CASE WHEN f.rn = 3 THEN f.order_date END) AS order_3_date,\\n         COUNT(*) AS order_count\\n  FROM filtered f\\n  GROUP BY f.cust_id\\n  HAVING COUNT(*) >= 2\\n)\\nSELECT a.cust_id, c.name,\\n       a.order_1_date,\\n       a.order_2_date,\\n       a.order_3_date,\\n       (a.order_1_date - a.order_2_date) AS gap_1_days,\\n       (a.order_2_date - a.order_3_date) AS gap_2_days,\\n       CASE WHEN a.order_1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_days_flag\\nFROM aggregated a\\nJOIN customers c ON c.cust_id = a.cust_id\\nORDER BY a.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve last 3 orders per customer with at least 2 orders, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days using CURRENT_DATE.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90_days_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3097,
    "completion_tokens": 1493,
    "total_tokens": 4590,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1001,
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
    "step_id": "stp_01M79MQGX4DDSTV986CMFVP62G",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered AS (
  SELECT ro.cust_id, ro.order_date, ro.rn
  FROM ranked_orders ro
  WHERE ro.rn <= 3
),
aggregated AS (
  SELECT f.cust_id,
         MAX(CASE WHEN f.rn = 1 THEN f.order_date END) AS order_1_date,
         MAX(CASE WHEN f.rn = 2 THEN f.order_date END) AS order_2_date,
         MAX(CASE WHEN f.rn = 3 THEN f.order_date END) AS order_3_date,
         COUNT(*) AS order_count
  FROM filtered f
  GROUP BY f.cust_id
  HAVING COUNT(*) >= 2
)
SELECT a.cust_id, c.name,
       a.order_1_date,
       a.order_2_date,
       a.order_3_date,
       (a.order_1_date - a.order_2_date) AS gap_1_days,
       (a.order_2_date - a.order_3_date) AS gap_2_days,
       CASE WHEN a.order_1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_days_flag
FROM aggregated a
JOIN customers c ON c.cust_id = a.cust_id
ORDER BY a.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M79MQGX4H2EMW3TEAP0NNQ38 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact decomposed-rerun/PG-4/independent-check.json.

### PG-4 [exact-types], 2026-11-13T10:28:10+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"Retrieve for each customer with at least 2 orders their last 3 orders side by side, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days.\", \"category\": \"read\", \"targets\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"preconditions\": [\"orders table contains order_id, cust_id, order_date\", \"customers table contains cust_id, name\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_flag\"]}}], \"assumptions\": [\"Using CURRENT_DATE as reference for 90-day inactivity window\", \"Order dates are not null\", \"Customers with at least 2 orders are included\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1925,
    "completion_tokens": 742,
    "total_tokens": 2667,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 498,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered_customers AS (\\n  SELECT c.cust_id, c.name, c.email, c.country\\n  FROM customers c\\n  JOIN (\\n    SELECT cust_id\\n    FROM ranked_orders\\n    WHERE rn <= 3\\n    GROUP BY cust_id\\n    HAVING COUNT(*) >= 2\\n  ) rc ON c.cust_id = rc.cust_id\\n),\\npivoted AS (\\n  SELECT fc.cust_id, fc.name, fc.email, fc.country,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date\\n  FROM filtered_customers fc\\n  JOIN ranked_orders ro ON fc.cust_id = ro.cust_id\\n  WHERE ro.rn <= 3\\n  GROUP BY fc.cust_id, fc.name, fc.email, fc.country\\n)\\nSELECT cust_id, name, email, country,\\n       order1_date,\\n       order2_date,\\n       order3_date,\\n       (order1_date - order2_date) AS gap1_days,\\n       (order2_date - order3_date) AS gap2_days,\\n       CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_flag\\nFROM pivoted\\nWHERE order2_date IS NOT NULL\\nORDER BY cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"explanation\": \"Retrieve last 3 orders per customer with at least 2 orders, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days using CURRENT_DATE.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"email\", \"country\", \"order1_date\", \"order2_date\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2991,
    "completion_tokens": 1362,
    "total_tokens": 4353,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 834,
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
    "step_id": "stp_01M79MA4QYSWYMY2QDZKD4J6PZ",
    "status": "error",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": "ERR_RUNTIME_VERIFICATION_FAILED",
    "error_message": "Postcondition verification failed: Expected columns ['cust_id', 'name', 'order1_id', 'order1_date', 'order2_id', 'order2_date', 'order3_id', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag'], observed ['cust_id', 'name', 'email', 'country', 'order1_date', 'order2_date', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag']"
  }
]
```

**Step 1** error, 0 affected or returned. Postcondition verification failed: Expected columns ['cust_id', 'name', 'order1_id', 'order1_date', 'order2_id', 'order2_date', 'order3_id', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag'], observed ['cust_id', 'name', 'email', 'country', 'order1_date', 'order2_date', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag']
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered_customers AS (
  SELECT c.cust_id, c.name, c.email, c.country
  FROM customers c
  JOIN (
    SELECT cust_id
    FROM ranked_orders
    WHERE rn <= 3
    GROUP BY cust_id
    HAVING COUNT(*) >= 2
  ) rc ON c.cust_id = rc.cust_id
),
pivoted AS (
  SELECT fc.cust_id, fc.name, fc.email, fc.country,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date
  FROM filtered_customers fc
  JOIN ranked_orders ro ON fc.cust_id = ro.cust_id
  WHERE ro.rn <= 3
  GROUP BY fc.cust_id, fc.name, fc.email, fc.country
)
SELECT cust_id, name, email, country,
       order1_date,
       order2_date,
       order3_date,
       (order1_date - order2_date) AS gap1_days,
       (order2_date - order3_date) AS gap2_days,
       CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_flag
FROM pivoted
WHERE order2_date IS NOT NULL
ORDER BY cust_id;
```

**Execution** Failed. Plan pln_01M79MA4QYAH8ZVF6M7W27CA8Y execution failed: Postcondition verification failed: Expected columns ['cust_id', 'name', 'order1_id', 'order1_date', 'order2_id', 'order2_date', 'order3_id', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag'], observed ['cust_id', 'name', 'email', 'country', 'order1_date', 'order2_date', 'order3_date', 'gap1_days', 'gap2_days', 'inactive_flag']

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 35, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [], 'gap_mismatch': [], 'activity_mismatch': []}.
Artifact exact-types/PG-4/independent-check.json.

### PG-4 [final-candidates], 2026-11-13T10:40:56+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, retrieve their last 3 orders (most recent first) side by side, compute gaps in days between consecutive orders, and flag customers whose most recent order is older than 90 days. Population: customers having >=2 orders. Grain: one row per qualifying customer. Output columns: cust_id, name, order_1_id, order_1_date, order_2_id, order_2_date, order_3_id, order_3_date, gap_1_days (between order_1 and order_2), gap_2_days (between order_2 and order_3), inactive_90_days (boolean). Single result set.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"Customers and orders tables exist and have data.\", \"order_date is not null.\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order_1_id\", \"order_1_date\", \"order_2_id\", \"order_2_date\", \"order_3_id\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90_days\"]}}], \"assumptions\": [\"Most recent order determined by order_date. 90-day inactivity measured from current date (or max order date) to most recent order date.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2068,
    "completion_tokens": 1824,
    "total_tokens": 3892,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1475,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id, c.name, o.order_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n  JOIN customers c ON c.cust_id = o.cust_id\\n),\\nfiltered AS (\\n  SELECT cust_id, name,\\n         MAX(CASE WHEN rn = 1 THEN order_id END) AS order_1_id,\\n         MAX(CASE WHEN rn = 1 THEN order_date END) AS order_1_date,\\n         MAX(CASE WHEN rn = 2 THEN order_id END) AS order_2_id,\\n         MAX(CASE WHEN rn = 2 THEN order_date END) AS order_2_date,\\n         MAX(CASE WHEN rn = 3 THEN order_id END) AS order_3_id,\\n         MAX(CASE WHEN rn = 3 THEN order_date END) AS order_3_date\\n  FROM ranked_orders\\n  WHERE rn <= 3\\n  GROUP BY cust_id, name\\n)\\nSELECT cust_id, name,\\n       order_1_id, order_1_date,\\n       order_2_id, order_2_date,\\n       order_3_id, order_3_date,\\n       (order_1_date - order_2_date) AS gap_1_days,\\n       (order_2_date - order_3_date) AS gap_2_days,\\n       (CURRENT_DATE - order_1_date) > 90 AS inactive_90_days\\nFROM filtered\\nWHERE order_2_id IS NOT NULL;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve last 3 orders per customer (most recent first) using ROW_NUMBER, pivot via conditional aggregation, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days. Only customers with at least 2 orders are included.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order_1_id\", \"order_1_date\", \"order_2_id\", \"order_2_date\", \"order_3_id\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90_days\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3211,
    "completion_tokens": 1716,
    "total_tokens": 4927,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1178,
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
    "step_id": "stp_01M79N079R0T8B1HJB459BWKS5",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, c.name, o.order_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
  JOIN customers c ON c.cust_id = o.cust_id
),
filtered AS (
  SELECT cust_id, name,
         MAX(CASE WHEN rn = 1 THEN order_id END) AS order_1_id,
         MAX(CASE WHEN rn = 1 THEN order_date END) AS order_1_date,
         MAX(CASE WHEN rn = 2 THEN order_id END) AS order_2_id,
         MAX(CASE WHEN rn = 2 THEN order_date END) AS order_2_date,
         MAX(CASE WHEN rn = 3 THEN order_id END) AS order_3_id,
         MAX(CASE WHEN rn = 3 THEN order_date END) AS order_3_date
  FROM ranked_orders
  WHERE rn <= 3
  GROUP BY cust_id, name
)
SELECT cust_id, name,
       order_1_id, order_1_date,
       order_2_id, order_2_date,
       order_3_id, order_3_date,
       (order_1_date - order_2_date) AS gap_1_days,
       (order_2_date - order_3_date) AS gap_2_days,
       (CURRENT_DATE - order_1_date) > 90 AS inactive_90_days
FROM filtered
WHERE order_2_id IS NOT NULL;
```

**Execution** Success. Successfully executed plan pln_01M79N079RG480GYBAVD4TZC90 (1 steps).

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact final-candidates/PG-4/independent-check.json.

### PG-4 [focused-rerun], 2026-11-13T10:25:32+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, retrieve their last 3 orders (most recent first) side by side, compute the gap in days between consecutive orders, and flag customers whose most recent order is older than 90 days from today.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders.order_date is not null for relevant rows\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"order_status\"], \"grain\": \"one row per customer with >=2 orders\", \"population\": \"customers having at least 2 orders, showing up to 3 most recent orders\"}}, {\"type\": \"row_count_equals\", \"parameters\": {\"table\": \"customers\", \"condition\": \"cust_id IN (SELECT cust_id FROM orders GROUP BY cust_id HAVING COUNT(*) >= 2)\"}}], \"assumptions\": [\"Current date (CURRENT_DATE) is used as anchor for 90-day inactivity flag.\", \"Order dates are unique per customer; if ties exist, ROW_NUMBER ordering is deterministic but arbitrary.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 1866,
    "completion_tokens": 1275,
    "total_tokens": 3141,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 945,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id,\\n         o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\ncustomer_order_counts AS (\\n  SELECT cust_id\\n  FROM orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT c.cust_id,\\n         cu.name,\\n         MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order_date_1,\\n         MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order_date_2,\\n         MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order_date_3\\n  FROM customer_order_counts c\\n  JOIN ranked_orders r ON c.cust_id = r.cust_id\\n  JOIN customers cu ON c.cust_id = cu.cust_id\\n  GROUP BY c.cust_id, cu.name\\n)\\nSELECT cust_id,\\n       name,\\n       order_date_1,\\n       order_date_2,\\n       order_date_3,\\n       (order_date_1 - order_date_2) AS gap_1_2,\\n       (order_date_2 - order_date_3) AS gap_2_3,\\n       CASE WHEN order_date_1 < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_flag\\nFROM pivoted\\nORDER BY cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve last 3 orders per customer (most recent first) for customers with at least 2 orders, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days from today.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order_date_1\", \"order_date_2\", \"order_date_3\", \"gap_1_2\", \"gap_2_3\", \"inactive_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3002,
    "completion_tokens": 1270,
    "total_tokens": 4272,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 781,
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
    "step_id": "stp_01M79M54ECN64C8WX1TCP1QE7M",
    "status": "error",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": "ERR_RUNTIME_VERIFICATION_FAILED",
    "error_message": "Postcondition verification failed: Expected row count must be a nonnegative integer"
  }
]
```

**Step 1** error, 0 affected or returned. Postcondition verification failed: Expected row count must be a nonnegative integer
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id,
         o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
customer_order_counts AS (
  SELECT cust_id
  FROM orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT c.cust_id,
         cu.name,
         MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order_date_1,
         MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order_date_2,
         MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order_date_3
  FROM customer_order_counts c
  JOIN ranked_orders r ON c.cust_id = r.cust_id
  JOIN customers cu ON c.cust_id = cu.cust_id
  GROUP BY c.cust_id, cu.name
)
SELECT cust_id,
       name,
       order_date_1,
       order_date_2,
       order_date_3,
       (order_date_1 - order_date_2) AS gap_1_2,
       (order_date_2 - order_date_3) AS gap_2_3,
       CASE WHEN order_date_1 < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_flag
FROM pivoted
ORDER BY cust_id;
```

**Execution** Failed. Plan pln_01M79M54ECVK4RMJEETWJJ2C18 execution failed: Postcondition verification failed: Expected row count must be a nonnegative integer

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 35, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [], 'gap_mismatch': [], 'activity_mismatch': []}.
Artifact focused-rerun/PG-4/independent-check.json.

### PG-4 [laguna-read], 2026-11-13T10:16:31+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
```

**NVIDIA NIM** poolside/laguna-xs-2.1, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79KMVAYS50ZCRGEPF4FE92J",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH customer_orders AS (SELECT c.cust_id, c.name, o.order_id, o.order_date, ROW_NUMBER() OVER (PARTITION BY c.cust_id ORDER BY o.order_date DESC) AS rn FROM customers c JOIN orders o ON c.cust_id = o.cust_id), order_counts AS (SELECT cust_id, COUNT(*) AS order_count FROM customer_orders GROUP BY cust_id HAVING COUNT(*) >= 2), ranked_orders AS (SELECT co.cust_id, co.name, co.order_id, co.order_date, co.rn, o2.order_date AS next_order_date, COALESCE(o2.order_date - co.order_date, 0) AS gap_days FROM customer_orders co JOIN order_counts oc ON co.cust_id = oc.cust_id LEFT JOIN customer_orders o2 ON co.cust_id = o2.cust_id AND o2.rn = co.rn - 1), order1 AS (SELECT cust_id, name, order_id AS order1_id, order_date AS order1_date, gap_days AS gap1 FROM ranked_orders WHERE rn = 1), order2 AS (SELECT cust_id, order_id AS order2_id, order_date AS order2_date, gap_days AS gap2 FROM ranked_orders WHERE rn = 2), order3 AS (SELECT cust_id, order_id AS order3_id, order_date AS order3_date, gap_days AS gap3 FROM ranked_orders WHERE rn = 3), latest_order AS (SELECT cust_id, MAX(order_date) AS latest_date FROM customer_orders GROUP BY cust_id), final AS (SELECT o1.cust_id, o1.name, o1.order1_id, o1.order1_date, o1.gap1, o2.order2_id, o2.order2_date, o2.gap2, o3.order3_id, o3.order3_date, o3.gap3, lo.latest_date, CASE WHEN CURRENT_DATE - lo.latest_date > 90 THEN TRUE ELSE FALSE END AS not_ordered_90_days FROM order1 o1 LEFT JOIN order2 o2 ON o1.cust_id = o2.cust_id LEFT JOIN order3 o3 ON o1.cust_id = o3.cust_id LEFT JOIN latest_order lo ON o1.cust_id = lo.cust_id) SELECT cust_id, name, order1_id, order1_date, gap1, order2_id, order2_date, gap2, order3_id, order3_date, gap3, latest_date, not_ordered_90_days FROM final;
```

**Execution** Success. Successfully executed plan pln_01M79KMVAYD8A7KE8DP2XNW69J (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35], 'activity_mismatch': []}.
Artifact laguna-read/PG-4/independent-check.json.

### PG-4 [lightning-read], 2026-11-13T10:24:34+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
    "prompt_tokens": 1807,
    "completion_tokens": 4096,
    "total_tokens": 5903,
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

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 35, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [], 'gap_mismatch': [], 'activity_mismatch': []}.
Artifact lightning-read/PG-4/independent-check.json.

### PG-4 [nov15-healthy], 2026-11-15T19:35:41+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 orders side by side with the gap in days between consecutive orders, and flag customers whose most recent order is older than 90 days.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"gap1_days\", \"order3_id\", \"order3_date\", \"gap2_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"Uses CURRENT_DATE as the reference date for the 90-day inactivity threshold.\", \"Orders are ranked by order_date descending; ties are not expected but if they occur, row_number ordering is deterministic by order_id.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2308,
    "completion_tokens": 1022,
    "total_tokens": 3330,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 781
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT\\n    o.cust_id,\\n    o.order_id,\\n    o.order_date,\\n    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn\\n  FROM orders o\\n),\\npivoted AS (\\n  SELECT\\n    ro.cust_id,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date\\n  FROM ranked_orders ro\\n  WHERE ro.rn <= 3\\n  GROUP BY ro.cust_id\\n  HAVING COUNT(*) >= 2\\n)\\nSELECT\\n  c.cust_id,\\n  c.name,\\n  p.order1_id,\\n  p.order1_date,\\n  p.order2_id,\\n  p.order2_date,\\n  (p.order1_date - p.order2_date) AS gap1_days,\\n  p.order3_id,\\n  p.order3_date,\\n  (p.order2_date - p.order3_date) AS gap2_days,\\n  CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag\\nFROM pivoted p\\nJOIN customers c ON c.cust_id = p.cust_id\\nORDER BY c.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Selects customers with at least 2 orders, pivots their last 3 orders (most recent first) into columns, computes day gaps between consecutive orders, and flags customers whose most recent order is older than 90 days relative to CURRENT_DATE.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"gap1_days\", \"order3_id\", \"order3_date\", \"gap2_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3151,
    "completion_tokens": 2288,
    "total_tokens": 5439,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1710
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
    "step_id": "stp_01M7FRCRH9DSDXADMNJA8QHDPH",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT
    o.cust_id,
    o.order_id,
    o.order_date,
    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn
  FROM orders o
),
pivoted AS (
  SELECT
    ro.cust_id,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date
  FROM ranked_orders ro
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
  HAVING COUNT(*) >= 2
)
SELECT
  c.cust_id,
  c.name,
  p.order1_id,
  p.order1_date,
  p.order2_id,
  p.order2_date,
  (p.order1_date - p.order2_date) AS gap1_days,
  p.order3_id,
  p.order3_date,
  (p.order2_date - p.order3_date) AS gap2_days,
  CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag
FROM pivoted p
JOIN customers c ON c.cust_id = p.cust_id
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7FRCRH9GHH1214AV6YAE8CJ (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact nov15-healthy/PG-4/independent-check.json.

### PG-4 [nov15-scope], 2026-11-15T19:49:06+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 orders (most recent first) side by side with the day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days relative to the latest order date in the database.\", \"category\": \"read\", \"targets\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"preconditions\": [], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"email\", \"country\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_2_days\", \"gap_2_3_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"Using the maximum order_date in the orders table as the reference date for the 90-day inactivity flag.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2307,
    "completion_tokens": 1409,
    "total_tokens": 3716,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1178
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
        "content": "{\"sql\": \"WITH ranked AS (\\n  SELECT\\n    o.cust_id,\\n    o.order_date,\\n    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\npivoted AS (\\n  SELECT\\n    r.cust_id,\\n    MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order_1_date,\\n    MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order_2_date,\\n    MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order_3_date\\n  FROM ranked r\\n  WHERE r.rn <= 3\\n  GROUP BY r.cust_id\\n  HAVING MAX(CASE WHEN r.rn = 2 THEN r.order_date END) IS NOT NULL\\n),\\nmax_dt AS (\\n  SELECT MAX(order_date) AS max_order_date FROM orders\\n)\\nSELECT\\n  c.cust_id,\\n  c.name,\\n  c.email,\\n  c.country,\\n  p.order_1_date,\\n  p.order_2_date,\\n  p.order_3_date,\\n  (p.order_1_date - p.order_2_date) AS gap_1_2_days,\\n  (p.order_2_date - p.order_3_date) AS gap_2_3_days,\\n  CASE WHEN p.order_1_date < m.max_order_date - INTERVAL '90 days' THEN TRUE ELSE FALSE END AS inactive_90d_flag\\nFROM pivoted p\\nJOIN customers c ON c.cust_id = p.cust_id\\nCROSS JOIN max_dt m\\nORDER BY c.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"orders\", \"kind\": \"table\"}, {\"name\": \"customers\", \"kind\": \"table\"}], \"explanation\": \"Ranks orders per customer by date descending, pivots the latest three orders into columns, computes day gaps between consecutive orders, and flags customers whose most recent order is older than 90 days relative to the maximum order date in the database. Only customers with at least two orders are included.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"email\", \"country\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_2_days\", \"gap_2_3_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3148,
    "completion_tokens": 1666,
    "total_tokens": 4814,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1114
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
    "step_id": "stp_01M7FS5R64FK0Y2Q6QS73TWK7C",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked AS (
  SELECT
    o.cust_id,
    o.order_date,
    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
pivoted AS (
  SELECT
    r.cust_id,
    MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order_1_date,
    MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order_2_date,
    MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order_3_date
  FROM ranked r
  WHERE r.rn <= 3
  GROUP BY r.cust_id
  HAVING MAX(CASE WHEN r.rn = 2 THEN r.order_date END) IS NOT NULL
),
max_dt AS (
  SELECT MAX(order_date) AS max_order_date FROM orders
)
SELECT
  c.cust_id,
  c.name,
  c.email,
  c.country,
  p.order_1_date,
  p.order_2_date,
  p.order_3_date,
  (p.order_1_date - p.order_2_date) AS gap_1_2_days,
  (p.order_2_date - p.order_3_date) AS gap_2_3_days,
  CASE WHEN p.order_1_date < m.max_order_date - INTERVAL '90 days' THEN TRUE ELSE FALSE END AS inactive_90d_flag
FROM pivoted p
JOIN customers c ON c.cust_id = p.cust_id
CROSS JOIN max_dt m
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7FS5R648C83M8K9R01R3F93 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact nov15-scope/PG-4/independent-check.json.

### PG-4 [observed-write], 2026-11-14T18:09:43+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 order dates side by side, the day gaps between consecutive orders, and a flag indicating if the customer has not placed an order in the last 90 days (relative to the maximum order date in the orders table).\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders table contains order_date column\", \"customers table contains cust_id and name\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order_1\", \"order_2\", \"order_3\", \"gap_1_2\", \"gap_2_3\", \"inactive_90_days\"]}}], \"assumptions\": [\"Maximum order date in orders table is used as anchor for 90-day inactivity window\", \"Customers with fewer than 2 orders are excluded\", \"Gaps are computed as order_1 - order_2 and order_2 - order_3 (positive integer days)\", \"If a customer has only 2 orders, order_3 and gap_2_3 will be null\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2255,
    "completion_tokens": 1207,
    "total_tokens": 3462,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 912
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
        "content": "{\"sql\": \"WITH ranked AS (\\n  SELECT o.cust_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered AS (\\n  SELECT cust_id, order_date, rn\\n  FROM ranked\\n  WHERE rn <= 3\\n),\\naggregated AS (\\n  SELECT f.cust_id,\\n         MAX(CASE WHEN f.rn = 1 THEN f.order_date END) AS order_1,\\n         MAX(CASE WHEN f.rn = 2 THEN f.order_date END) AS order_2,\\n         MAX(CASE WHEN f.rn = 3 THEN f.order_date END) AS order_3,\\n         COUNT(*) AS order_count\\n  FROM filtered f\\n  GROUP BY f.cust_id\\n  HAVING COUNT(*) >= 2\\n),\\nmax_date AS (\\n  SELECT MAX(order_date) AS max_od FROM orders\\n)\\nSELECT a.cust_id,\\n       c.name,\\n       a.order_1,\\n       a.order_2,\\n       a.order_3,\\n       (a.order_1 - a.order_2) AS gap_1_2,\\n       (a.order_2 - a.order_3) AS gap_2_3,\\n       CASE WHEN a.order_1 < (m.max_od - 90) THEN TRUE ELSE FALSE END AS inactive_90_days\\nFROM aggregated a\\nJOIN customers c ON c.cust_id = a.cust_id\\nCROSS JOIN max_date m\\nORDER BY a.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"For each customer with at least 2 orders, retrieve their last 3 order dates (most recent first) using window functions, pivot them into columns order_1, order_2, order_3, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days relative to the maximum order date in the orders table.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order_1\", \"order_2\", \"order_3\", \"gap_1_2\", \"gap_2_3\", \"inactive_90_days\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3189,
    "completion_tokens": 2077,
    "total_tokens": 5266,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 1543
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
    "step_id": "stp_01M7D139BRXJFV83YV7JYMGGJT",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked AS (
  SELECT o.cust_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered AS (
  SELECT cust_id, order_date, rn
  FROM ranked
  WHERE rn <= 3
),
aggregated AS (
  SELECT f.cust_id,
         MAX(CASE WHEN f.rn = 1 THEN f.order_date END) AS order_1,
         MAX(CASE WHEN f.rn = 2 THEN f.order_date END) AS order_2,
         MAX(CASE WHEN f.rn = 3 THEN f.order_date END) AS order_3,
         COUNT(*) AS order_count
  FROM filtered f
  GROUP BY f.cust_id
  HAVING COUNT(*) >= 2
),
max_date AS (
  SELECT MAX(order_date) AS max_od FROM orders
)
SELECT a.cust_id,
       c.name,
       a.order_1,
       a.order_2,
       a.order_3,
       (a.order_1 - a.order_2) AS gap_1_2,
       (a.order_2 - a.order_3) AS gap_2_3,
       CASE WHEN a.order_1 < (m.max_od - 90) THEN TRUE ELSE FALSE END AS inactive_90_days
FROM aggregated a
JOIN customers c ON c.cust_id = a.cust_id
CROSS JOIN max_date m
ORDER BY a.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7D139BQVDMS81702P1SXTQ3 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact observed-write/PG-4/independent-check.json.

### PG-4 [parent-scope], 2026-11-13T17:17:19+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 order dates side by side, the day gaps between consecutive orders, and a flag indicating if they haven't ordered in the last 90 days relative to the latest order in the system.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders table has order_date column\", \"customers table has cust_id primary key\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"email\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"The reference date for the 90-day inactivity flag is the maximum order_date across all orders (i.e., the latest order in the database).\", \"Order dates are unique per customer; if ties exist, row_number ordering is deterministic but arbitrary.\", \"Customers with fewer than 2 orders are excluded.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2157,
    "completion_tokens": 1277,
    "total_tokens": 3434,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 999,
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
        "content": "{\"sql\": \"WITH max_order AS (\\n  SELECT max(order_date) AS max_dt FROM orders\\n),\\nranked_orders AS (\\n  SELECT o.cust_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered AS (\\n  SELECT ro.cust_id,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order_1_date,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order_2_date,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order_3_date\\n  FROM ranked_orders ro\\n  WHERE ro.rn <= 3\\n  GROUP BY ro.cust_id\\n  HAVING COUNT(*) >= 2\\n)\\nSELECT c.cust_id, c.name, c.email,\\n       f.order_1_date,\\n       f.order_2_date,\\n       f.order_3_date,\\n       (f.order_1_date - f.order_2_date) AS gap_1_days,\\n       (f.order_2_date - f.order_3_date) AS gap_2_days,\\n       CASE WHEN (mo.max_dt - f.order_1_date) > 90 THEN true ELSE false END AS inactive_90d_flag\\nFROM filtered f\\nJOIN customers c ON c.cust_id = f.cust_id\\nCROSS JOIN max_order mo\\nORDER BY c.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"For each customer with at least 2 orders, retrieve their last 3 order dates (most recent first) using window functions, pivot them into columns, compute day gaps between consecutive orders, and flag customers whose most recent order is more than 90 days before the latest order in the entire orders table.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"email\", \"order_1_date\", \"order_2_date\", \"order_3_date\", \"gap_1_days\", \"gap_2_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3173,
    "completion_tokens": 1761,
    "total_tokens": 4934,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1251,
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
    "step_id": "stp_01M7ABNWZYJQ9045T3JK2F3KWF",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH max_order AS (
  SELECT max(order_date) AS max_dt FROM orders
),
ranked_orders AS (
  SELECT o.cust_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered AS (
  SELECT ro.cust_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order_1_date,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order_2_date,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order_3_date
  FROM ranked_orders ro
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
  HAVING COUNT(*) >= 2
)
SELECT c.cust_id, c.name, c.email,
       f.order_1_date,
       f.order_2_date,
       f.order_3_date,
       (f.order_1_date - f.order_2_date) AS gap_1_days,
       (f.order_2_date - f.order_3_date) AS gap_2_days,
       CASE WHEN (mo.max_dt - f.order_1_date) > 90 THEN true ELSE false END AS inactive_90d_flag
FROM filtered f
JOIN customers c ON c.cust_id = f.cust_id
CROSS JOIN max_order mo
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7ABNWZYR5N3N0BVZT62R6ND (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact parent-scope/PG-4/independent-check.json.

### PG-4 [qualify-rerun], 2026-11-14T18:16:02+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, show their last 3 orders (most recent first) side by side with the day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders table has order_date column of type DATE\", \"customers table has cust_id primary key\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90_days\"]}}], \"assumptions\": [\"Current date is obtained via CURRENT_DATE for the 90-day inactivity check.\", \"Order dates are not null.\", \"Customers with fewer than 2 orders are excluded.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2254,
    "completion_tokens": 1007,
    "total_tokens": 3261,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 753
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT\\n    o.cust_id,\\n    o.order_id,\\n    o.order_date,\\n    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\ncustomer_order_counts AS (\\n  SELECT cust_id, COUNT(*) AS order_cnt\\n  FROM orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT\\n    c.cust_id,\\n    c.name,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,\\n    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,\\n    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,\\n    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date\\n  FROM customers c\\n  JOIN customer_order_counts coc ON c.cust_id = coc.cust_id\\n  LEFT JOIN ranked_orders ro ON c.cust_id = ro.cust_id AND ro.rn <= 3\\n  GROUP BY c.cust_id, c.name\\n)\\nSELECT\\n  cust_id,\\n  name,\\n  order1_id,\\n  order1_date,\\n  order2_id,\\n  order2_date,\\n  order3_id,\\n  order3_date,\\n  (order1_date - order2_date) AS gap1_days,\\n  (order2_date - order3_date) AS gap2_days,\\n  CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_days\\nFROM pivoted\\nORDER BY cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Select customers with at least 2 orders, rank their orders by date descending, pivot the top 3 orders into columns, compute day gaps between consecutive orders, and flag if the most recent order is older than 90 days.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90_days\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3147,
    "completion_tokens": 1485,
    "total_tokens": 4632,
    "prompt_tokens_details": {
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "reasoning_tokens": 883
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
    "step_id": "stp_01M7D1F5KTK4GYFVYD7QK7ABTZ",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT
    o.cust_id,
    o.order_id,
    o.order_date,
    ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
customer_order_counts AS (
  SELECT cust_id, COUNT(*) AS order_cnt
  FROM orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT
    c.cust_id,
    c.name,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,
    MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,
    MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,
    MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date
  FROM customers c
  JOIN customer_order_counts coc ON c.cust_id = coc.cust_id
  LEFT JOIN ranked_orders ro ON c.cust_id = ro.cust_id AND ro.rn <= 3
  GROUP BY c.cust_id, c.name
)
SELECT
  cust_id,
  name,
  order1_id,
  order1_date,
  order2_id,
  order2_date,
  order3_id,
  order3_date,
  (order1_date - order2_date) AS gap1_days,
  (order2_date - order3_date) AS gap2_days,
  CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90_days
FROM pivoted
ORDER BY cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7D1F5KTQ0Q0FW7KMWK1B828 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact qualify-rerun/PG-4/independent-check.json.

### PG-4 [read-rerun], 2026-11-13T10:12:10+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
```

**NVIDIA NIM** nvidia/nemotron-3-ultra-550b-a55b, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79KC6HXCFPA1SJNZ1N7ZBNK",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
pivoted AS (
  SELECT cust_id,
         MAX(CASE WHEN rn = 1 THEN order_date END) AS order1_date,
         MAX(CASE WHEN rn = 2 THEN order_date END) AS order2_date,
         MAX(CASE WHEN rn = 3 THEN order_date END) AS order3_date
  FROM ranked_orders
  WHERE rn <= 3
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
)
SELECT c.cust_id, c.name, c.email, c.country,
       p.order1_date,
       p.order2_date,
       p.order3_date,
       (p.order1_date - p.order2_date) AS gap1_days,
       (p.order2_date - p.order3_date) AS gap2_days,
       CASE WHEN (CURRENT_DATE - p.order1_date) > 90 THEN true ELSE false END AS inactive_flag
FROM pivoted p
JOIN customers c ON c.cust_id = p.cust_id
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M79KC6HX65SA85C5Y8JA1K5S (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact read-rerun/PG-4/independent-check.json.

### PG-4 [remaining], 2026-11-13T17:05:04+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, retrieve their last 3 orders (by order_date descending) side by side, compute the gap in days between consecutive orders (order1->order2, order2->order3), and flag customers whose most recent order is older than 90 days relative to the maximum order_date in the orders table.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders table has order_date column\", \"customers table has cust_id primary key\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"customer_name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"gap1_days\", \"order3_id\", \"order3_date\", \"gap2_days\", \"inactive_90_days\"]}}], \"assumptions\": [\"Maximum order_date in orders table used as reference date for 90-day inactivity window\", \"Customers with fewer than 2 orders are excluded\", \"If a customer has only 2 orders, order3_id, order3_date, gap2_days will be NULL\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2063,
    "completion_tokens": 893,
    "total_tokens": 2956,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 598,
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
        "content": "{\"sql\": \"WITH max_dates AS (\\n  SELECT max(order_date) AS max_order_date FROM orders\\n),\\nranked_orders AS (\\n  SELECT o.cust_id,\\n         o.order_id,\\n         o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn\\n  FROM orders o\\n),\\nfiltered AS (\\n  SELECT ro.cust_id,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date,\\n         COUNT(*) AS order_count\\n  FROM ranked_orders ro\\n  WHERE ro.rn <= 3\\n  GROUP BY ro.cust_id\\n  HAVING COUNT(*) >= 2\\n)\\nSELECT f.cust_id,\\n       c.name AS customer_name,\\n       f.order1_id,\\n       f.order1_date,\\n       f.order2_id,\\n       f.order2_date,\\n       (f.order1_date - f.order2_date) AS gap1_days,\\n       f.order3_id,\\n       f.order3_date,\\n       (f.order2_date - f.order3_date) AS gap2_days,\\n       CASE WHEN f.order1_date < (md.max_order_date - INTERVAL '90 days') THEN true ELSE false END AS inactive_90_days\\nFROM filtered f\\nJOIN customers c ON c.cust_id = f.cust_id\\nCROSS JOIN max_dates md\\nORDER BY f.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve last 3 orders per customer with at least 2 orders, compute day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days relative to the maximum order date in the orders table.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"customer_name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"gap1_days\", \"order3_id\", \"order3_date\", \"gap2_days\", \"inactive_90_days\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3151,
    "completion_tokens": 1407,
    "total_tokens": 4558,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 804,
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
    "step_id": "stp_01M7AB0GP7WME7N7FJFW9NCMSJ",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH max_dates AS (
  SELECT max(order_date) AS max_order_date FROM orders
),
ranked_orders AS (
  SELECT o.cust_id,
         o.order_id,
         o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC) AS rn
  FROM orders o
),
filtered AS (
  SELECT ro.cust_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date,
         COUNT(*) AS order_count
  FROM ranked_orders ro
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
  HAVING COUNT(*) >= 2
)
SELECT f.cust_id,
       c.name AS customer_name,
       f.order1_id,
       f.order1_date,
       f.order2_id,
       f.order2_date,
       (f.order1_date - f.order2_date) AS gap1_days,
       f.order3_id,
       f.order3_date,
       (f.order2_date - f.order3_date) AS gap2_days,
       CASE WHEN f.order1_date < (md.max_order_date - INTERVAL '90 days') THEN true ELSE false END AS inactive_90_days
FROM filtered f
JOIN customers c ON c.cust_id = f.cust_id
CROSS JOIN max_dates md
ORDER BY f.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7AB0GP7N5RFNX7YEX4ZXV7W (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [13, 17, 21]}.
Artifact remaining/PG-4/independent-check.json.

### PG-4 [salary-audit], 2026-11-13T17:11:07+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, retrieve their last 3 orders side by side (order_id and order_date for each of the three most recent orders), compute the gap in days between consecutive orders (gap1 between order1 and order2, gap2 between order2 and order3), and add a flag indicating whether the customer has not placed an order in the last 90 days (based on CURRENT_DATE). Customers with fewer than 2 orders are excluded.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders.order_date is not null for relevant rows\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"email\", \"country\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"Using CURRENT_DATE as the reference point for the 90-day inactivity window.\", \"Order dates are unique enough per customer to define a clear ordering; ties are broken by order_id.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2154,
    "completion_tokens": 858,
    "total_tokens": 3012,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 553,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id, o.order_id, o.order_date,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn\\n  FROM orders o\\n),\\ncustomer_order_counts AS (\\n  SELECT cust_id, COUNT(*) AS order_cnt\\n  FROM orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT ro.cust_id,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,\\n         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,\\n         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,\\n         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date\\n  FROM ranked_orders ro\\n  JOIN customer_order_counts coc ON ro.cust_id = coc.cust_id\\n  WHERE ro.rn <= 3\\n  GROUP BY ro.cust_id\\n)\\nSELECT c.cust_id, c.name, c.email, c.country,\\n       p.order1_id, p.order1_date,\\n       p.order2_id, p.order2_date,\\n       p.order3_id, p.order3_date,\\n       (p.order1_date - p.order2_date) AS gap1_days,\\n       (p.order2_date - p.order3_date) AS gap2_days,\\n       CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag\\nFROM pivoted p\\nJOIN customers c ON p.cust_id = c.cust_id\\nORDER BY c.cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Retrieve each customer with at least 2 orders, pivot their three most recent orders (by order_date desc, order_id desc) into columns, compute day gaps between consecutive orders, and flag customers whose latest order is older than 90 days from CURRENT_DATE.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"email\", \"country\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"order3_id\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3168,
    "completion_tokens": 1725,
    "total_tokens": 4893,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 1104,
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
    "step_id": "stp_01M7ABBF1S7HEBQEMGF176PSWN",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id, o.order_id, o.order_date,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn
  FROM orders o
),
customer_order_counts AS (
  SELECT cust_id, COUNT(*) AS order_cnt
  FROM orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT ro.cust_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_id END) AS order1_id,
         MAX(CASE WHEN ro.rn = 1 THEN ro.order_date END) AS order1_date,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_id END) AS order2_id,
         MAX(CASE WHEN ro.rn = 2 THEN ro.order_date END) AS order2_date,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_id END) AS order3_id,
         MAX(CASE WHEN ro.rn = 3 THEN ro.order_date END) AS order3_date
  FROM ranked_orders ro
  JOIN customer_order_counts coc ON ro.cust_id = coc.cust_id
  WHERE ro.rn <= 3
  GROUP BY ro.cust_id
)
SELECT c.cust_id, c.name, c.email, c.country,
       p.order1_id, p.order1_date,
       p.order2_id, p.order2_date,
       p.order3_id, p.order3_date,
       (p.order1_date - p.order2_date) AS gap1_days,
       (p.order2_date - p.order3_date) AS gap2_days,
       CASE WHEN p.order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag
FROM pivoted p
JOIN customers c ON p.cust_id = c.cust_id
ORDER BY c.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M7ABBF1SAJ271Q93VJQNE720 (1 steps).

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [13, 17, 21], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact salary-audit/PG-4/independent-check.json.

### PG-4 [step5-read], 2026-11-13T10:22:10+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
```

**NVIDIA NIM** stepfun-ai/step-5-preview, max 100 calls, 30 RPM.

**Raw model response** Unavailable for this earlier capture.

**PostgreSQL execution attempts**

```json
[
  {
    "step_id": "stp_01M79KWBGQQNAXRKK5497EFFGV",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (SELECT c.cust_id, c.name, o.order_id, o.order_date, ROW_NUMBER() OVER (PARTITION BY c.cust_id ORDER BY o.order_date DESC NULLS LAST, o.order_id DESC) AS rn FROM customers c JOIN orders o ON o.cust_id = c.cust_id) SELECT cr.cust_id, cr.name, MAX(CASE WHEN cr.rn = 1 THEN cr.order_id END) AS order_1_id, MAX(CASE WHEN cr.rn = 1 THEN cr.order_date END) AS order_1_date, MAX(CASE WHEN cr.rn = 2 THEN cr.order_id END) AS order_2_id, MAX(CASE WHEN cr.rn = 2 THEN cr.order_date END) AS order_2_date, MAX(CASE WHEN cr.rn = 3 THEN cr.order_id END) AS order_3_id, MAX(CASE WHEN cr.rn = 3 THEN cr.order_date END) AS order_3_date, MAX(CASE WHEN cr.rn = 1 THEN cr.order_date END) - MAX(CASE WHEN cr.rn = 2 THEN cr.order_date END) AS gap_days_1_to_2, MAX(CASE WHEN cr.rn = 2 THEN cr.order_date END) - MAX(CASE WHEN cr.rn = 3 THEN cr.order_date END) AS gap_days_2_to_3, CURRENT_DATE - MAX(CASE WHEN cr.rn = 1 THEN cr.order_date END) AS days_since_last_order, (CURRENT_DATE - MAX(CASE WHEN cr.rn = 1 THEN cr.order_date END)) > 90 AS not_ordered_last_90_days FROM ranked_orders cr WHERE cr.rn <= 3 GROUP BY cr.cust_id, cr.name HAVING COUNT(*) >= 2 ORDER BY cr.cust_id;
```

**Execution** Success. Successfully executed plan pln_01M79KWBGQZGV9MGM0JEV06Q6C (1 steps).

**Independent check and verdict** PASS. Step 5 returned the right dates, gaps and flags for all 35 customers. Other attempts differed.
Artifact step5-read/PG-4/independent-check.json.

### PG-4 [three-results], 2026-11-13T10:31:27+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\n  \"assumptions\": [\n    \"The 'last 3 orders' means the 3 most recent orders by order_date for each customer\",\n    \"Gap in days between orders means the difference in days between consecutive order dates\",\n    \"Marking customers who haven't ordered in 90 days means adding a flag column to identify them\",\n    \"Side by side means showing order details in adjacent columns for comparison\"\n  ],\n  \"steps\": [\n    {\n      \"purpose\": \"Add a flag column 'inactive_90_days' to customers table to mark those who haven't ordered in 90 days\",\n      \"category\": \"structural\",\n      \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}],\n      \"preconditions\": [\"customers table exists\"],\n      \"postconditions\": [\n        {\"type\": \"column_exists\", \"parameters\": {\"table\": \"customers\", \"column\": \"inactive_90_days\"}}\n      ],\n      \"assumptions\": [\"Column does not already exist\"],\n      \"declared_write_set\": [\"customers\"],\n      \"language\": \"sql\",\n      \"security_attribute\": \"definer\"\n    },\n    {\n      \"purpose\": \"Update customers table to set inactive_90_days flag for customers whose most recent order is older than 90 days from today\",\n      \"category\": \"bounded_write\",\n      \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}],\n      \"preconditions\": [\"inactive_90_days column exists\"],\n      \"postconditions\": [\n        {\"type\": \"row_count_equals\", \"parameters\": {\"table\": \"customers\", \"expected_count\": null}}\n      ],\n      \"assumptions\": [\"Customers with no orders should not be flagged\"],\n      \"declared_write_set\": [\"customers\"],\n      \"language\": \"sql\",\n      \"security_attribute\": \"definer\"\n    },\n    {\n      \"purpose\": \"Select for each customer with 2+ orders their last 3 orders side by side with gap days between them, showing only customers with 2 or more orders\",\n      \"category\": \"read\",\n      \"targets\": [{\"name\": \"orders\", \"kind\": \"table\"}],\n      \"preconditions\": [\"orders table has data\"],\n      \"postconditions\": [\n        {\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order1_id\", \"order1_date\", \"order2_id\", \"order2_date\", \"gap_1_2_days\", \"order3_id\", \"order3_date\", \"gap_2_3_days\", \"inactive_90_days\"]}}\n      ],\n      \"assumptions\": [\"Order dates are valid and orders exist for customers\"],\n      \"declared_write_set\": [],\n      \"language\": \"sql\",\n      \"security_attribute\": null\n    }\n  ]\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2015,
    "completion_tokens": 630,
    "total_tokens": 2645,
    "prompt_tokens_details": {
      "cached_tokens": 1296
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
        "content": "{\n  \"sql\": \"ALTER TABLE customers ADD COLUMN inactive_90_days BOOLEAN DEFAULT FALSE;\",\n  \"parameters\": {},\n  \"expected_kind\": \"ddl\",\n  \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}],\n  \"explanation\": \"Add a boolean flag column 'inactive_90_days' to the customers table to mark customers who haven't ordered in 90 days\",\n  \"expected_result_shape\": {\"columns\": []}\n}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2961,
    "completion_tokens": 105,
    "total_tokens": 3066,
    "prompt_tokens_details": {
      "cached_tokens": 2128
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

**Step 1** error, 0 affected or returned. Action requires approval but was not approved (approval_id: apr_01M79MFRJN3NNCZMCHEQPDSTM7)
Proposed SQL before dispatch.

```sql
ALTER TABLE customers ADD COLUMN inactive_90_days BOOLEAN DEFAULT FALSE;
```

**Step 2** blocked_by_failure, 0 affected or returned. Step was blocked_by_failure
**Step 3** blocked_by_failure, 0 affected or returned. Step was blocked_by_failure
**Approval** structural with simple confirmation, decision False. 

```sql
ALTER TABLE customers ADD COLUMN inactive_90_days BOOLEAN DEFAULT FALSE;
```

**Execution** Failed. Plan pln_01M79MFPTE08YAF7DHQK48JP0D execution failed: Action requires approval but was not approved (approval_id: apr_01M79MFRJN3NNCZMCHEQPDSTM7)

**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 35, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [], 'gap_mismatch': [], 'activity_mismatch': []}.
Artifact three-results/PG-4/independent-check.json.

### PG-4 [validated-rerun], 2026-11-13T10:32:09+05:30

**Exact NL input**

```
for each customer, their last 3 orders side by side with the gap in days between them, skip anyone with fewer than 2
and mark the ones who haven't ordered in 90 days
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
        "content": "{\"purpose\": \"For each customer with at least 2 orders, return their last 3 orders (most recent first) side by side with the day gaps between consecutive orders, and flag customers whose most recent order is older than 90 days from today.\", \"category\": \"read\", \"targets\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"preconditions\": [\"orders.order_date is not null\", \"customers.cust_id primary key\"], \"postconditions\": [{\"type\": \"result_shape\", \"parameters\": {\"expected_columns\": [\"cust_id\", \"name\", \"order1_date\", \"order2_date\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90d_flag\"]}}], \"assumptions\": [\"Current date (CURRENT_DATE) used to compute 90-day inactivity window.\", \"Order dates are unique per customer; ties broken by order_id descending.\"], \"declared_write_set\": [], \"language\": null, \"security_attribute\": null}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 2066,
    "completion_tokens": 900,
    "total_tokens": 2966,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 665,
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
        "content": "{\"sql\": \"WITH ranked_orders AS (\\n  SELECT o.cust_id,\\n         o.order_date,\\n         o.order_id,\\n         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn\\n  FROM orders o\\n),\\ncustomer_order_counts AS (\\n  SELECT cust_id, COUNT(*) AS order_cnt\\n  FROM orders\\n  GROUP BY cust_id\\n  HAVING COUNT(*) >= 2\\n),\\npivoted AS (\\n  SELECT c.cust_id,\\n         c.name,\\n         MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order1_date,\\n         MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order2_date,\\n         MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order3_date\\n  FROM customers c\\n  JOIN customer_order_counts coc ON c.cust_id = coc.cust_id\\n  LEFT JOIN ranked_orders r ON c.cust_id = r.cust_id AND r.rn <= 3\\n  GROUP BY c.cust_id, c.name\\n)\\nSELECT cust_id,\\n       name,\\n       order1_date,\\n       order2_date,\\n       order3_date,\\n       (order1_date - order2_date) AS gap1_days,\\n       (order2_date - order3_date) AS gap2_days,\\n       CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag\\nFROM pivoted\\nORDER BY cust_id;\", \"parameters\": {}, \"expected_kind\": \"select\", \"intended_resources\": [{\"name\": \"customers\", \"kind\": \"table\"}, {\"name\": \"orders\", \"kind\": \"table\"}], \"explanation\": \"Select customers with at least 2 orders, retrieve their last 3 orders (most recent first) using ROW_NUMBER, pivot to get order dates side by side, compute day gaps between consecutive orders, and flag if the most recent order is older than 90 days from today.\", \"expected_result_shape\": {\"columns\": [\"cust_id\", \"name\", \"order1_date\", \"order2_date\", \"order3_date\", \"gap1_days\", \"gap2_days\", \"inactive_90d_flag\"]}}",
        "role": "assistant"
      }
    }
  ],
  "usage": {
    "prompt_tokens": 3094,
    "completion_tokens": 1262,
    "total_tokens": 4356,
    "prompt_tokens_details": {
      "audio_tokens": null,
      "cached_tokens": 0
    },
    "completion_tokens_details": {
      "accepted_prediction_tokens": null,
      "audio_tokens": null,
      "reasoning_tokens": 751,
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
    "step_id": "stp_01M79MGTAR17HH4WKFBMMB5BWB",
    "status": "ok",
    "rows_affected": 35,
    "transaction_outcome": "non_transactional",
    "error_code": null,
    "error_message": null
  }
]
```

**Step 1** ok, 35 affected or returned. 
SQL dispatched through the gateway.

```sql
WITH ranked_orders AS (
  SELECT o.cust_id,
         o.order_date,
         o.order_id,
         ROW_NUMBER() OVER (PARTITION BY o.cust_id ORDER BY o.order_date DESC, o.order_id DESC) AS rn
  FROM orders o
),
customer_order_counts AS (
  SELECT cust_id, COUNT(*) AS order_cnt
  FROM orders
  GROUP BY cust_id
  HAVING COUNT(*) >= 2
),
pivoted AS (
  SELECT c.cust_id,
         c.name,
         MAX(CASE WHEN r.rn = 1 THEN r.order_date END) AS order1_date,
         MAX(CASE WHEN r.rn = 2 THEN r.order_date END) AS order2_date,
         MAX(CASE WHEN r.rn = 3 THEN r.order_date END) AS order3_date
  FROM customers c
  JOIN customer_order_counts coc ON c.cust_id = coc.cust_id
  LEFT JOIN ranked_orders r ON c.cust_id = r.cust_id AND r.rn <= 3
  GROUP BY c.cust_id, c.name
)
SELECT cust_id,
       name,
       order1_date,
       order2_date,
       order3_date,
       (order1_date - order2_date) AS gap1_days,
       (order2_date - order3_date) AS gap2_days,
       CASE WHEN order1_date < CURRENT_DATE - INTERVAL '90 days' THEN true ELSE false END AS inactive_90d_flag
FROM pivoted
ORDER BY cust_id;
```

**Execution** Success. Successfully executed plan pln_01M79MGTARC44YE0QKWDK63JNS (1 steps).

**UNSQL changes before rerun** The planner preserves the original request and keeps unpinned PostgreSQL function calls on the programmable approval path. Later reruns also pass postconditions to SQL generation and strengthen PostgreSQL type guidance.
**Independent check and verdict** FAIL. Comparison details: {'missing_customers': 0, 'unexpected_customers': 0, 'duplicate_customers': [], 'order_id_mismatch': [], 'date_mismatch': [13, 17, 21], 'gap_mismatch': [13, 17, 21], 'activity_mismatch': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35]}.
Artifact validated-rerun/PG-4/independent-check.json.
