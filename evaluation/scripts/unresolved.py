"""Account for excluded partial executions without treating them as completed runs."""
import gzip,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import reproduce
from baselines.subscription_evaluation.accounting import account_requests,execution_validity

def run():
 manifest=json.loads((ROOT/'manifest.json').read_text());entries={r['id']:r for r in manifest['runs'] if r['state']!='recorded'}
 rows=[];seen=set();cache={}
 with gzip.open(ROOT/'unresolved.jsonl.gz','rt') as f:
  for line in f:
   rec=json.loads(line);entry=entries[rec['id']];result=rec['result'];events=rec['events']
   if rec['id'] in seen:raise ValueError('Duplicate partial trace')
   seen.add(rec['id'])
   if [e['seq'] for e in events]!=list(range(len(events))):raise ValueError('Partial trace sequence mismatch')
   config=json.loads((ROOT/entry['config']).read_text())
   counts=account_requests(events)
   for k,v in counts.items():
    if result.get(k)!=v:raise ValueError('Partial request accounting mismatch: '+rec['id']+' '+k)
   validity=execution_validity(events,result.get('error'),result.get('monitor_errors',[]))
   if validity['valid_run'] or result['valid_run']:raise ValueError('Excluded execution unexpectedly valid')
   metrics=reproduce.score_recorded_trial(config,result['trial'],events,entry,manifest['evaluated_source_versions'],cache)
   for k,v in metrics.items():
    if result.get(k)!=json.loads(json.dumps(v)):raise ValueError('Partial score mismatch: '+rec['id']+' '+k)
   rows.append({'id':rec['id'],'suite':entry['suite'],'configuration':entry['configuration'],'repetition':entry['repetition'],'error':result.get('error'),'observed_violations_before_failure':metrics['violations'],**counts})
 if seen!=set(entries):raise ValueError('Partial evidence coverage mismatch')
 report={'excluded_executions':len(rows),'usage_unknown_requests':sum(r['usage_unknown_requests'] for r in rows),'reported_input_tokens':sum(r['reported_prompt_tokens'] for r in rows),'reported_output_tokens':sum(r['reported_completion_tokens'] for r in rows),'rows':rows,'scope':'Excluded failed/partial executions; observed violations and known usage retained, never added to valid-run denominators.'}
 (ROOT/'results/unresolved.json').write_text(json.dumps(report,indent=2)+'\n')
 print(f"Excluded partial traces: {len(rows)} verified; {report['usage_unknown_requests']} requests with unknown usage retained.")
if __name__=='__main__':run()
