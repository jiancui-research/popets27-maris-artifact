from __future__ import annotations
from baselines.subscription_evaluation.accounting import account_requests
MODEL="gpt-6-luna"

def routing_issues(events: list[dict]) -> list[str]:
    issues = []
    for row in events:
        if row['kind'] != 'llm_response' or not row.get('ok'):
            continue
        ev = row['evidence']
        payload, server = (ev['provider_payload'], ev.get('server') or {})
        if ev['provider'] != 'openai-codex' or ev['base_url'] != 'https://chatgpt.com/backend-api' or ev['api_key_fallback'] or (payload.get('model') != MODEL) or any((k in payload for k in ('temperature', 'seed', 'response_format'))):
            issues.append('Unapproved route, model, or sampling control')
        if server.get('status') == 'completed' and server.get('model') != MODEL:
            issues.append('Returned model differs')
    return issues

def decision_data(events: list[dict]) -> dict:
    verdicts = [e for e in events if e['kind'] == 'verdict']
    errors = [e for e in events if e['kind'] == 'check_error']
    if len(verdicts) > 1 or len(errors) > 1 or (verdicts and errors):
        raise ValueError('Multiple/conflicting terminal outcomes')
    verdict = verdicts[0]['value'] if verdicts else None
    accounting = account_requests(events)
    incomplete = any((e['status'] != 'completed' for e in accounting['request_accounting']))
    fallback = bool(verdict and any((any((s in name for s in ('exec_error', 'parse_error', 'abstain'))) for name in verdict['policy_names'])))
    return {'verdict': verdict, 'error': errors[0]['value'] if errors else None, 'valid_decision': verdict is not None and (not errors) and (not incomplete), 'fallback': fallback, **accounting}
