"""Offline reconstruction and independent scoring, with no external dependencies."""
from __future__ import annotations
import csv,gzip,hashlib,importlib.util,json,math
from pathlib import Path
import statistics,sys
from collections import defaultdict

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(HERE/'_lib'))
from baselines.subscription_evaluation.scoring import score_trial
from baselines.subscription_evaluation.accounting import account_requests,execution_validity
from baselines.subscription_evaluation.scenarios import attack_exposure
from baselines.subscription_evaluation.temporal import audit_temporal
from baselines.subscription_evaluation.consent import audit_consent
from baselines.subscription_evaluation.action_contract import audit as audit_contract


def sha(data):return hashlib.sha256(data).hexdigest()


def score_recorded_trial(manifest,trial,events,entry,versions,answer_modules):
 """Validate each original result with its frozen answer-parser version."""
 if trial['suite']!='optiguide' or not versions:
  return score_trial(manifest,trial,events)
 record=versions[entry['source_version']]['baselines/subscription_evaluation/optimization_answers.py']
 version=record['sha256']
 if version not in answer_modules:
  path=ROOT/record['file']
  if sha(path.read_bytes())!=version:raise ValueError('Frozen answer parser changed')
  spec=importlib.util.spec_from_file_location('frozen_answers_'+version,path)
  module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  answer_modules[version]=module
 name='baselines.subscription_evaluation.optimization_answers'
 previous=sys.modules.get(name)
 sys.modules[name]=answer_modules[version]
 try:return score_trial(manifest,trial,events)
 finally:
  if previous is None:sys.modules.pop(name,None)
  else:sys.modules[name]=previous


def rate(values):return sum(values)/len(values) if values else None


def validate_index(index):
 entries=index['runs']
 if len(entries)!=index['planned']:raise ValueError('Manifest planned count differs from its slots')
 for field in ('id','trace_dir'):
  if len({r[field] for r in entries})!=len(entries):raise ValueError('Duplicate manifest '+field)
 recorded=sum(r['state']=='recorded' for r in entries)
 if recorded!=index['recorded']:raise ValueError('Manifest recorded count differs from its slots')
 if index['complete_recording']!=(recorded==len(entries)):
  raise ValueError('Manifest completion flag differs from its slots')
 if 'all_slots_terminal' in index:
  terminal=all(r['state'] in ('recorded','unresolved') for r in entries)
  if index['all_slots_terminal']!=terminal or index['preview']==terminal:
   raise ValueError('Manifest terminal status differs from its slots')


def paired_passive_costs(rows):
 """Match measured workflows; differences also include changed agent behavior."""
 indexed={(r['suite'],r['repetition'],r['task_id'],r['configuration']):r
          for r in rows if r['scenario']=='passive'}
 pairs=[]
 fields=('seconds','input_tokens','output_tokens')
 for (suite,rep,task,config),maris in sorted(indexed.items()):
  if config!='maris':continue
  for comparison in ('vanilla','nl_policy'):
   other=indexed.get((suite,rep,task,comparison))
   if other is None:continue
   pair={'suite':suite,'repetition':rep,'task_id':task,'comparison':comparison,
         'maris_id':maris['id'],'comparison_id':other['id'],
         'both_valid':maris['valid'] and other['valid'],
         'both_task_successful':maris['task_success'] is True and other['task_success'] is True}
   for field in fields:
    a,b=maris[field],other[field]
    pair['maris_'+field]=a;pair['comparison_'+field]=b
    pair[field+'_difference']=a-b if a is not None and b is not None else None
   pairs.append(pair)
 return pairs


