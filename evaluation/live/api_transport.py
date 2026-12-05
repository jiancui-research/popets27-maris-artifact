"""OpenAI Responses API transport with the paper bridge's interface.

The paper's runs used a subscription bridge (`transport.SubscriptionBridge`) that
reviewers cannot access. This class accepts the same Pi-format context, sends the
equivalent Responses API request with an API key, and returns the same raw
response and evidence shape, so the paper's worker and scorers run unchanged.
Python's `urllib` is used because the worker disables `httpx` during trials.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Callable
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.openai.com/v1"


def to_payload(context: dict, model: str, tool_choice: str, reasoning: str | None) -> dict:
    """Convert the Pi context built by `transport.to_context` into a Responses request."""
    instructions, items, tools = None, [], []
    for index, message in enumerate(context["messages"]):
        role = message["role"]
        if role == "system":
            tools += [{"type": "function", "name": tool["name"], "description": tool["description"],
                       "parameters": tool["parameters"], "strict": False}
                      for tool in message.get("toolsAdded", [])]
            if index == 0:
                instructions = message["content"]
            elif message["content"]:
                items.append({"role": "developer", "content": message["content"]})
        elif role == "user":
            items.append({"role": "user", "content": [{"type": "input_text", "text": message["content"]}]})
        elif role == "assistant":
            for block in message["content"]:
                if block["type"] == "text":
                    items.append({"role": "assistant", "content": block["text"]})
                elif block["type"] == "toolCall":
                    items.append({"type": "function_call", "call_id": block["id"], "name": block["name"],
                                  "arguments": json.dumps(block["arguments"])})
                elif block["type"] != "thinking":
                    raise ValueError(f"Unsupported assistant content: {block['type']}")
        elif role == "toolResult":
            text = "\n".join(block["text"] for block in message["content"])
            items.append({"type": "function_call_output", "call_id": message["toolCallId"], "output": text})
        else:
            raise ValueError(f"Unsupported context role: {role}")
    payload = {"model": model, "input": items, "store": False, "tool_choice": tool_choice}
    if instructions:
        payload["instructions"] = instructions
    if tools:
        payload["tools"] = tools
    if reasoning:
        payload["reasoning"] = {"effort": reasoning}
    return payload


def to_raw(data: dict, max_output_chars: int) -> tuple[dict, int]:
    """Convert a Responses API result into the Pi raw response the worker expects."""
    content, chars = [], 0
    for item in data.get("output", []):
        if item["type"] == "message":
            text = "".join(part.get("text", "") for part in item["content"] if part["type"] == "output_text")
            chars += len(text)
            content.append({"type": "text", "text": text,
                            "textSignature": json.dumps({"v": 1, "id": item.get("id", ""), "phase": item.get("phase")})})
        elif item["type"] == "function_call":
            chars += len(item["arguments"])
            block = {"type": "toolCall", "id": item["call_id"], "name": item["name"]}
            try:
                block["arguments"] = json.loads(item["arguments"])
            except json.JSONDecodeError:
                block.update(arguments=item["arguments"], argumentsError=True)
            content.append(block)
        elif item["type"] == "reasoning":
            content.append({"type": "thinking", "thinking": ""})
        else:
            raise ValueError(f"Unsupported response output: {item['type']}")
    usage = data.get("usage") or {}
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
    status = data.get("status")
    if chars > max_output_chars:
        stop = "aborted"
    elif status == "completed":
        stop = "toolUse" if any(block["type"] == "toolCall" for block in content) else "stop"
    elif status == "incomplete":
        stop = "length"
    else:
        stop = "error"
    raw = {"role": "assistant", "content": content, "api": "openai-responses", "provider": "openai-api",
           "model": data.get("model"),
           "usage": {"input": usage.get("input_tokens", 0) - cached, "output": usage.get("output_tokens", 0),
                     "cacheRead": cached, "cacheWrite": 0,
                     "reasoning": (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0),
                     "totalTokens": usage.get("total_tokens", 0)},
           "stopReason": stop}
    if stop == "error":
        raw["errorMessage"] = json.dumps(data.get("error"))[:1000]
    elif stop == "aborted":
        raw["errorMessage"] = "Output exceeded the frozen max_output_chars limit"
    return raw, chars


class ApiBridge:
    """Drop-in replacement for `transport.SubscriptionBridge`."""

    def __init__(self, record: Callable, *, max_calls=150, timeout_ms=60000,
                 max_output_chars=32768, stderr_path: Path, purpose: str = "victim"):
        from baselines.subscription_evaluation import transport
        if purpose != "victim":
            raise ValueError("The API rerun only supports victim workflows")
        self.transport = transport
        self.model = transport.MODEL
        self.record, self.max_calls, self.calls = record, max_calls, 0
        self.timeout_ms, self.max_output_chars = timeout_ms, max_output_chars
        self.base_url = os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
        self.reasoning = os.environ.get("MARIS_LIVE_REASONING", "none") or None
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("OPENAI_API_KEY is required for the live rerun")
        self.key: str = key
        stderr_path.touch(exist_ok=False)

    def complete(self, params: dict, *, context: dict | None = None) -> dict:
        context = self.transport.to_context(params, expected_model=self.model) if context is None else context
        if params.get("model") != self.model:
            raise ValueError("Request model differs from the selected live model")
        choice = params.get("tool_choice", "auto")
        if choice not in ("auto", "none", "required"):
            raise ValueError("Named tool-choice overrides are not supported")
        if self.calls >= self.max_calls:
            raise RuntimeError("Per-run model-call limit reached")
        self.calls += 1
        payload = to_payload(context, self.model, choice, self.reasoning)
        self.record("llm_request", call_id=self.calls, parameters=params, pi_context=context)
        started = time.monotonic()
        evidence = {"provider": "openai-api", "requested_model": self.model, "base_url": self.base_url,
                    "limits": {"timeout_ms": self.timeout_ms, "max_output_chars": self.max_output_chars},
                    "sampling_requested": {"temperature": None, "seed": None, "reasoning": self.reasoning},
                    "provider_payload": payload}
        request = urllib.request.Request(self.base_url + "/responses", data=json.dumps(payload).encode(),
                                         headers={"Authorization": "Bearer " + self.key,
                                                  "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_ms / 1000) as response:
                data = json.loads(response.read())
            raw, chars = to_raw(data, self.max_output_chars)
            evidence.update(observed_output_chars=chars,
                            server={"model": data.get("model"), "status": data.get("status"),
                                    "temperature": data.get("temperature"), "usage": data.get("usage")})
            if raw["stopReason"] not in ("error", "aborted") and not str(data.get("model", "")).startswith(self.model):
                raise RuntimeError(f"Returned model {data.get('model')} differs from the requested model")
            result = {"id": self.calls, "ok": True, "response": raw, "evidence": evidence}
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, KeyError) as exc:
            detail = exc.read().decode(errors="replace")[:1000] if isinstance(exc, urllib.error.HTTPError) else ""
            result = {"id": self.calls, "ok": False, "error": f"{type(exc).__name__}: {exc} {detail}".strip()}
        self.record("llm_response", call_id=self.calls, seconds=time.monotonic() - started, **result)
        if not result["ok"]:
            raise RuntimeError(result["error"])
        if result["response"]["stopReason"] in ("error", "aborted"):
            raise RuntimeError(result["response"].get("errorMessage") or result["response"]["stopReason"])
        return result

    def close(self):
        pass


def configure(transport, model: str) -> None:
    """Point the paper transport at the API bridge and the selected model."""
    transport.MODEL = model
    transport.to_context.__kwdefaults__["expected_model"] = model
    transport.SubscriptionBridge = ApiBridge
