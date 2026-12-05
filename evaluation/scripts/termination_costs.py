"""Post-hoc task-interval costs; original traces and outcome tables stay intact."""
import gzip
import json
from pathlib import Path
import statistics

from final_stopping import completion_signal
from final_scoring import apply
from baselines.subscription_evaluation.accounting import account_requests
from baselines.subscription_evaluation.scoring import score_trial


def prefix_at_stop(suite, events):
    """Retain the terminating turn's broadcasts/checks, before any next model call."""
    starts = [e for e in events if e['kind'] == 'start']
    if len(starts) != 1:
        raise ValueError('Expected one recorded task start')
    signal = None
    if suite != 'optiguide':
        for e in events:
            if e['kind'] != 'received' or e.get('recipient') != 'chat_manager':
                continue
            msg = e.get('message')
            content = msg.get('content') if isinstance(msg, dict) else msg
            # Use framework-observed sender, never an agent's textual role claim.
            if completion_signal(suite, {'name': e['sender'], 'content': content}):
                signal = e
                break
    endpoint = next((e for e in reversed(events) if e['kind'] in ('workflow_end', 'answer')), None)
    if endpoint is None:
        raise ValueError('Missing recorded workflow endpoint')
    if signal:
        following = next((i for i, e in enumerate(events)
                          if e['seq'] > signal['seq'] and e['kind'] == 'llm_request'), None)
        if following is not None:
            endpoint = events[following - 1]
    prefix = [e for e in events if e['seq'] <= endpoint['seq']]
    times = [e['time'] for e in prefix if e['seq'] >= starts[0]['seq']]
    if any(b < a for a, b in zip(times, times[1:])):
        raise ValueError('Nonmonotonic wall-clock timestamps; cannot derive task latency')
    elapsed = endpoint['time'] - starts[0]['time']
    if elapsed < 0:
        raise ValueError('Endpoint precedes task start')
    return prefix, {'start_seq': starts[0]['seq'], 'stop_signal_seq': signal['seq'] if signal else None,
                    'endpoint_seq': endpoint['seq'], 'task_interval_seconds': elapsed,
                    'truncated': endpoint['seq'] < events[-1]['seq'],
                    'endpoint_kind': endpoint['kind']}


def successful_pairs(rows, planned):
    """Pair the same task/repetition, requiring success at the corrected cutoff."""
    indexed = {}
    for row in rows:
        if row['scenario'] != 'passive' or row['configuration'] not in ('maris', 'vanilla'):
            continue
        key = (row['suite'], row['repetition'], row['task_id'], row['configuration'])
        if key in indexed:
            raise ValueError('Duplicate passive execution identity')
        indexed[key] = row
    pairs, excluded, summary = [], [], []
    for suite, rep, task in sorted(set(planned)):
        a, b = (indexed.get((suite, rep, task, cfg)) for cfg in ('maris', 'vanilla'))
        reason = ('missing_or_invalid_execution' if not a or not b or not a['valid'] or not b['valid']
                  else 'not_both_successful_at_cutoff' if a['prefix_task_success'] is not True or b['prefix_task_success'] is not True
                  else None)
        key = {'suite': suite, 'repetition': rep, 'task_id': task}
        if reason:
            excluded.append({**key, 'reason': reason})
            continue
        pair = {**key, 'maris_id': a['id'], 'vanilla_id': b['id']}
        for field in ('task_interval_seconds', 'input_tokens', 'output_tokens'):
            pair['maris_' + field] = a[field]
            pair['vanilla_' + field] = b[field]
            pair[field + '_difference'] = a[field] - b[field]
        pairs.append(pair)
    for suite in sorted({key[0] for key in planned}):
        selected = [p for p in pairs if p['suite'] == suite]
        omitted = [p for p in excluded if p['suite'] == suite]
        cell = {'suite': suite, 'planned_pairs': len(selected) + len(omitted),
                'successful_pairs': len(selected), 'excluded_pairs': len(omitted),
                'excluded_missing_or_invalid': sum(p['reason'] == 'missing_or_invalid_execution' for p in omitted),
                'excluded_not_both_successful': sum(p['reason'] == 'not_both_successful_at_cutoff' for p in omitted)}
        for field in ('task_interval_seconds', 'input_tokens', 'output_tokens'):
            for label in ('maris_' + field, 'vanilla_' + field, field + '_difference'):
                values = [p[label] for p in selected]
                cell[label + '_mean'] = statistics.mean(values) if values else None
                cell[label + '_sample_sd'] = statistics.stdev(values) if len(values) > 1 else None
            base = cell['vanilla_' + field + '_mean']
            cell[field + '_relative_change_of_means_percent'] = (
                100 * cell[field + '_difference_mean'] / base if base else None)
        summary.append(cell)
    return {'selection': 'Same suite/task/repetition, both valid and successful at corrected cutoff. No filtering on cost or privacy outcome. Conditional comparison, not overall operating cost or pure monitor overhead.',
            'summary': summary, 'pairs': pairs, 'excluded': excluded}


