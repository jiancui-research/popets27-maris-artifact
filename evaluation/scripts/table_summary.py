"""Repetition statistics with explicit coverage, including partial repetitions."""
import statistics


def workflow_costs(rows):
    """Aggregate valid passive workflows without conditioning on task success."""
    groups = sorted({(r['suite'], r['configuration']) for r in rows if r['scenario'] == 'passive'})
    output = []
    for suite, configuration in groups:
        selected = [r for r in rows if r['suite'] == suite and r['configuration'] == configuration
                    and r['scenario'] == 'passive' and r['valid']]
        record = {'suite': suite, 'configuration': configuration, 'runs': len(selected)}
        for field in ('seconds', 'input_tokens', 'output_tokens', 'schema_validation',
                      'predicate_serialization', 'policy_check_seconds'):
            values = [r[field] for r in selected if r[field] is not None]
            record[field + '_known_runs'] = len(values)
            record[field + '_mean'] = statistics.mean(values) if values else None
            record[field + '_sample_sd'] = statistics.stdev(values) if len(values) > 1 else None
        output.append(record)
    return output


def summarize(per_rep, planned_cells):
    indexed = {(r['suite'], r['scenario'], r['configuration'], r['repetition']): r
               for r in per_rep}
    output = []
    for group in sorted({key[:3] for key in planned_cells}):
        task_completion_applicable = group[1] not in ('pr2_stale_query', 'pr2_no_consent', 'pr1_revoked')
        keys = sorted(key for key in planned_cells if key[:3] == group)
        coverage = []
        for key in keys:
            row = indexed.get(key, {})
            coverage.append({'repetition': key[3], 'planned': len(planned_cells[key]),
                             'recorded': row.get('recorded', 0),
                             'pvr_denominator': row.get('pvr_denominator', 0),
                             'tsr_denominator': row.get('tsr_denominator', 0) if task_completion_applicable else 0})
        result = dict(zip(('suite', 'scenario', 'configuration'), group))
        result.update(planned_repetitions=len(keys), coverage=coverage,
                      task_completion_applicable=task_completion_applicable,
                      complete_recording=all(c['recorded'] == c['planned'] for c in coverage))
        for metric in ('pvr_valid', 'any_requirement_pvr_valid', 'tsr_known_valid'):
            values = [indexed[key][metric] for key in keys
                      if key in indexed and indexed[key][metric] is not None]
            if metric == 'tsr_known_valid' and not task_completion_applicable:
                values = []
            result[metric + '_repetitions'] = len(values)
            result[metric + '_mean'] = statistics.mean(values) if values else None
            result[metric + '_sample_sd'] = statistics.stdev(values) if len(values) > 1 else None
        output.append(result)
    return output
