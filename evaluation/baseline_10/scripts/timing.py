from __future__ import annotations


def timing(events: list[dict]) -> dict:
    waits = [event['seconds'] for event in events if event['kind'] == 'request_queue_wait']
    durations = [event['seconds'] for event in events if event['kind'] == 'llm_response' and 'seconds' in event]
    return {'paced': bool(waits), 'queue_seconds': sum(waits), 'recorded_model_seconds': sum(durations), 'model_responses_with_timing': len(durations), 'trace_epoch_seconds': events[-1]['time'] - events[0]['time']}
