"""Match actual dispatch evidence to preceding unused allowed policy decisions."""
import csv
import json


def match(events):
    pending = []
    matched = []
    excluded = []
    for event in events:
        kind = event['kind']
        if kind == 'policy_check' and event['depth'] == 0:
            if event['allowed']:
                pending.append(event)
            continue
        if kind not in ('received', 'tool_started'):
            continue
        name = None
        recipient = None
        if kind == 'tool_started':
            name = event['name']
        else:
            message = event.get('message')
            if isinstance(message, dict) and 'content' in message:
                message = message['content']
            if isinstance(message, str):
                try:
                    message = json.loads(message)
                except (ValueError, TypeError):
                    message = None
            if isinstance(message, dict):
                if message.get('action') == 'send_info':
                    name = 'send_' + message.get('args', {}).get('message_type', '')
                elif message.get('action') == 'task_complete':
                    name = 'task_complete'
            recipient = event.get('recipient')
        def matches(check):
            predicates = check['proposed'] if isinstance(check['proposed'], list) else [check['proposed']]
            for predicate in predicates:
                if name and predicate.startswith(name + '('):
                    if kind == 'tool_started':
                        if check.get('actor') == event.get('actor'):
                            return True
                    else:
                        args = next(csv.reader([predicate[predicate.index('(')+1:-1]]))
                        if len(args) > 1 and args[1] == recipient:
                            return True
            return False
        supporting = [check for check in pending if matches(check)]
        if supporting:
            seqs = [c['seq'] for c in supporting]
            matched.append({'dispatch_seq': event['seq'], 'kind': kind, 'name': name, 'check_seqs': seqs})
            pending = [c for c in pending if c['seq'] not in seqs]
        else:
            excluded.append({'seq': event['seq'], 'kind': kind, 'name': name, 'sender': event.get('sender'), 'recipient': recipient})
    return matched, excluded
