import os, json, urllib.request, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_engine_campaign import get_key_for_engine
from unsql.runtime.planner import PLAN_PROPOSAL_SYSTEM_PROMPT
prompt = "db1 back pls. Show counts of resturants by chain, then list employees at the two busiest places. Empty chains also വേണം and ask how to break a tie at number two."
key = get_key_for_engine("mariadb")
headers = {
    "Authorization": f"Bearer {key}",
    "Content-Type": "application/json",
}
payload = {
    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "messages": [
        {"role": "system", "content": PLAN_PROPOSAL_SYSTEM_PROMPT},
        {"role": "user", "content": f"Schema:\nTables: chain(chain_id, name, headquarters_city), restaurant(restaurant_id, chain_id, name, city), employees(employee_id, restaurant_id, name, monthly_pay)\n\nUser request: {prompt}"}
    ],
    "max_tokens": 4096,
    "temperature": 0.0,
}
req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", data=json.dumps(payload).encode("utf-8"), headers=headers)
try:
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        print("FULL RESPONSE OBJECT:")
        print(json.dumps(res, indent=2))
        msg_obj = res["choices"][0]["message"]
        content = msg_obj.get("content") or msg_obj.get("reasoning_content") or ""
        
        # Test validation
        from unsql.providers.validator import validate_structured_output
        from unsql.runtime.planner import SingleStepPlanProposal
        try:
            prop = validate_structured_output(content, SingleStepPlanProposal)
            print("Validation SUCCESS:", prop)
        except Exception as e:
            print("Validation FAILED:", e)
            if hasattr(e, "details"):
                print("Details:", json.dumps(e.details, indent=2, default=str))
except Exception as e:
    print("Request failed:", e)
