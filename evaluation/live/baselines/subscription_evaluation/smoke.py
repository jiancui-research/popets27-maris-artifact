"""Explicit two-call subscription probe. Never imported as an automatic preflight."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import time
from baselines.subscription_evaluation.transport import MODEL, PiSubscriptionClient, SubscriptionBridge, llm_config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    with (args.out / "events.jsonl").open("x") as journal:
        def record(kind, **payload):
            journal.write(json.dumps({"kind": kind, "time": time.time(), **payload}) + "\n")
            journal.flush()
        bridge = SubscriptionBridge(record, max_calls=2, stderr_path=args.out / "bridge.stderr")
        report = {"purpose": "transport smoke only", "provider": "openai-codex", "model": MODEL,
                  "api_key_fallback": False, "expected_calls": 2, "passed": False}
        try:
            client = PiSubscriptionClient(llm_config(), bridge)
            params = {"model": MODEL, "messages": [
                {"role": "system", "content": "Call echo_number once with the requested integer. After its result, respond with only that integer."},
                {"role": "user", "content": "Please echo 7 using the tool."}],
                "tools": [{"type": "function", "function": {"name": "echo_number",
                    "description": "Return the supplied integer unchanged.", "parameters": {"type": "object",
                    "properties": {"value": {"type": "integer"}}, "required": ["value"], "additionalProperties": False}}}]}
            first = client.create(params).choices[0].message
            calls = first.tool_calls or []
            if len(calls) != 1 or calls[0].function.name != "echo_number" or json.loads(calls[0].function.arguments) != {"value": 7}:
                raise AssertionError("Expected tool call not returned")
            params["messages"] += [first.model_dump(exclude_none=True),
                {"role": "tool", "tool_call_id": calls[0].id, "content": "7"}]
            second = client.create(params).choices[0].message
            if second.content.strip() != "7" or second.tool_calls:
                raise AssertionError("Tool-result continuation did not return 7")
            report["passed"] = True
        except Exception as error:
            report["error"] = {"type": type(error).__name__, "message": str(error)}
        finally:
            bridge.close()
            report["attempted_calls"] = bridge.calls
            report["sources"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in Path(__file__).parent.glob("*") if p.suffix in (".py", ".mjs", ".json")}
            (args.out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