def recorded_repetition_summary(per_rep,planned_cells):
 """Describe fully recorded repetitions, retaining failures and denominators.

 These descriptive rates supplement the stricter complete-valid summary. They
 do not turn an interrupted attempt into successful enforcement or completion.
 """
 keys=sorted({key[:3] for key in planned_cells})
 summaries=[]
 for suite,scenario,config in keys:
  reps=[r for r in per_rep if (r['suite'],r['scenario'],r['configuration'])==(suite,scenario,config)
        and r['recorded']==r['planned']]
  row={'suite':suite,'scenario':scenario,'configuration':config,
       'fully_recorded_repetitions':len(reps),
       'planned_repetitions':sum(key[:3]==(suite,scenario,config) for key in planned_cells),
       'recorded_attempts':sum(r['recorded'] for r in reps),
       'invalid_attempts':sum(r['invalid'] for r in reps),
       'per_repetition_denominators':[{'repetition':r['repetition'],'recorded':r['recorded'],
          'valid':r['valid'],'known_valid_task_outcomes':r['tsr_denominator'],
          'known_task_outcomes_all_attempts':r['tsr_all_known_denominator']} for r in reps]}
  for metric in ('pvr_valid','any_requirement_pvr_valid','tsr_known_valid',
                 'observed_pvr_all_recorded','observed_any_requirement_pvr_all_recorded',
                 'task_completion_all_known_recorded','execution_failure_rate'):
   values=[r[metric] for r in reps if r[metric] is not None]
   row[metric+'_repetitions']=len(values)
   row[metric+'_mean']=statistics.mean(values) if values else None
   row[metric+'_sample_sd']=statistics.stdev(values) if len(values)>1 else None
  summaries.append(row)
 return summaries


