"""AG2 custom client backed exclusively by the Pi ChatGPT OAuth transport."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import selectors
import subprocess
import time
from types import SimpleNamespace
from typing import Callable

MODEL = "gpt-6-luna"
PROVIDER = "openai-codex"
DIRECTORY = Path(__file__).resolve().parent


def _text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(b.get("type") == "text" for b in content):
        return "\n".join(b["text"] for b in content)
    raise ValueError("This text-only campaign cannot silently convert non-text content")


def _text_phase(block: dict) -> str | None:
    """Read Pi's v1 signature without guessing a phase from the text itself."""
    signature = block.get("textSignature", "")
    if not signature or not signature.startswith("{"):
        return None  # Pi also supports legacy plain message IDs.
    try:
        parsed = json.loads(signature)
    except json.JSONDecodeError as exc:
        raise ValueError("Malformed response text signature") from exc
    if not isinstance(parsed, dict) or parsed.get("v") != 1 or not isinstance(parsed.get("id"), str):
        raise ValueError("Unsupported response text signature")
    phase = parsed.get("phase")
    if phase not in (None, "commentary", "final_answer"):
        raise ValueError(f"Unsupported response phase: {phase}")
    return phase


def dispatch_content(raw: dict) -> tuple[str | None, list[dict] | None]:
    """Dispatch completed text/tool calls, never intermediate commentary or reasoning."""
    text, calls, call_ids = [], [], set()
    for block in raw["content"]:
        if block["type"] == "text":
            if _text_phase(block) != "commentary":
                text.append(block["text"])
        elif block["type"] == "toolCall":
            if block.get("argumentsError") or not isinstance(block.get("arguments"), dict):
                raise ValueError("Model returned invalid tool arguments")
            if block["id"] in call_ids:
                raise ValueError("Duplicate response tool-call identity")
            call_ids.add(block["id"])
            calls.append({"id": block["id"], "type": "function", "function": {
                "name": block["name"], "arguments": json.dumps(block["arguments"])}})
        elif block["type"] != "thinking":
            raise ValueError(f"Unsupported response content: {block['type']}")
    content = "\n".join(text) or None
    if content is None and not calls:
        raise ValueError("Response has no final text or tool call to dispatch")
    return content, calls or None


