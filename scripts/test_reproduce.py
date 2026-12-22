import os
import traceback
from unsql.cli import _create_default_adapter
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.gateway import ExecutionGateway
from unsql.providers.adapters import resolve_provider_for_model
from unsql.policy.managed import load_managed_policy

for env_name in ('.env', '.env.test'):
    if os.path.exists(env_name):
        with open(env_name, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    k, v = k.strip(), v.strip().strip("'\"")
                    if k not in os.environ:
                        os.environ[k] = v

try:
    provider = resolve_provider_for_model('nvidia/nemotron-3-ultra-550b-a55b')
    adapter = _create_default_adapter(os.environ['UNSQL_TEST_ORACLE_DSN'])
    gw = ExecutionGateway(adapter, managed_policy=load_managed_policy())
    orch = SessionOrchestrator(gateway=gw, default_provider=provider)

    prompt = 'create a db called restauratn with 7 attributes and insert 8 rows of sample data in it'
    res = orch.execute_turn(prompt, mode='plan')
    print('Outcome:', res.outcome)
    print('Summary:', res.summary)
    for sr in res.step_results:
        print('Step result:', sr.step_id, sr.status, sr.error)
except Exception as e:
    traceback.print_exc()
