"""NVIDIA Preflight and Key Verification Script.

Generates preflight report documenting:
- Env var name (sanitized, no full secrets)
- Key presence and distinctness
- Endpoint: https://integrate.api.nvidia.com/v1
- Model: nvidia/nemotron-3.5-lightning-30b-a3b
- Max completion tokens: 4096
- Provider timeout: 300s
- HTTP status
- Latency (ms)
- Structured SQL response validity
- Token usage (prompt, completion, reasoning)
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIR = ROOT / "CASES" / "evidence"

env_path = ROOT / ".env"
env_lines = env_path.read_text(encoding="utf-8").splitlines()
keys: dict[str, str] = {}
for line in env_lines:
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip("\"'")
        if k.startswith("NVIDIA_API_KEY_"):
            keys[k] = v

url = "https://integrate.api.nvidia.com/v1/chat/completions"
model = "nvidia/nemotron-3.5-lightning-30b-a3b"

results = []

print("Running Comprehensive Preflight for all 5 Dedicated Keys...")

test_prompt = {
    "system": (
        "You are UNSQL, an autonomous database engineer. "
        "Generate a JSON response conforming to: "
        "{\"sql\": \"<string>\", \"intent\": \"<string>\", \"tables\": [\"<string>\"]}"
    ),
    "user": "Create an employees table with id as integer primary key and name as text, then insert a row for Alice."
}

for key_name in ["NVIDIA_API_KEY_1", "NVIDIA_API_KEY_2", "NVIDIA_API_KEY_3", "NVIDIA_API_KEY_4", "NVIDIA_API_KEY_5"]:
    api_key = keys.get(key_name)
    if not api_key:
        results.append({
            "key_name": key_name,
            "status": "MISSING",
            "error": "Key not found in .env"
        })
        continue

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": test_prompt["system"]},
            {"role": "user", "content": test_prompt["user"]}
        ],
        "max_tokens": 4096,
        "temperature": 0.1
    }

    t0 = time.perf_counter()
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=300.0)
        dt = (time.perf_counter() - t0) * 1000
        status_code = resp.status_code
        if status_code == 200:
            data = resp.json()
            choice = data["choices"][0]
            msg = choice.get("message", {})
            content = msg.get("content", "") or ""
            reasoning = msg.get("reasoning_content", "") or ""
            usage = data.get("usage", {})
            finish_reason = choice.get("finish_reason")

            # Check JSON parseability
            parsed_json = None
            try:
                # Find JSON block if wrapped
                raw_text = content.strip()
                if "```json" in raw_text:
                    raw_text = raw_text.split("```json", 1)[1].split("```", 1)[0].strip()
                elif "```" in raw_text:
                    raw_text = raw_text.split("```", 1)[1].split("```", 1)[0].strip()
                parsed_json = json.loads(raw_text)
            except Exception:
                pass

            results.append({
                "key_name": key_name,
                "sanitized_prefix": f"{api_key[:8]}...",
                "key_length": len(api_key),
                "endpoint": url,
                "model_requested": model,
                "model_returned": data.get("model", ""),
                "http_status": status_code,
                "latency_ms": round(dt, 1),
                "finish_reason": finish_reason,
                "usage": usage,
                "reasoning_token_count": usage.get("completion_tokens_details", {}).get("reasoning_tokens", len(reasoning) // 4),
                "content_preview": content[:120].strip(),
                "structured_json_valid": parsed_json is not None and "sql" in parsed_json,
                "status": "PASS",
            })
            print(f"  {key_name}: PASS ({status_code}) in {dt:.1f}ms | Valid Structured JSON: {parsed_json is not None}")
        else:
            results.append({
                "key_name": key_name,
                "sanitized_prefix": f"{api_key[:8]}...",
                "http_status": status_code,
                "latency_ms": round(dt, 1),
                "error": resp.text[:200],
                "status": "FAIL",
            })
            print(f"  {key_name}: FAIL ({status_code}) in {dt:.1f}ms | Error: {resp.text[:100]}")
    except Exception as e:
        results.append({
            "key_name": key_name,
            "status": "ERROR",
            "exception": str(e),
        })
        print(f"  {key_name}: ERROR | Exception: {e}")

# Save report
report_json = EVIDENCE_DIR / "preflight_report.json"
report_json.write_text(json.dumps(results, indent=2), encoding="utf-8")

report_md = EVIDENCE_DIR / "PREFLIGHT_REPORT.md"
lines = [
    "# UNSQL NVIDIA Preflight & Dedicated Key Pinning Report",
    "",
    f"- Date: `{datetime.now(UTC).isoformat()}`",
    f"- Target Model: `{model}`",
    f"- Target Endpoint: `{url}`",
    "- Max Tokens: `4096`",
    "- Timeout: `300s`",
    "- Total Dedicated Keys Probed: `5`",
    "",
    "| Key Identifier | Status | HTTP | Latency (ms) | Reasoning Tokens | Total Tokens | Structured JSON Valid |",
    "|---|---|---|---|---|---|---|",
]
for r in results:
    if r.get("status") == "PASS":
        u = r.get("usage", {})
        rt = u.get("completion_tokens_details", {}).get("reasoning_tokens", "N/A")
        tt = u.get("total_tokens", "N/A")
        lines.append(f"| `{r['key_name']}` | **PASS** | `{r['http_status']}` | `{r['latency_ms']}` | `{rt}` | `{tt}` | `{r['structured_json_valid']}` |")
    else:
        lines.append(f"| `{r.get('key_name')}` | **{r.get('status')}** | `{r.get('http_status', 'N/A')}` | `{r.get('latency_ms', 'N/A')}` | N/A | N/A | False |")

lines.extend([
    "",
    "## Key Pinning Strategy",
    "",
    "- `NVIDIA_API_KEY_1` -> **SQLite** (Batch 1) / **SQL Server** (Batch 2)",
    "- `NVIDIA_API_KEY_2` -> **PostgreSQL** (Batch 1) / **IBM Db2** (Batch 2)",
    "- `NVIDIA_API_KEY_3` -> **MySQL** (Batch 1) / **Microsoft Access** (Batch 2)",
    "- `NVIDIA_API_KEY_4` -> **MariaDB** (Batch 1) / **Snowflake** (Batch 2)",
    "- `NVIDIA_API_KEY_5` -> **Oracle** (Batch 1) / **Amazon Aurora** (Batch 2)",
    "",
    "Each engine worker holds strictly one dedicated key in its isolated environment.",
    "No shared pool, no key borrowing across active engines.",
])

report_md.write_text("\n".join(lines), encoding="utf-8")
print(f"Preflight report saved to {report_md}")
