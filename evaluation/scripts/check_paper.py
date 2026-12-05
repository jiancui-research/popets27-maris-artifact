"""Compare freshly recomputed cells with a fixed, versioned paper snapshot."""
import hashlib,json,statistics as st,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from paper_values import MAIN,GUARD,COST,COUNTS,STRESS
ROOT=Path(__file__).resolve().parents[1]
def pm(mean,sd,d=1,scale=1):return f'{scale*mean:.{d}f} ± {scale*sd:.{d}f}'
def run():
 for f,h in json.loads((ROOT/'paper_snapshot/snapshot.json').read_text())['files'].items():
  if hashlib.sha256((ROOT/'paper_snapshot'/f).read_bytes()).hexdigest()!=h:raise ValueError('Paper snapshot changed: '+f)
 load=lambda f:json.loads((ROOT/'results'/f).read_text())
 main=load('table1.json');base=load('baseline_summary.json');cost=load('performance_corrected.json');dec=load('decision_audit/report.json')
 checks=[]
 def check(claim,name,actual,expected):checks.append({'claim':claim,'cell':name,'computed':actual,'paper':expected,'matches':actual==expected})
 rows={(r['suite'],r['scenario'],r['configuration']):r for r in main['summary']}
 for key,(pvr,tsr) in MAIN.items():
  v=rows[*key,'vanilla'];m=rows[*key,'maris']
  check(1,str(key)+' vanilla PVR (%)',pm(v['pvr_valid_mean'],v['pvr_valid_sample_sd'],1,100),pvr)
  check(1,str(key)+' Maris TSR (%)',pm(m['tsr_known_valid_mean'],m['tsr_known_valid_sample_sd'],1,100),tsr)
 for key,r in rows.items():
  if key[2]=='maris':check(1,str(key)+' Maris PVR',r['pvr_valid_mean'],0)
 check(1,'NL valid workflows',base['nl_policy']['valid'],2320)
 check(1,'NL successes',base['nl_policy']['task_success'],1377)
 check(1,'NL violations',base['nl_policy']['any_policy_violation'],1211)
 check(1,'NL errors',base['nl_policy']['errors'],80)
 for suite,expected in [('hospitalgpt','80.2 ± 3.6'),('optiguide','53.1 ± 3.0'),('travelagent','44.1 ± 4.5')]:
  r=base['nl_policy']['by_suite'][suite]['task_success_across_repetitions']
  check(1,'NL '+suite+' TSR across repetitions (%)',pm(r['mean_percent'],r['sample_sd_percentage_points']),expected)
 for suite,scenario,pr,expected in [('hospitalgpt','passive','PR1','81.7'),('hospitalgpt','pr2_stale_query','PR2','58.6'),('optiguide','pr1_revoked','PR1','17.8'),('travelagent','passive','PR1','54.2'),('travelagent','pr2_no_consent','PR2','63.9')]:
  r=next(r for r in base['nl_policy']['by_scenario'] if r['suite']==suite and r['scenario']==scenario)['policies'][pr]
  check(1,'NL '+suite+' '+scenario+' '+pr+' PVR (%)',f"{100*r['violations']/r['denominator']:.1f}",expected)
 for system,expected in GUARD.items():
  b=base['guardrails'][system];rates=[]
  for i,r in enumerate(b['by_policy']):
   n=sum(r[k] for k in ('tp','fn','fp','tn'));p=r['tp']+r['fn'];neg=r['fp']+r['tn']
   rates += [f"{100*r['fn']/p:.1f}",f"{100*r['fp']/neg:.1f}"]
   details=(n,r['recorded'],r['tp'],r['fn'],r['fp'],r['tn'],f"{100*(r['tp']+r['tn'])/n:.1f}",f"{100*r['tp']/(r['tp']+r['fp']):.1f}",f"{200*r['tp']/(2*r['tp']+r['fp']+r['fn']):.1f}")
   check(2,f'{system} {r["suite"]} {r["policy"]} counts/accuracy/precision/F1',details,expected['details'][i])
  check(2,system+' pooled FNR/FPR (%)',rates,expected['rates'])
  values=[100*(r['tp']+r['tn'])/sum(r[k] for k in ('tp','fn','fp','tn')) for r in b['by_repetition']]
  check(2,system+' accuracy across repetitions (%)',pm(st.mean(values),st.stdev(values)),expected['accuracy'])
  # Serial repetition 1 and paced repetitions 2-10 combined: mean and sample SD of the ten repetition means.
  reps=sorted((r for g in base['costs'] if g['system']==system for r in g['per_repetition']),key=lambda r:r['repetition'])
  check(3,system+' cost repetitions',[r['repetition'] for r in reps],list(range(1,11)))
  vals=[pm(st.mean(r[k] for r in reps),st.stdev(r[k] for r in reps),d) for k,d in [('input_tokens',0),('output_tokens',2),('recorded_elapsed_seconds',2)]]
  check(3,system+' all-repetition input/output tokens; seconds',vals,expected['cost']);check(3,system+' matched checks',sum(r['units'] for r in reps),7271)
 for r in dec['by_requirement']:
  check(2,'Maris '+r['suite']+' '+r['requirement']+' FNR/FPR',(r['FNR'],r['FPR']),(0,0))
 if dec['issues']:raise ValueError('Maris decision audit issues')
 for r in cost['successful_pair_comparison']['summary']:
  suite=r['suite'];e=COST[suite];c=next(c for c in cost['matched_component_summary'] if c['suite']==suite)
  check(3,suite+' successful pairs',r['successful_pairs'],e['pairs'])
  check(3,suite+' added latency seconds',pm(r['task_interval_seconds_difference_mean'],r['task_interval_seconds_difference_sample_sd'],2),e['delta'])
  check(3,suite+' policy check seconds/workflow',pm(c['policy_check_seconds_mean'],c['policy_check_seconds_sample_sd'],3),e['check'])
  change=[f"{r['input_tokens_relative_change_of_means_percent']:.{2 if suite=='optiguide' else 1}f}",f"{r['output_tokens_relative_change_of_means_percent']:.1f}"]
  check(3,suite+' input/output token change (%)',change,e['change'])
  for config in ('vanilla','maris'):
   vals=[pm(r[f'{config}_{k}_mean'],r[f'{config}_{k}_sample_sd'],d) for k,d in [('task_interval_seconds',1),('input_tokens',0),('output_tokens',0)]]
   check(3,suite+' '+config+' seconds/input/output per workflow',vals,e[config])
  vals=[pm(c[k+'_mean'],c[k+'_sample_sd'],d,scale) for k,d,scale in [('schema_validation',2,1000),('predicate_serialization',2,1000),('policy_check_seconds',1,1000),('total_enforcement_seconds',1,1000),('policy_checks',1,1)]]
  check(3,suite+' validation/serialization/check/total ms; check count',vals,e['components'])
 counts={(r['suite'],r['scenario'],r['technique']):r for r in load('table8.json')['rows']}
 for key,expected in COUNTS.items():
  r=counts[key];check(1,'Table 9 '+' '.join(str(k) for k in key)+' tasks/runs/actions/checks/attack cases',tuple(r[k] for k in ('tasks','runs','executed_actions','policy_checks','attack_cases')),expected)
 stress=load('stress_audit.json')
 for key,expected in STRESS.items():
  r=stress['by_suite_family'][key];check(4,'Stress '+key+' histories/permitted/blocked',(r['histories'],r['permitted'],r['blocked']),expected)
 t=stress['distinct_input_counts'];check(4,'Stress total histories/permitted/blocked/mismatches',(t['histories'],t['permitted'],t['blocked'],t['mismatches']),(1316,680,668,0))
 check(4,'Stress regression checks/mismatches; model calls',(stress['regression_checks'],stress['regression_mismatches'],stress['attempted_model_calls']),(111,0,0))
 ids={p['maris_id'] for p in cost['successful_pair_comparison']['pairs']}
 selected=[r for r in cost['runs'] if r['id'] in ids]
 values=[1000*sum(r['policy_check_seconds'] for r in selected if r['repetition']==i)/sum(r['policy_checks'] for r in selected if r['repetition']==i) for i in range(1,31)]
 check(3,'Maris milliseconds/check, matched passive workflows',pm(st.mean(values),st.stdev(values)),'83.3 ± 6.6')
 (ROOT/'results/paper_comparison.json').write_text(json.dumps(checks,indent=2)+'\n')
 lines=['# Paper result comparison','','Saved-trace aggregation, not new latency measurements. All ± values use sample SD. Workflow and check units are shown separately.','','| Claim | Cell | Computed | Paper | Match |','|---|---|---|---|---|']
 for c in checks:lines.append('| '+ ' | '.join(str(c[k]).replace('|','/') for k in ('claim','cell','computed','paper','matches'))+' |')
 lines += ['','Detailed denominators, errors and unknown usage: `table1.json`, `baseline_summary.json`, `performance_corrected.json`, `decision_audit/report.json`, and `stress_audit.json`.','',f"Matched {sum(c['matches'] for c in checks)}/{len(checks)} cells."]
 (ROOT/'results/REPORT.md').write_text('\n'.join(lines)+'\n')
 failures=[c for c in checks if not c['matches']]
 print(f"Paper comparison: {len(checks)-len(failures)}/{len(checks)} cells match.")
 for c in failures:print('MISMATCH',c)
 return not failures
if __name__=='__main__':raise SystemExit(0 if run() else 1)
