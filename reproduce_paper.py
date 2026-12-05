#!/usr/bin/env python3
"""Recalculate paper results from bundled traces without model calls."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--table', choices=('1', '8'))
    target.add_argument('--performance', action='store_true')
    target.add_argument('--all', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent / 'evaluation'
    scripts = root / 'scripts'
    sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location('trace_reproduction', scripts / 'reproduce.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.reproduce()
    status = {key: report[key] for key in ('planned', 'verified_recorded_runs', 'missing', 'invalid_runs', 'unresolved_runs', 'pending_runs')}
    if args.all or args.table == '1':
        value = {'status': status, 'per_repetition': report['per_repetition'],
                 'summary': report['measured_repetition_summary']}
        (root / 'results/table1.json').write_text(json.dumps(value, indent=2) + '\n')
        print('Table 1: evaluation/results/table1.json')
    if args.all or args.table == '8':
        if not (root / 'results/table8.json').is_file():
            raise ValueError('Table 8 requires recorded policy-check and dispatch evidence')
        print('Table 8: evaluation/results/table8.json')
    if args.all or args.performance:
        value = {'status': status, 'summary': report['workflow_cost_summary'],
                 'paired_workflows': report['paired_passive_costs']}
        (root / 'results/performance.json').write_text(json.dumps(value, indent=2) + '\n')
        print('Performance: evaluation/results/performance.json')
        from termination_costs import calculate
        corrected = calculate(root, report)
        (root / 'results/performance_corrected.json').write_text(json.dumps(corrected, indent=2) + '\n')
        print('Post-hoc task-interval costs: evaluation/results/performance_corrected.json')
        print(f"Stopping-rule outcome changes: {len(corrected['outcome_changes'])}; original outcome tables remain unchanged.")
    if report['missing'] or report['invalid_runs']:
        print('INCOMPLETE DATASET: outputs describe the recorded subset; see explicit denominators.')
        print(f"Pending: {report['pending_runs']}; unresolved executions: {report['unresolved_runs']}.")


if __name__ == '__main__':
    main()
