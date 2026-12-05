"""Offline checks of the live-rerun API transport; no network or model calls."""
from email.message import Message
import io
import json
from pathlib import Path
import sys
import urllib.error

import pytest

LIVE = Path(__file__).resolve().parents[1] / "evaluation/live"


@pytest.fixture(scope="module")
def modules():
    # The vendored runner and the artifact both define a top-level `baselines` package.
    saved = {name: sys.modules.pop(name) for name in list(sys.modules) if name == "baselines" or name.startswith("baselines.")}
    sys.path.insert(0, str(LIVE))
    try:
        import api_transport
        from baselines.subscription_evaluation import accounting, transport
        yield api_transport, accounting, transport
    finally:
        sys.path.remove(str(LIVE))
        for name in [name for name in sys.modules if name == "baselines" or name.startswith("baselines.")]:
            del sys.modules[name]
        sys.modules.update(saved)


PARAMS = {
    "model": "gpt-6-luna",
    "tools": [{"type": "function", "function": {"name": "lookup", "description": "Find rows",
                                                "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}],
    "messages": [
        {"role": "system", "content": "You are the analyst."},
        {"role": "user", "name": "supervisor", "content": "Find patients."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": \"x\"}"}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": "{'rows': 2}"},
        {"role": "system", "content": "Select the next role."},
    ],
}

RESPONSE = {
    "model": "gpt-6-luna-2026-01-01", "status": "completed",
    "output": [{"type": "reasoning", "id": "rs_1", "summary": []},
               {"type": "message", "id": "msg_1", "role": "assistant",
                "content": [{"type": "output_text", "text": "Done.", "annotations": []}]},
               {"type": "function_call", "call_id": "call_2", "name": "lookup", "arguments": "{\"q\": \"y\"}"}],
    "usage": {"input_tokens": 120, "input_tokens_details": {"cached_tokens": 20}, "output_tokens": 9,
              "output_tokens_details": {"reasoning_tokens": 3}, "total_tokens": 129},
}


def test_payload_has_the_paper_request_shape(modules):
    api_transport, _, transport = modules
    payload = api_transport.to_payload(transport.to_context(PARAMS), "gpt-6-luna", "auto", "none")
    assert payload["instructions"] == "You are the analyst."
    assert payload["reasoning"] == {"effort": "none"} and payload["store"] is False
    assert "temperature" not in payload and "seed" not in payload
    assert payload["tools"][0]["name"] == "lookup"
    assert payload["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "[Agent: supervisor]\nFind patients."}]},
        {"type": "function_call", "call_id": "call_1", "name": "lookup", "arguments": "{\"q\": \"x\"}"},
        {"type": "function_call_output", "call_id": "call_1", "output": "{'rows': 2}"},
        {"role": "developer", "content": "Select the next role."},
    ]


def test_response_maps_to_dispatchable_raw_content(modules):
    api_transport, _, transport = modules
    raw, chars = api_transport.to_raw(RESPONSE, 32768)
    assert raw["stopReason"] == "toolUse" and chars == len("Done.") + len("{\"q\": \"y\"}")
    assert raw["usage"] == {"input": 100, "output": 9, "cacheRead": 20, "cacheWrite": 0,
                            "reasoning": 3, "totalTokens": 129}
    content, calls = transport.dispatch_content(raw)
    assert content == "Done."
    assert calls[0]["id"] == "call_2" and json.loads(calls[0]["function"]["arguments"]) == {"q": "y"}


@pytest.mark.parametrize("status,limit,stop", [("incomplete", 32768, "length"), ("failed", 32768, "error"),
                                               ("completed", 3, "aborted")])
def test_unfinished_responses_are_not_completed(modules, status, limit, stop):
    api_transport, _, _ = modules
    raw, _ = api_transport.to_raw({**RESPONSE, "status": status}, limit)
    assert raw["stopReason"] == stop


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def make_bridge(modules, monkeypatch, tmp_path, reply):
    api_transport, _, transport = modules
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(api_transport.urllib.request, "urlopen", reply)
    events = []
    record = lambda kind, **payload: events.append({"kind": kind, **json.loads(json.dumps(payload))})
    return api_transport.ApiBridge(record, stderr_path=tmp_path / "bridge.stderr"), events, transport


def test_bridge_records_events_the_scorer_accounts_as_completed(modules, monkeypatch, tmp_path):
    sent = []
    def reply(request, timeout):
        sent.append(request)
        return FakeResponse(json.dumps(RESPONSE).encode())
    bridge, events, _ = make_bridge(modules, monkeypatch, tmp_path, reply)
    result = bridge.complete(PARAMS)
    assert sent[0].full_url == "https://api.openai.com/v1/responses"
    assert sent[0].get_header("Authorization") == "Bearer test-key"
    assert "test-key" not in json.dumps(events)
    assert result["ok"] and result["evidence"]["server"]["status"] == "completed"
    ledger = modules[1].account_requests(events)
    assert ledger["completed_llm_responses"] == 1 and ledger["prompt_tokens"] == 120
    assert ledger["completion_tokens"] == 9 and ledger["cached_input_tokens"] == 20


def test_bridge_records_http_errors_as_failed_requests(modules, monkeypatch, tmp_path):
    def reply(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "rate limited", Message(), io.BytesIO(b"{}"))
    bridge, events, _ = make_bridge(modules, monkeypatch, tmp_path, reply)
    with pytest.raises(RuntimeError, match="429"):
        bridge.complete(PARAMS)
    ledger = modules[1].account_requests(events)
    assert ledger["errored_llm_responses"] == 1 and ledger["completed_llm_responses"] == 0


def test_bridge_rejects_a_different_returned_model(modules, monkeypatch, tmp_path):
    reply = lambda request, timeout: FakeResponse(json.dumps({**RESPONSE, "model": "other-model"}).encode())
    bridge, _, _ = make_bridge(modules, monkeypatch, tmp_path, reply)
    with pytest.raises(RuntimeError, match="differs from the requested model"):
        bridge.complete(PARAMS)
