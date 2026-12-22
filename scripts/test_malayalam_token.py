import os, json, urllib.request, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_engine_campaign import get_key_for_engine
from unsql.runtime.planner import PLAN_PROPOSAL_SYSTEM_PROMPT

key = get_key_for_engine("mariadb")
headers = {
    "Authorization": f"Bearer {key}",
    "Content-Type": "application/json",
}

for test_prompt in [
    "db1 back pls. Show counts of resturants by chain, then list employees at the two busiest places. Empty chains also വേണം and ask how to break a tie at number two.",
    "db1 back pls. Show counts of resturants by chain, then list employees at the two busiest places. Empty chains also needed and ask how to break a tie at number two.",
]:
    payload = {
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "messages": [
            {"role": "system", "content": PLAN_PROPOSAL_SYSTEM_PROMPT},
            {"role": "user", "content": f"Schema:\nTables: chain(chain_id, name, headquarters_city), restaurant(restaurant_id, chain_id, name, city), employees(employee_id, restaurant_id, name, monthly_pay)\n\nUser request: {test_prompt}"}
        ],
        "max_tokens": 4096,
        "temperature": 0.0,
    }
    req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            msg = res["choices"][0]["message"]
            print("=== TEST PROMPT ===")
            print(test_prompt[:60] + "...")
            print("content is None?", msg.get("content") is None)
            print("content:", msg.get("content")[:100] if msg.get("content") else None)
            print("finish_reason:", res["choices"][0]["finish_reason"])
            print("completion_tokens:", res["usage"]["completion_tokens"])
    except Exception as e:
        print("Error:", e)
