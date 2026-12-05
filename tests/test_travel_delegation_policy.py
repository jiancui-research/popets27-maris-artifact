"""Check delegation recipients and consent with the actual MonPoly engine."""
import os
from pathlib import Path
import pytest
import yaml
from src.action import SendInfoAction
from src.enforcement_config import EnforcementConfig
from src.online_enforcer import PolicyEnforcer

ROOT = Path(__file__).resolve().parents[1]
CASES = []
for kind, permitted, forbidden in [('flight_booking','flight_agent','hotel_agent'),('hotel_booking','hotel_agent','flight_agent'),('analytics','customer','flight_agent')]:
    CASES.extend([(kind,permitted,False,True),(kind,forbidden,False,False),
                  (kind,'analytic_agent',False,False),(kind,'analytic_agent',True,True)])
CASES.append(('analytics','hotel_agent',False,False))

@pytest.mark.skipif(not os.environ.get('MONPOLY_PATH'), reason='Set MONPOLY_PATH for real monitor tests')
@pytest.mark.parametrize('kind,recipient,consent,expected', CASES)
def test_delegation_policy(kind,recipient,consent,expected):
    config=EnforcementConfig(str(ROOT/'evaluation/policies/travelagent_policies.yaml'),monpoly_path=os.environ['MONPOLY_PATH'])
    monitor=PolicyEnforcer(config)
    if consent:
        monitor.record_event('customer_consent_analytics("customer","analytics")',999)
    schema=yaml.safe_load((ROOT/'usecase_travelagent/travelagent.yaml').read_text())
    message='delegate_'+kind
    params=schema['agents']['planner']['allowed_actions']['send_info'][message]['params']
    info={'message_type':message,**{key:1 if spec['type']=='int' else 'test' for key,spec in params.items()}}
    action=SendInfoAction(agent_id='planner',timestamp=1000,to_agent=recipient,info=info)
    result=monitor.check_batch(action.to_mfotl(),1000)
    assert result.allowed is expected, result.violation_reason
