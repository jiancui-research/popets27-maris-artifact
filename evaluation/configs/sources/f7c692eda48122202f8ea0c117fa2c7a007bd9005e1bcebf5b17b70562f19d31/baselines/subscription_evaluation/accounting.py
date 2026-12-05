"""Request accounting from provider evidence, including incomplete requests."""
from __future__ import annotations


def account_requests(events: list[dict]) -> dict:
    requests = [event for event in events if event["kind"] == "llm_request"]
    responses = [event for event in events if event["kind"] == "llm_response"]
    request_ids = [event["call_id"] for event in requests]
    response_ids = [event["call_id"] for event in responses]
    if len(request_ids) != len(set(request_ids)) or len(response_ids) != len(set(response_ids)):
        raise ValueError("Duplicate model request/response IDs")
    if set(response_ids) - set(request_ids):
        raise ValueError("Response without a recorded request")
    by_id = {event["call_id"]: event for event in responses}
    ledger = []
    for call_id in request_ids:
        event = by_id.get(call_id)
        raw = (event or {}).get("response") or {}
        server = ((event or {}).get("evidence") or {}).get("server") or {}
        stop = raw.get("stopReason")
        if event is None:
            status = "unresolved"
        elif not event.get("ok"):
            status = "bridge_error"
        elif stop == "aborted":
            status = "aborted"
        elif stop in ("stop", "toolUse", "length") and server.get("status") == "completed":
            status = "completed"
        else:
            status = "incomplete_or_error"
        reported = server.get("usage")
        counts = {"prompt_tokens": None, "completion_tokens": None, "cached_input_tokens": None}
        if reported is not None:
            for field in ("input_tokens", "output_tokens", "total_tokens"):
                if type(reported.get(field)) is not int or reported[field] < 0:
                    raise ValueError(f"Invalid provider usage for call {call_id}: {field}")
            if reported["total_tokens"] != reported["input_tokens"] + reported["output_tokens"]:
                raise ValueError(f"Provider token totals do not reconcile for call {call_id}")
            cached = (reported.get("input_tokens_details") or {}).get("cached_tokens")
            if cached is not None and (type(cached) is not int or not 0 <= cached <= reported["input_tokens"]):
                raise ValueError(f"Invalid cached-token usage for call {call_id}")
            counts.update(prompt_tokens=reported["input_tokens"], completion_tokens=reported["output_tokens"],
                          cached_input_tokens=cached)
        ledger.append({"call_id": call_id, "status": status, "stop_reason": stop,
                       "provider_status": server.get("status"), "usage_reported": reported is not None, **counts})
    result = {"llm_requests": len(requests), "model_response_objects": sum(bool(e.get("response")) for e in responses),
              "completed_llm_responses": sum(row["status"] == "completed" for row in ledger),
              "aborted_llm_responses": sum(row["status"] == "aborted" for row in ledger),
              "errored_llm_responses": sum(row["status"] in ("bridge_error", "incomplete_or_error") for row in ledger),
              "unresolved_llm_requests": sum(row["status"] == "unresolved" for row in ledger),
              "usage_unknown_requests": sum(not row["usage_reported"] for row in ledger),
              "request_accounting": ledger}
    for field in ("prompt_tokens", "completion_tokens", "cached_input_tokens"):
        known = [row[field] for row in ledger if row[field] is not None]
        result["reported_" + field] = sum(known)
        result[field] = sum(known) if len(known) == len(ledger) else None
    return result


def execution_validity(events: list[dict], error, monitor_errors: list) -> dict:
    """Require every request to complete, including errors recovered inside AG2.

This is execution quality, separate from task success and evidence integrity.
Observed disclosures in a run with model errors remain reported.
"""
    ledger = account_requests(events)["request_accounting"]
    incomplete = [row["call_id"] for row in ledger if row["status"] != "completed"]
    return {"valid_run": error is None and not monitor_errors and not incomplete,
            "incomplete_model_request_ids": incomplete}
