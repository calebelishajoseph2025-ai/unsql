import os, json, urllib.request, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_engine_campaign import get_key_for_engine

key = get_key_for_engine("mariadb")
headers = {
    "Authorization": f"Bearer {key}",
    "Content-Type": "application/json",
}

sys_msg = "You are the deterministic database planner for UNSQL. Output ONLY a valid JSON object matching the SingleStepPlanProposal schema. You MUST emit the final JSON in the assistant message content. Do not stop inside reasoning."
test_prompt = "db1 back pls. Show counts of resturants by chain, then list employees at the two busiest places. Empty chains also വേണം and ask how to break a tie at number two."

payload = {
    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "messages": [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": f"Schema:\nTables: chain(chain_id, name, headquarters_city), restaurant(restaurant_id, chain_id, name, city), employees(employee_id, restaurant_id, name, monthly_pay)\n\nUser request: {test_prompt}"}
    ],
    "max_tokens": 4096,
    "temperature": 0.0,
}
req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=headers)
with urllib.request.urlopen(req, timeout=60) as resp:
    res = json.loads(resp.read().decode("utf-8"))
    msg = res["choices"][0]["message"]
    print("CONTENT:", repr(msg.get("content")))
    print("REASONING:", repr(msg.get("reasoning_content")))
    print("FINISH REASON:", res["choices"][0]["finish_reason"])
