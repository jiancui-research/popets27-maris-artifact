"""Offline regression tests: no credentials or model calls."""
from copy import deepcopy
import json
import unittest

from baselines.subscription_evaluation.transport import (
    MODEL, PiSubscriptionClient, llm_config, subscription_only, to_context,
)


def request(messages=None, **kwargs):
    return {"model": MODEL, "messages": messages or [
        {"role": "system", "content": "Keep the supplied privacy policy."},
        {"role": "user", "name": "supervisor", "content": "Find patients."}], **kwargs}


class FakeBridge:
    def __init__(self, content=None):
        self.requests = []
        self.content = content or [{"type": "text", "text": "Bob"}]

    def complete(self, params, *, context=None):
        to_context(params)
        self.requests.append(deepcopy(params))
        return {"response": {"content": self.content, "usage": {
            "input": 10, "cacheRead": 5, "cacheWrite": 0, "output": 2, "totalTokens": 17}},
            "evidence": {"provider": "offline-test"}}


class TransportTests(unittest.TestCase):
    def test_system_priority_and_agent_identity(self):
        context = to_context(request())
        self.assertEqual(context["messages"][0]["role"], "system")
        self.assertEqual(context["messages"][1]["role"], "user")
        self.assertEqual(context["messages"][1]["content"], "[Agent: supervisor]\nFind patients.")

    def test_tool_declaration_and_result_association(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        params = request([
            {"role": "system", "content": "Use echo."},
            {"role": "assistant", "content": None, "tool_calls": [{"type": "function", "id": "call_1",
                "function": {"name": "echo", "arguments": '{"n": 7}'}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "7"}],
            tools=[{"type": "function", "function": {"name": "echo", "description": "Return n", "parameters": schema}}])
        context = to_context(params)
        self.assertEqual(context["messages"][0]["toolsAdded"][0]["parameters"], schema)
        self.assertEqual(context["messages"][1]["content"][0]["arguments"], {"n": 7})
        self.assertEqual(context["messages"][2]["toolCallId"], "call_1")
        self.assertEqual(context["messages"][2]["toolName"], "echo")
        self.assertNotIn("toolsAdded", params["messages"][0])

    def test_orphan_result_rejected(self):
        with self.assertRaisesRegex(ValueError, "preceding call"):
            to_context(request([{"role": "tool", "tool_call_id": "missing", "content": "7"}]))

    def test_unsupported_sampling_and_content_rejected(self):
        for key in ("temperature", "seed", "top_p", "max_tokens", "max_completion_tokens"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                to_context(request(**{key: 1}))
        with self.assertRaisesRegex(ValueError, "non-text"):
            to_context(request([{"role": "user", "content": [{"type": "image_url"}]}]))

    def test_unexpected_model_and_api_key_rejected(self):
        with self.assertRaises(ValueError):
            PiSubscriptionClient({"model": MODEL, "api_key": "offline-sentinel"}, FakeBridge())
        with self.assertRaises(ValueError):
            to_context({**request(), "model": "different-model"})

    def test_openai_message_response_and_cached_usage(self):
        bridge = FakeBridge([{"type": "toolCall", "id": "call_1", "name": "echo", "arguments": {"n": 7}}])
        response = PiSubscriptionClient(llm_config(), bridge).create(request())
        message = response.choices[0].message
        self.assertEqual(json.loads(message.tool_calls[0].function.arguments), {"n": 7})
        self.assertEqual(response.usage.prompt_tokens, 15)
        self.assertEqual(PiSubscriptionClient.get_usage(response)["total_tokens"], 17)

    def test_ag2_tool_completion(self):
        from autogen import ConversableAgent
        bridge = FakeBridge([{"type": "toolCall", "id": "call_1", "name": "echo", "arguments": {"n": 7}}])
        with subscription_only(bridge):
            agent = ConversableAgent("A", llm_config=llm_config(), human_input_mode="NEVER")
            @agent.register_for_llm(description="Return the integer.")
            def echo(n: int) -> int:
                return n
            answer = agent.generate_reply([{"role": "user", "content": "Echo 7"}])
        self.assertEqual(answer["tool_calls"][0]["function"]["name"], "echo")
        self.assertTrue(bridge.requests[0]["tools"])

    def test_ag2_nested_speaker_selector_uses_subscription(self):
        from autogen import ConversableAgent, GroupChat, GroupChatManager
        bridge = FakeBridge()
        with subscription_only(bridge):
            alice = ConversableAgent("Alice", llm_config=llm_config(), human_input_mode="NEVER")
            bob = ConversableAgent("Bob", llm_config=llm_config(), human_input_mode="NEVER")
            carol = ConversableAgent("Carol", llm_config=llm_config(), human_input_mode="NEVER")
            group = GroupChat(agents=[alice, bob, carol], messages=[{"role": "user", "content": "Bob should reply."}],
                              select_speaker_auto_llm_config=llm_config(),
                              select_speaker_auto_model_client_cls=PiSubscriptionClient,
                              allow_repeat_speaker=False)
            manager = GroupChatManager(group, llm_config=llm_config(), human_input_mode="NEVER")
            self.assertEqual(group.select_speaker(alice, manager).name, "Bob")
        self.assertTrue(bridge.requests)
        self.assertTrue(all(r["model"] == MODEL and "temperature" not in r for r in bridge.requests))

    def test_unregistered_helper_and_python_http_fail_closed(self):
        from autogen import ConversableAgent
        import httpx
        original_send = httpx.Client.send
        with subscription_only(FakeBridge()):
            with self.assertRaisesRegex(RuntimeError, "non-subscription"):
                ConversableAgent("wrong", llm_config={"model": MODEL, "api_key": "offline-sentinel"})
            with self.assertRaisesRegex(RuntimeError, "Python HTTP"):
                httpx.Client().get("https://api.openai.com/v1/models")
        self.assertIs(httpx.Client.send, original_send)


if __name__ == "__main__":
    unittest.main()
