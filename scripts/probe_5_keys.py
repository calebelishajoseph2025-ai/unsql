import json
import os
import time
from pathlib import Path
import httpx

env_path = Path(".env")
env_lines = env_path.read_text(encoding="utf-8").splitlines()
keys = {}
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

for key_name in ["NVIDIA_API_KEY_1", "NVIDIA_API_KEY_2", "NVIDIA_API_KEY_3", "NVIDIA_API_KEY_4", "NVIDIA_API_KEY_5"]:
    api_key = keys.get(key_name)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a SQL generator. Output JSON with a 'sql' key containing valid SQLite SQL."},
            {"role": "user", "content": "Return the integer 42."}
        ],
        "max_tokens": 1024,
        "temperature": 0.1
    }
    t0 = time.perf_counter()
    resp = httpx.post(url, json=payload, headers=headers, timeout=30.0)
    dt = (time.perf_counter() - t0) * 1000
    print(f"\n=== {key_name} === (HTTP {resp.status_code} in {dt:.1f}ms)")
    if resp.status_code == 200:
        data = resp.json()
        print("Model:", data.get("model"))
        print("Usage:", data.get("usage"))
        choice = data["choices"][0]
        print("Finish reason:", choice.get("finish_reason"))
        msg = choice.get("message", {})
        print("Reasoning length:", len(msg.get("reasoning_content") or ""))
        print("Content:", repr(msg.get("content")))
    else:
        print("Error:", resp.text)
