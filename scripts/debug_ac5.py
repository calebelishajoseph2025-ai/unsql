import os
import json
from unsql.cli import _create_default_adapter
from unsql.providers.adapters import resolve_provider_for_model
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.planner import SingleStepPlanner

ad = _create_default_adapter("access:///.unsql-local/access/unsql_working.accdb")
gm = GroundingManager()
grounding = gm.capture(ad)
prov = resolve_provider_for_model("poolside/laguna-xs-2.1")
planner = SingleStepPlanner()
plan = planner.propose_plan(
    "copy this year's orders into a new table, then update the new table's status to archived, then show both counts",
    grounding,
    prov,
)
print("Plan assumptions:", plan.assumptions)
for i, s in enumerate(plan.steps):
    print(f"\nStep {i}: id={s.step_id} cat={s.category} purpose={s.purpose}")
    print(f"  targets={[t.name for t in s.targets]}")
    print(f"  preconditions={s.preconditions}")
    print(f"  postconditions={s.postconditions}")
    sql, _ = planner.propose_statement(s, grounding, prov, dialect="access")
    print(f"  proposed SQL: {sql}")
