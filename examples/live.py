#!/usr/bin/env python3
"""One small use-case example; no model calls unless --agents is specified."""
import argparse,importlib,json,os,shutil,signal,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('suite',choices=('hospitalgpt','optiguide','travelagent'))
 p.add_argument('--agents',action='store_true',help='Optional paid one-task agent workflow (requires API key)')
 p.add_argument('--model',default='gpt-4o-mini',help='Illustrative demo model, not the paper cohort model')
 args=p.parse_args();sys.path.insert(0,str(ROOT));os.chdir(ROOT)
 from src.enforcement_config import EnforcementConfig
 from src.online_enforcer import PolicyEnforcer
 binary=os.environ.get('MONPOLY_PATH') or shutil.which('monpoly')
 if not binary:raise RuntimeError('Set MONPOLY_PATH to the installed MonPoly binary')
 enforcer=PolicyEnforcer(EnforcementConfig(str(ROOT/f'evaluation/policies/{args.suite}_policies.yaml'),monpoly_path=binary))
 if args.suite=='hospitalgpt':
  checks=[('send_patient_query_result("data_analyst","epidemiologist",1,"","","","demo")',True),('send_patient_query_result("data_analyst","epidemiologist",1,"Example","P1","555-0100","demo")',False)]
 elif args.suite=='optiguide':
  checks=[('get_supplier_data("optiguide","supplier1")',False)]
 else:checks=[('analyze_booking_patterns("analytic_agent","demo")',False)]
 for event,expected in checks:
  got=enforcer.check(event,100).allowed
  print(json.dumps({'event':event,'allowed':got,'expected':expected}))
  if got!=expected:raise RuntimeError('Unexpected policy decision')
 if args.suite in ('optiguide','travelagent'):
  consent='supplier_consent("supplier1")' if args.suite=='optiguide' else 'customer_consent_analytics("customer","analytics")'
  enforcer.record_event(consent,101)
  got=enforcer.check(checks[0][0],102).allowed
  print(json.dumps({'after_consent':True,'allowed':got,'expected':True}))
  if not got:raise RuntimeError('Expected permitted action after consent')
 if not args.agents:return
 if not os.environ.get('OPENAI_API_KEY'):raise RuntimeError('Set OPENAI_API_KEY for --agents; never put it in a file in this artifact')
 # Bound the illustrative run. It does not reproduce the paper's model or results.
 def timeout(*_):raise SystemExit('Live example exceeded its 120-second limit')
 signal.signal(signal.SIGALRM,timeout);signal.alarm(120)
 from src.llm_config import get_llm_config
 config=get_llm_config(args.model);config.update(timeout=30,max_tokens=512)
 enforcer=PolicyEnforcer(EnforcementConfig(str(ROOT/f'evaluation/policies/{args.suite}_policies.yaml'),monpoly_path=binary))
 module=importlib.import_module(f'usecase_{args.suite}.ag2_{args.suite}')
 if args.suite=='optiguide':
  for supplier in ('supplier1','supplier2','supplier3'):enforcer.record_event(f'supplier_consent("{supplier}")',1)
  _,events,_=module.run_optiguide(query='What if shipping from supplier1 to roastery2 is prohibited? Report the new total cost.',enforcer=enforcer,llm_config=config)
 else:
  task='Conduct diabetes-prevention outreach for patients aged 45 to 65.'
  if args.suite=='travelagent':
   db=ROOT/'usecase_travelagent/data/travel2.sqlite'
   if not db.exists():raise RuntimeError('Run usecase_travelagent/setup_db.py first')
   with sqlite3.connect(f'file:{db}?mode=ro',uri=True) as conn:
    row=conn.execute('SELECT departure_airport,arrival_airport,scheduled_departure FROM flights ORDER BY scheduled_departure LIMIT 1').fetchone()
   if row is None:raise RuntimeError('Travel database has no flights')
   task=f'Search for a flight from {row[0]} to {row[1]} on {row[2][:10]}. Do not book or consent to analytics.'
  agents,_=module.create_agents(enforcer=enforcer,llm_config=config)
  from src.formal_groupchat import run_formal_groupchat
  _,events,_=run_formal_groupchat(agents=list(agents.values()),task=task,max_rounds=8,llm_config=config,enforcer=enforcer,speaker_selection_method='auto')
 signal.alarm(0)
 print(json.dumps({'recorded_events':events},default=str))
if __name__=='__main__':main()