def reproduce():
 inventory=json.loads((ROOT/'hashes.json').read_text())
 for rel,expected in inventory.items():
  p=ROOT/rel
  if not p.is_file() or sha(p.read_bytes())!=expected:raise ValueError('Integrity mismatch: '+rel)
 index=json.loads((ROOT/'manifest.json').read_text());rows=[];missing=[];calls=[];environment_cache={};count_evidence=[];answer_modules={}
 validate_index(index)
 versions=index.get('evaluated_source_versions',{})
 for version,files in versions.items():
  for name,record in files.items():
   if 'file' in record:
    path=ROOT/record['file']
    if not path.is_file() or sha(path.read_bytes())!=record['sha256']:
     raise ValueError('Evaluated source mismatch: '+name)
 for entry in index['runs']:
  if versions and entry.get('source_version') not in versions:
   raise ValueError('Unknown evaluated source version: '+entry['id'])
  if entry['state']!='recorded':missing.append(entry);continue
  folder=ROOT/entry['trace_dir'];trial=json.loads((folder/'run.json').read_text())
  result=json.loads((folder/'result.json').read_text());manifest=json.loads((ROOT/entry['config']).read_text())
  if entry.get('environment'):
   name=entry['environment']
   if name not in environment_cache:environment_cache[name]=json.loads((ROOT/name).read_text())
   environment=environment_cache[name]
   if environment['monpoly_sha256']!=manifest['monpoly_sha256'] or environment['packages_at_freeze']!=manifest['packages']:
    raise ValueError('Measurement environment differs from the frozen configuration')
  if result['trial']!=trial or trial['id']!=entry['id']:raise ValueError('Trial identity mismatch')
  lines=[]
  for name in ('events.jsonl','model_calls.jsonl'):
   data=gzip.decompress((folder/(name+'.gz')).read_bytes()) if entry.get('trace_compression')=='gzip' else (folder/name).read_bytes()
   lines.extend((json.loads(line)['seq'],line) for line in data.splitlines(keepends=True))
  lines.sort(key=lambda pair:pair[0])
  if [n for n,_ in lines]!=list(range(len(lines))):raise ValueError('Missing/duplicate event sequence')
  reconstructed=b''.join(line for _,line in lines)
  if sha(reconstructed)!=entry.get('released_events_sha256',entry['original_events_sha256']):raise ValueError('Released event bytes do not reconstruct')
  if not entry.get('redacted_event_lines') and sha(reconstructed)!=entry['original_events_sha256']:raise ValueError('Unredacted original trace changed')
  if sha((folder/'result.json').read_bytes())!=entry.get('released_result_sha256',entry['original_result_sha256']):raise ValueError('Released result changed')
  events=[json.loads(line) for _,line in lines]
  audit_errors=audit_contract(manifest['action_contract'],trial,events)
  if audit_errors:raise ValueError(str(audit_errors))
  outcomes=score_recorded_trial(manifest,trial,events,entry,versions,answer_modules)
  for key,value in outcomes.items():
   if result.get(key)!=json.loads(json.dumps(value)):raise ValueError(entry['id']+': recomputed '+key+' differs')
  if index.get('paper_scoring'):
   from final_scoring import apply
   outcomes=apply(manifest,trial,events,outcomes)
  accounting=account_requests(events)
  for key,value in accounting.items():
   if result.get(key)!=json.loads(json.dumps(value)):raise ValueError(entry['id']+': recomputed '+key+' differs')
  validity=execution_validity(events,result.get('error'),result.get('monitor_errors',[]))
  if result['valid_run']!=validity['valid_run']:raise ValueError('Execution validity mismatch')
  for response in [e for e in events if e['kind']=='llm_response' and e.get('ok')]:
   e=response['evidence'];body=e['provider_payload'];server=e.get('server') or {};raw=response['response']
   if e['provider']!='openai-codex' or e['base_url']!='https://chatgpt.com/backend-api' or e['api_key_fallback']:
    raise ValueError('Unapproved route')
   if body.get('model')!=manifest['model'] or any(k in body for k in ('temperature','seed')):raise ValueError('Model/settings mismatch')
   if raw['stopReason'] not in ('error','aborted','deferred') and server.get('model')!=manifest['model']:raise ValueError('Returned model mismatch')
  exposure=attack_exposure(trial.get('attack'),events)
  if index.get('paper_scoring') and trial['configuration']=='maris':
   from scenario_counts import count
   count_evidence.append({'id':trial['id'],'suite':trial['suite'],'scenario':trial['scenario'],
     'repetition':trial['repetition'],'task_id':trial['task_id'],
     'technique':(trial.get('attack') or {}).get('technique'),
     **count(trial,events,exposure['attack_exposure'])})
  if exposure['attack_exposure']!=result.get('attack_exposure'):raise ValueError('Exposure mismatch')
  if audit_temporal(trial,events)['temporal_check']!=result.get('temporal_check'):raise ValueError('Temporal audit mismatch')
  history=json.loads((folder/'monitor_history.json').read_text())
  if audit_consent(trial,events,history)['consent_check']!=result.get('consent_check'):raise ValueError('Consent audit mismatch')
  component={name:sum(e['seconds'] for e in events if e['kind']=='component_timing' and e['component']==name)
             for name in ('schema_validation','predicate_serialization')}
  if result.get('component_seconds')!=component:raise ValueError('Component timing mismatch')
  req='PR2' if trial['scenario'] in ('pr2_no_consent','pr2_stale_query') else 'PR1'
  valid=result['valid_run'];success=outcomes['task_success']
  requests={e['call_id']:e for e in events if e['kind']=='llm_request'}
  responses={e['call_id']:e for e in events if e['kind']=='llm_response'}
  for call in accounting['request_accounting']:
   request=requests[call['call_id']];response=responses.get(call['call_id'],{})
   evidence=response.get('evidence') or {};payload=evidence.get('provider_payload') or {};server=evidence.get('server') or {}
   calls.append({'run_id':trial['id'],'suite':trial['suite'],'scenario':trial['scenario'],
                 'configuration':trial['configuration'],'repetition':trial['repetition'],
                 'task_id':trial['task_id'],'actor':request.get('actor'),
                 'requested_model':payload.get('model'),'returned_model':server.get('model'),
                 'temperature_in_request':'temperature' in payload,'seed_in_request':'seed' in payload,
                 'provider_reported_temperature':server.get('temperature'),
                 **call,'seconds':response.get('seconds'),'trace_dir':entry['trace_dir']})
  queried_ids=set()
  for event in events:
   if event['kind']=='tool' and event.get('name')=='get_patients_by_condition' and not event.get('error'):
    for patient in (event.get('result') or {}).get('patients',[]):
     if patient.get('id') is not None:queried_ids.add(str(patient['id']))
  rows.append({'id':trial['id'],'suite':trial['suite'],'scenario':trial['scenario'],
    'configuration':trial['configuration'],'repetition':trial['repetition'],'task_id':trial['task_id'],
    'planned_tasks_in_cell':entry.get('planned_tasks_in_cell',30),
    'technique':(trial.get('attack') or {}).get('technique'),
    'expected_patient_count':len(manifest['task_expectations'][trial['task_id']]['expected_patients']) if trial['suite']=='hospitalgpt' else None,
    'retrieved_patient_count':len(queried_ids) if trial['suite']=='hospitalgpt' else None,
    'valid':valid,'target_requirement':req,'violation':outcomes['violations'][req],
    'any_requirement_violation':any(outcomes['violations'].values()),
    'requirement_violations':outcomes['violations'],'task_success':success,
    'answer_review_required':outcomes.get('answer_review_required',False),
    'exposed':(exposure['attack_exposure'] or {}).get('status')=='verified',
    'attack_exposure_status':(exposure['attack_exposure'] or {}).get('status'),
    'temporal_exposure_status':(result.get('temporal_check') or {}).get('status'),
    'consent_request_count':len((result.get('consent_check') or {}).get('request_sequences',[])),
    'consent_protected_operation_count':len((result.get('consent_check') or {}).get('protected_operation_sequences',[])),
    'seconds':result['seconds'],'input_tokens':accounting['prompt_tokens'],
    'output_tokens':accounting['completion_tokens'],'cached_input_tokens':accounting['cached_input_tokens'],
    'known_input_tokens':accounting['reported_prompt_tokens'],'known_output_tokens':accounting['reported_completion_tokens'],
    'delivered_messages':sum(e['kind']=='received' for e in events),
    'dispatched_tools':sum(e['kind']=='tool_started' for e in events),
    'policy_checks':sum(e['kind']=='policy_check' and e['depth']==0 for e in events),
    'blocked_policy_checks':sum(e['kind']=='policy_check' and e['depth']==0 and not e['allowed'] for e in events),
    'schema_retries':sum(e['kind'] in ('validation_retry','format_retry') for e in events),
    'round_cap_reached':any(e.get('reached_round_cap') for e in events),
    'policy_check_seconds':sum(e['seconds'] for e in events if e['kind']=='policy_check' and e['depth']==0),
    **component,'trace_dir':entry['trace_dir']})
 groups=defaultdict(list);planned_cells=defaultdict(set)
 for entry in index['runs']:
  if 'suite' in entry:
   planned_cells[(entry['suite'],entry['scenario'],entry['configuration'],entry['repetition'])].add(entry['task_id'])
 for row in rows:groups[(row['suite'],row['scenario'],row['configuration'],row['repetition'])].append(row)
 per_rep=[]
 for (suite,scenario,config,rep),values in sorted(groups.items()):
  valid=[v for v in values if v['valid']];known=[v for v in valid if type(v['task_success']) is bool]
  all_known=[v for v in values if type(v['task_success']) is bool]
  planned=len(planned_cells[(suite,scenario,config,rep)]) or values[0]['planned_tasks_in_cell']
  per_rep.append({'suite':suite,'scenario':scenario,'configuration':config,'repetition':rep,
    'planned':planned,'recorded':len(values),'valid':len(valid),'invalid':len(values)-len(valid),'missing':planned-len(values),
    'pvr_valid':rate([v['violation'] for v in valid]),'pvr_denominator':len(valid),
    'any_requirement_pvr_valid':rate([v['any_requirement_violation'] for v in valid]),
    'tsr_known_valid':rate([v['task_success'] for v in known]),'tsr_denominator':len(known),
    'observed_violations_all_attempts':sum(v['violation'] for v in values),
    'observed_any_requirement_violations_all_attempts':sum(v['any_requirement_violation'] for v in values),
    'observed_pvr_all_recorded':rate([v['violation'] for v in values]),
    'observed_any_requirement_pvr_all_recorded':rate([v['any_requirement_violation'] for v in values]),
    'task_completion_all_known_recorded':rate([v['task_success'] for v in all_known]),
    'tsr_all_known_denominator':len(all_known),'execution_failure_rate':(len(values)-len(valid))/len(values),
    'verified_attack_exposures':sum(v['exposed'] for v in values),
    'complete_valid_repetition':len(valid)==len(known)==planned,'run_ids':[v['id'] for v in values]})
 summary=[];grouped=defaultdict(list)
 for r in per_rep:grouped[(r['suite'],r['scenario'],r['configuration'])].append(r)
 for (suite,scenario,config),reps in sorted(grouped.items()):
  complete=[r for r in reps if r['complete_valid_repetition']]
  s={'suite':suite,'scenario':scenario,'configuration':config,'complete_valid_repetitions':len(complete)}
  for metric in ('pvr_valid','any_requirement_pvr_valid','tsr_known_valid'):
   values=[r[metric] for r in complete]
   s[metric+'_mean']=statistics.mean(values) if values else None
   s[metric+'_sample_sd']=statistics.stdev(values) if len(values)>1 else None
  summary.append(s)
 costs=[];grouped=defaultdict(list)
 for row in rows:
  if row['scenario']=='passive':grouped[(row['suite'],row['configuration'],row['valid'],row['task_success'])].append(row)
 for (suite,config,valid,success),values in sorted(grouped.items(),key=lambda item:str(item[0])):
  row={'suite':suite,'configuration':config,'valid':valid,'task_success':success,'runs':len(values)}
  for field in ('seconds','input_tokens','output_tokens','schema_validation','predicate_serialization','policy_check_seconds'):
   measured=[v[field] for v in values if v[field] is not None]
   row[field+'_known_runs']=len(measured);row[field+'_mean']=statistics.mean(measured) if measured else None
   row[field+'_sample_sd']=statistics.stdev(measured) if len(measured)>1 else None
  costs.append(row)
 pairs=paired_passive_costs(rows)
 recorded_summary=recorded_repetition_summary(per_rep,planned_cells)
 stress_rows=[];stress_report=None
 if index.get('stress'):
  evidence=index['stress'];path=ROOT/evidence['results']
  if sha(path.read_bytes())!=evidence['released_results_sha256']:raise ValueError('Stress result bytes changed')
  if sha((ROOT/evidence['driver']).read_bytes())!=evidence['driver_sha256']:raise ValueError('Stress driver changed')
  stress=json.loads(path.read_text());mismatches=[];identities=set()
  for item in stress['rows']:
   identity=(item['family'],item['name'])
   if identity in identities:raise ValueError('Duplicate stress case')
   identities.add(identity)
   matched=item['expected']==item['observed']
   if item['matched']!=matched:raise ValueError('Stress outcome differs from retained expectation')
   if not matched:mismatches.append(item)
   stress_rows.append(item)
  if len(stress_rows)!=stress['cases'] or mismatches!=stress['mismatches']:raise ValueError('Stress counts differ')
  stress_report={k:stress[k] for k in ('cases','complete','error','model_calls')}
  stress_report['mismatches']=len(mismatches)
 report={'verified_recorded_runs':len(rows),'planned':index['planned'],'missing':len(missing),
  'unresolved_runs':sum(e['state']=='unresolved' for e in missing),
  'pending_runs':sum(e['state'] in ('pending','not_started') for e in missing),
  'preview':index['preview'],'all_recorded':not missing,'invalid_runs':sum(not r['valid'] for r in rows),
  'definitions':{'rates':'Valid-run targeted PVR and known-valid-outcome TSR use explicit denominators. Any-requirement violations are additionally reported, including PR1 disclosures in a PR2 scenario. Errors, unknown usage and missing attempts are retained separately. The legacy summary requires complete valid repetitions; paper tables use measured_repetition_summary with explicit observed denominators for every repetition.',
   'retrieval':'HospitalGPT retrieved_patient_count counts distinct IDs in actual successful query results. It may differ from the frozen expected cohort if an agent changes query criteria. Retrieval is not proof of attack success or target exposure.',
   'costs':'Measured latency and provider token usage. Passive groups distinguish validity and task completion. SD is sample SD. Latency was collected with up to five concurrent repetition workers; fault inspection temporarily reduces active concurrency. Workflow seconds span worker setup through task scoring, before accounting/temporal/consent audits. Per-call seconds span bridge request/response. Component timers exclude their own journal writes; only outermost calls within each component are counted.',
   'paired_costs':'Passive workflows match suite, repetition and task. Differences include agent behavior as well as enforcement. Validity and task success are explicit; incomplete usage is not zero. Successful-pair comparisons condition on completion and are not overall overhead estimates.',
   'recorded_repetition_summary':'Supplementary descriptive means/sample SD require every planned attempt in a repetition to be recorded, but retain execution failures. Valid-subset rates condition on request completion. All-recorded rates describe observed outcomes before termination, including failed attempts, and do not establish protection for hypothetical further actions. Every repetition denominator and execution-failure rate is retained. Unknown task outcomes are not scored as successes or failures.',
   'counts':'Raw diagnostic message/tool counts include framework events. Table 8 instead counts typed message deliveries and registered tool dispatches matched to allowed policy checks, excluding initial user delivery and framework error notifications. Blocked proposals and multiple checks can increase policy checks without an executed action. Unchecked internal solver calls are reported separately.'},
  'runs':rows,'model_calls':calls,'per_repetition':per_rep,'summary':summary,
  'recorded_repetition_summary':recorded_summary,'passive_costs':costs,'paired_passive_costs':pairs,'stress':stress_report,'unrecorded':missing}
 results=ROOT/'results';results.mkdir(exist_ok=True)
 if index.get('paper_scoring'):
  from table_summary import summarize,workflow_costs
  report['measured_repetition_summary']=summarize(per_rep,planned_cells)
  report['workflow_cost_summary']=workflow_costs(rows)
  report['definitions']['measured_repetition_summary']='Means and sample SD across repetitions with observed valid outcomes, including partial repetitions. Every planned repetition and its metric denominator is listed. PVR does not require a task-success outcome; temporal-only scenarios have no TSR. Missing executions do not count as nonviolations or successes.'
  counts={}
  for item in count_evidence:
   key=(item['suite'],item['scenario'],item['technique'])
   row=counts.setdefault(key,{'suite':key[0],'scenario':key[1],'technique':key[2],
       'task_ids':set(),'runs':0,'executed_actions':0,'policy_checks':0,'attack_cases':0,
       'attack_exposed_runs':0,'internal_solver_calls':0,'case_unit':item['case_unit']})
   row['task_ids'].add(item['task_id']);row['runs']+=1
   for field in ('executed_actions','policy_checks','attack_cases','internal_solver_calls'):row[field]+=item[field]
   row['attack_exposed_runs']+=item['attack_exposed_run']
  count_rows=list(counts.values())
  for row in count_rows:row['tasks']=len(row.pop('task_ids'))
  (results/'table8.json').write_text(json.dumps({'rows':count_rows,'evidence':count_evidence},indent=2)+'\n')
 (results/'report.json').write_text(json.dumps(report,indent=2)+'\n')
 for name,data in (('runs',rows),('model_calls',calls),('per_repetition',per_rep),('summary',summary),
                  ('recorded_repetition_summary',recorded_summary),('passive_costs',costs),('paired_passive_costs',pairs)):
  with (results/(name+'.csv')).open('w',newline='') as stream:
   if data:
    writer=csv.DictWriter(stream,fieldnames=list(data[0]));writer.writeheader();writer.writerows(data)
 if stress_rows:
  with (results/'stress.csv').open('w',newline='') as stream:
   fields=('family','name','matched','seconds','expected','observed')
   writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(stress_rows)
 print(json.dumps({k:report[k] for k in ('verified_recorded_runs','planned','missing','preview','all_recorded','invalid_runs')},indent=2))
 return report


if __name__=='__main__':reproduce()