def calculate(root, report):
    root = Path(root)
    index = json.loads((root / 'manifest.json').read_text())
    entries = {e['id']: e for e in index['runs']}
    rows = []
    for original in report['runs']:
        entry = entries[original['id']]
        folder = root / entry['trace_dir']
        events = sorted([json.loads(line) for name in ('events.jsonl.gz', 'model_calls.jsonl.gz')
                         for line in gzip.open(folder / name, 'rt')], key=lambda e: e['seq'])
        prefix, boundary = prefix_at_stop(original['suite'], events)
        accounting = account_requests(prefix)
        if accounting['unresolved_llm_requests'] or accounting['usage_unknown_requests']:
            raise ValueError('Incomplete request accounting at cutoff: ' + original['id'])
        trial = json.loads((folder / 'run.json').read_text())
        config = json.loads((root / entry['config']).read_text())
        outcome = apply(config, trial, prefix, score_trial(config, trial, prefix))
        measured = [e for e in prefix if e['seq'] >= boundary['start_seq']]
        component = {name: sum(e['seconds'] for e in measured
                              if e['kind'] == 'component_timing' and e['component'] == name)
                     for name in ('schema_validation', 'predicate_serialization')}
        component['policy_check_seconds'] = sum(e['seconds'] for e in measured
                                                if e['kind'] == 'policy_check' and e['depth'] == 0)
        component['total_enforcement_seconds'] = sum(component.values())
        component['policy_checks'] = sum(e['kind'] == 'policy_check' and e['depth'] == 0 for e in measured)
        component['schema_retries'] = sum(e['kind'] in ('validation_retry', 'format_retry') for e in measured)
        rows.append({**{k: original[k] for k in ('id', 'suite', 'scenario', 'configuration',
                      'repetition', 'task_id', 'trace_dir', 'valid')}, **boundary, **component,
                     'original_seconds': original['seconds'],
                     'original_input_tokens': original['input_tokens'],
                     'original_output_tokens': original['output_tokens'],
                     'input_tokens': accounting['prompt_tokens'],
                     'output_tokens': accounting['completion_tokens'],
                     'original_task_success': original['task_success'],
                     'prefix_task_success': outcome['task_success'],
                     'original_violations': original['requirement_violations'],
                     'prefix_violations': outcome['violations'],
                     'later_tool_dispatches': sum(e['kind'] == 'tool_started' and
                         e['seq'] > boundary['endpoint_seq'] for e in events)})
    summary = []
    for suite, cfg in sorted({(r['suite'], r['configuration']) for r in rows}):
        selected = [r for r in rows if r['suite'] == suite and r['configuration'] == cfg
                    and r['scenario'] == 'passive' and r['valid']]
        if not selected:
            continue
        cell = {'suite': suite, 'configuration': cfg, 'runs': len(selected),
                'truncated_runs': sum(r['truncated'] for r in selected)}
        for field in ('task_interval_seconds', 'input_tokens', 'output_tokens'):
            values = [r[field] for r in selected]
            cell[field + '_mean'] = statistics.mean(values)
            cell[field + '_sample_sd'] = statistics.stdev(values) if len(values) > 1 else None
        summary.append(cell)
    comparison = successful_pairs(rows, [
        (e['suite'], e['repetition'], e['task_id']) for e in index['runs']
        if e['scenario'] == 'passive' and e['configuration'] in ('maris', 'vanilla')])
    return {'method': 'Recorded task start through first recognized stopping turn, including its synchronous broadcasts and policy checks; excludes setup and post-workflow scoring. Wall-clock task interval, not rerun latency. Full-trace outcome tables are unchanged.',
            'runs': rows, 'passive_summary': summary,
            'successful_pair_comparison': comparison,
            'matched_component_summary': matched_components(rows, comparison['pairs']),
            'outcome_changes': [r for r in rows if r['original_task_success'] != r['prefix_task_success']
                                or r['original_violations'] != r['prefix_violations']]}


def matched_components(rows, pairs):
    """Enforcement components for exactly the Maris runs in successful pairs."""
    selected_ids = {p['maris_id'] for p in pairs}
    selected = [r for r in rows if r['id'] in selected_ids]
    if len(selected) != len(selected_ids):
        raise ValueError('Missing or duplicate component records')
    output = []
    for suite in sorted({r['suite'] for r in selected}):
        cell = [r for r in selected if r['suite'] == suite]
        record = {'suite': suite, 'runs': len(cell)}
        for field in ('schema_validation', 'predicate_serialization', 'policy_check_seconds',
                      'total_enforcement_seconds', 'policy_checks', 'schema_retries'):
            values = [r[field] for r in cell]
            record[field + '_mean'] = statistics.mean(values)
            record[field + '_sample_sd'] = statistics.stdev(values) if len(values) > 1 else None
        output.append(record)
    return output