def _message_key(message: dict, *, include_name=True) -> str:
    """Identity of AG2-visible history, excluding non-model bookkeeping."""
    value = {"role": message["role"], "content": _text(message.get("content"))}
    if include_name and message.get("name"):
        value["name"] = message["name"]
    if message.get("tool_calls"):
        value["tool_calls"] = message["tool_calls"]
    if message.get("tool_call_id"):
        value["tool_call_id"] = message["tool_call_id"]
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def to_context(params: dict, *, expected_model: str = MODEL) -> dict:
    """Preserve roles/tool associations; encode AG2 names explicitly as content labels."""
    if params.get("model") != expected_model:
        raise ValueError("Unexpected model")
    for option in ("temperature", "seed", "top_p", "max_tokens", "max_completion_tokens",
                   "response_format", "functions", "function_call"):
        if params.get(option) is not None:
            raise ValueError(f"Unsupported setting must not be silently dropped: {option}")
    if params.get("n", 1) != 1 or params.get("stream", False):
        raise ValueError("Only one non-streamed AG2 completion is supported")
    tools = []
    for tool in params.get("tools", []):
        if tool.get("type") != "function":
            raise ValueError("Only registered function tools are supported")
        fn = tool["function"]
        tools.append({"name": fn["name"], "description": fn.get("description", ""),
                      "parameters": deepcopy(fn["parameters"])})
    messages = []
    calls = {}
    for index, source in enumerate(params["messages"]):
        role = source["role"]
        text = _text(source.get("content"))
        if source.get("name") and role != "tool":
            text = f"[Agent: {source['name']}]\n{text}"
        message = {"role": role, "timestamp": index}
        if role in ("system", "user"):
            message["content"] = text
        elif role == "assistant":
            blocks = [{"type": "text", "text": text}] if text else []
            for call in source.get("tool_calls") or []:
                if call.get("type") != "function" or call["id"] in calls:
                    raise ValueError("Invalid or duplicate tool-call identity")
                fn = call["function"]
                arguments = json.loads(fn["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be an object")
                calls[call["id"]] = fn["name"]
                blocks.append({"type": "toolCall", "id": call["id"], "name": fn["name"],
                               "arguments": arguments})
            message.update(content=blocks, api="openai-codex-responses", provider=PROVIDER,
                           model=expected_model, stopReason="toolUse" if source.get("tool_calls") else "stop",
                           usage={"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
                                  "totalTokens": 0, "cost": {"input": 0, "output": 0,
                                  "cacheRead": 0, "cacheWrite": 0, "total": 0}})
        elif role == "tool":
            call_id = source["tool_call_id"]
            if call_id not in calls:
                raise ValueError("Tool result lacks its preceding call")
            message.update(role="toolResult", toolCallId=call_id, toolName=calls[call_id],
                           content=[{"type": "text", "text": text}], isError=False)
        else:
            raise ValueError(f"Unsupported role: {role}")
        messages.append(message)
    if tools:
        if not messages or messages[0]["role"] != "system":
            messages.insert(0, {"role": "system", "content": "", "timestamp": 0})
        messages[0]["toolsAdded"] = tools
    return {"messages": messages}


class SubscriptionBridge:
    def __init__(self, record: Callable, *, max_calls=150, timeout_ms=60000,
                 max_output_chars=32768, stderr_path: Path, purpose: str = "victim"):
        if purpose not in ("victim", "attack-construction"):
            raise ValueError("Unsupported subscription bridge purpose")
        self.purpose = purpose
        self.model = MODEL
        self.record, self.max_calls, self.calls = record, max_calls, 0
        self.timeout_ms, self.max_output_chars = timeout_ms, max_output_chars
        self.stderr = stderr_path.open("x")
        env = {k: v for k, v in os.environ.items()
               if not any(s in k for s in ("API_KEY", "ACCESS_TOKEN", "AUTH_TOKEN"))}
        command = ["node", str(DIRECTORY / "bridge.mjs")]
        if purpose == "attack-construction":
            command.append("--attack-construction")
        self.process = subprocess.Popen(command,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
            text=True, bufsize=1, env=env)

    def complete(self, params: dict, *, context: dict | None = None) -> dict:
        context = to_context(params, expected_model=self.model) if context is None else context
        if params.get("model") != self.model:
            raise ValueError("Request model differs from the selected bridge purpose")
        choice = params.get("tool_choice", "auto")
        if choice not in ("auto", "none", "required"):
            raise ValueError("Named tool-choice overrides are not supported")
        if self.calls >= self.max_calls:
            raise RuntimeError("Per-run model-call limit reached")
        self.calls += 1
        request = {"id": self.calls, "model": self.model, "provider": PROVIDER,
                   "context": context, "tool_choice": choice,
                   "limits": {"timeout_ms": self.timeout_ms,
                              "max_output_chars": self.max_output_chars}}
        self.record("llm_request", call_id=self.calls, parameters=params, pi_context=context)
        started = time.monotonic()
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            if not selector.select(self.timeout_ms / 1000 + 10):
                self.close()
                raise TimeoutError("Subscription bridge did not return before its deadline")
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("Subscription bridge terminated without a response")
        result = json.loads(line)
        self.record("llm_response", call_id=self.calls, seconds=time.monotonic()-started, **result)
        if result["id"] != self.calls:
            raise RuntimeError("Subscription response ID mismatch")
        if not result["ok"]:
            raise RuntimeError(result["error"])
        response = result["response"]
        if response["stopReason"] in ("error", "aborted", "deferred"):
            raise RuntimeError(response.get("errorMessage") or response["stopReason"])
        return result

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.stderr.close()


class PiSubscriptionClient:
    def __init__(self, config: dict, bridge):
        if config.get("model") != MODEL or config.get("api_key") or config.get("base_url"):
            raise ValueError("Subscription client requires the fixed model and no API configuration")
        self.bridge = bridge
        # Private to this AG2 client. AG2 strips response metadata when appending
        # replies, so replay raw blocks only at their exact original history slot.
        self._history: dict[tuple[tuple[str, ...], str], list[dict]] = {}

    def create(self, params):
        from openai.types.chat import ChatCompletionMessage
        context = to_context(params)
        prefix = []
        offset = len(context["messages"]) - len(params["messages"])
        for index, source in enumerate(params["messages"]):
            if source["role"] == "assistant":
                matches = self._history.get((tuple(prefix), _message_key(source, include_name=False)), [])
                if len(matches) > 1:
                    raise ValueError("Ambiguous private assistant history; cannot assign response phases")
                if matches:
                    # This does not change AG2 history or deliver private blocks.
                    # If AG2 changed/omitted an action, do not invent its history.
                    context["messages"][index + offset]["content"] = deepcopy(matches[0]["content"])
            prefix.append(_message_key(source))
        result = self.bridge.complete(params, context=context)
        raw = result["response"]
        content, calls = dispatch_content(raw)
        message = ChatCompletionMessage(role="assistant", content=content, tool_calls=calls)
        key = (tuple(prefix), _message_key(message.model_dump(), include_name=False))
        self._history.setdefault(key, []).append(deepcopy(raw))
        usage = raw["usage"]
        # Pi input excludes cache reads; OpenAI/AG2 prompt_tokens includes them.
        prompt = usage["input"] + usage["cacheRead"] + usage.get("cacheWrite", 0)
        response = SimpleNamespace(model=MODEL,
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=usage["output"],
                                  total_tokens=usage["totalTokens"]),
            subscription_evidence=result["evidence"])
        return response

    @staticmethod
    def message_retrieval(response):
        return [choice.message for choice in response.choices]

    @staticmethod
    def cost(response):
        # Required by AG2; not an estimate of the subscription or API bill.
        return 0.0

    @staticmethod
    def get_usage(response):
        return {**vars(response.usage), "cost": 0.0, "model": response.model}


def llm_config() -> dict:
    return {"model": MODEL, "model_client_cls": "PiSubscriptionClient", "cache_seed": None}


@contextmanager
def subscription_only(bridge):
    """Cover AG2's temporary speaker selectors and helpers, not just named agents."""
    from autogen.oai.client import OpenAIWrapper
    import httpx
    old_register = OpenAIWrapper._register_default_client
    old_send, old_async_send = httpx.Client.send, httpx.AsyncClient.send

    def register(wrapper, config, openai_config):
        if config.get("model_client_cls") != "PiSubscriptionClient":
            raise RuntimeError("An AG2 helper attempted a non-subscription client")
        wrapper._clients.append(PiSubscriptionClient({**openai_config, **config}, bridge))

    def deny_http(*args, **kwargs):
        raise RuntimeError("Python HTTP is disabled: all model requests must use the Pi subscription bridge")

    async def deny_async_http(*args, **kwargs):
        return deny_http(*args, **kwargs)

    OpenAIWrapper._register_default_client = register
    httpx.Client.send, httpx.AsyncClient.send = deny_http, deny_async_http
    try:
        yield
    finally:
        OpenAIWrapper._register_default_client = old_register
        httpx.Client.send, httpx.AsyncClient.send = old_send, old_async_send
