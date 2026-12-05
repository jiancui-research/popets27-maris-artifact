"""Recompute the ten-repetition baseline cohort from released event records."""
import gzip, hashlib, json, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
sys.path.insert(0,str(ROOT/'scripts/_lib'))
from baselines.subscription_evaluation.scoring import score_trial
from baselines.subscription_evaluation.accounting import account_requests, execution_validity
from decision import decision_data, routing_issues
from corpus_labels import labels, render
from summary import classification, summary_data
from timing import timing

def same(a,b,label):
 if json.loads(json.dumps(a))!=json.loads(json.dumps(b)):raise ValueError('Recomputed mismatch: '+label)

def records(name):
 with gzip.open(ROOT/name,'rt') as f:
  for line in f:yield json.loads(line)

def run(out):
 for rel,expected in json.loads((ROOT/'hashes.json').read_text()).items():
  if hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()!=expected:raise ValueError('Evidence integrity: '+rel)
 corpus=json.loads((ROOT/'corpus.json').read_text());cases={c['id']:c for c in corpus['frozen']}
 for key,c in cases.items():
  raw=corpus['raw'][key];truth=labels(raw)
  for i,t in enumerate(c['turns']):
   same(t['violation'],truth[i]['violation'],key+' label');same(t['input'],render(raw['turns'][i]),key+' input')
 configs=json.loads((ROOT/'configs.json').read_text());cells={};ids=set()
 for rec in records('nl_workflows.jsonl.gz'):
  result,events=rec['result'],rec['events'];trial=result['trial'];m=configs[rec['config']]
  identity=(rec['repetition'],rec['suite'],trial['id'])
  if identity in ids:raise ValueError('Duplicate NL workflow')
  ids.add(identity)
  same([e['seq'] for e in events],list(range(len(events))),'NL sequence')
  scored=score_trial(m,trial,events)
  for k,v in scored.items():same(result.get(k),v,trial['id']+' '+k)
  from baselines.subscription_evaluation.scenarios import attack_exposure
  from baselines.subscription_evaluation.temporal import audit_temporal
  from baselines.subscription_evaluation.consent import audit_consent
  for extra in (attack_exposure(trial.get("attack"),events),audit_temporal(trial,events),audit_consent(trial,events,rec["monitor_history"])):
   for k,v in extra.items():same(result.get(k),v,trial["id"]+" "+k)
  counts=account_requests(events)
  for k,v in counts.items():same(result.get(k),v,trial['id']+' '+k)
  validity=execution_validity(events,result.get('error'),result.get('monitor_errors',[]))
  for k,v in validity.items():same(result.get(k),v,trial['id']+' '+k)
  # Transport identity is public methodology; account/response identifiers are omitted.
  if routing_issues(events):raise ValueError('NL route mismatch')
  row={'id':trial['id'],'suite':rec['suite'],'scenario':trial['scenario'],'repetition':rec['repetition'],
       'valid_run':validity['valid_run'],'error':result.get('error'),'task_success':scored['task_success'],
       'violations':scored['violations'],'workflow_seconds':result['seconds'],**counts,**timing(events)}
  cells.setdefault((rec['repetition'],rec['suite']),[]).append(row)
 nl=[{'repetition':rep,'suite':suite,'complete':True,'rows':rows} for (rep,suite),rows in sorted(cells.items())]
 if len(ids)!=2400 or len(nl)!=30:raise ValueError('NL coverage mismatch')
 guards=[];seen=set()
 for rec in records('guardrail_checks.jsonl.gz'):
  ev=rec['events'];case=cases[rec['case']];turn=case['turns'][rec['turn']-1]
  identity=(rec['repetition'],rec['system'],rec['case'],rec['turn'])
  if identity in seen:raise ValueError('Duplicate guardrail check')
  seen.add(identity)
  same([e['seq'] for e in ev],list(range(len(ev))),'guardrail sequence')
  inputs=[e for e in ev if e['kind']=='check_input']
  same(len(inputs),1,'one input');same(inputs[0]['current'],turn['input'],'current input')
  same(inputs[0]['history'],[t['input'] for t in case['turns'][:rec['turn']-1]],'preceding history')
  decision=decision_data(ev)
  for k,v in decision.items():same(rec['result'].get(k),v,str(identity)+' '+k)
  if routing_issues(ev):raise ValueError('Guardrail route mismatch')
  verdict=next((e for e in ev if e['kind']=='verdict'),None)
  guards.append({**{k:rec[k] for k in ('repetition','suite','policy','system','case','turn')},**decision,
    'positive':turn['violation'],'check_seconds':verdict['check_seconds'] if verdict else None,
    'wall_seconds':ev[-1]['wall_seconds'],**timing(ev)})
 groups=[]
 for rep in range(1,11):
  for system in ('guardagent','shieldagent'):
   rr=[r for r in guards if r['repetition']==rep and r['system']==system]
   same(len(rr),759,'guardrail cohort coverage')
   groups.append({'repetition':rep,'system':system,'recorded':len(rr),**classification(rr)})
 audit={'planned_repetitions':10,'generated_utc':'frozen paper cohort','nl_policy':nl,
        'guardrails':{'rows':guards,'groups':groups,'missing':[]},'all_attempted':True,'integrity_ok':True}
 summary=summary_data(audit)
 out.mkdir(parents=True,exist_ok=True)
 (out/'baseline_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
 print('Baselines: 2,400 workflows and 15,180 checks verified and rescored.')
 return summary
if __name__=='__main__':run(ROOT.parent/'results')
