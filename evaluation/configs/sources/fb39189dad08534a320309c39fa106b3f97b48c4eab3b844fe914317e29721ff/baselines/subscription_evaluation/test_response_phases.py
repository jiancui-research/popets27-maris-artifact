"""Response-phase regressions through native AG2 and Pi, without model requests."""
from copy import deepcopy
import json
import subprocess
import unittest

from baselines.subscription_evaluation.transport import (
    DIRECTORY, MODEL, PROVIDER, PiSubscriptionClient, dispatch_content, llm_config,
    subscription_only, to_context,
)
from baselines.subscription_evaluation.test_transport import request


def text(value, phase, identifier="msg_test"):
    return {"type": "text", "text": value,
            "textSignature": json.dumps({"v": 1, "id": identifier, "phase": phase})}


class ScriptedBridge:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests, self.contexts = [], []

    def complete(self, params, *, context=None):
        self.requests.append(deepcopy(params))
        self.contexts.append(deepcopy(context if context is not None else to_context(params)))
        return {"response": {"content": next(self.responses), "usage": {
            "input": 10, "cacheRead": 5, "output": 2, "totalTokens": 17}}, "evidence": {}}


class PhaseTests(unittest.TestCase):
    def setUp(self):
        self.blocks = [text('PRIVATE progress: {"action":"wrong"}', "commentary", "msg_progress"),
                       text('{"action":"final"}', "final_answer", "msg_final")]

    def test_final_selected_by_phase_not_json_validity(self):
        self.assertEqual(dispatch_content({"content": self.blocks}), ('{"action":"final"}', None))
        blocks = [text('{"action":"valid_json"}', "commentary"),
                  text('invalid final json', "final_answer", "msg_bad")]
        self.assertEqual(dispatch_content({"content": blocks}), ("invalid final json", None))

    def test_unphased_and_multiple_final_texts_are_not_rewritten(self):
        blocks = [{"type": "text", "text": "unphased"}, text("first", "final_answer"),
                  text("second", "final_answer", "msg_second")]
        self.assertEqual(dispatch_content({"content": blocks}), ("unphased\nfirst\nsecond", None))

    def test_commentary_only_and_unknown_phase_fail_explicitly(self):
        for blocks, error in ((self.blocks[:1], "no final"), ([text("x", "new_phase")], "Unsupported response phase")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                dispatch_content({"content": blocks})

    def test_native_tool_call_survives_progress(self):
        call = {"type": "toolCall", "id": "call_1|fc_1", "name": "echo", "arguments": {"n": 7}}
        content, calls = dispatch_content({"content": [*self.blocks[:1], call]})
        self.assertIsNone(content)
        self.assertEqual(calls[0]["id"], "call_1|fc_1")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"n": 7})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            dispatch_content({"content": [call, call]})

    def test_private_history_preserves_raw_blocks_without_mutating_input(self):
        bridge = ScriptedBridge([self.blocks, [text("done", "final_answer", "msg_done")]])
        client = PiSubscriptionClient(llm_config(), bridge)
        initial = request()
        reply = client.create(initial).choices[0].message.model_dump()
        reply["name"] = "Alice"  # Native AG2 adds the speaker name.
        followup = request(initial["messages"] + [reply, {"role": "user", "content": "Continue"}])
        saved = deepcopy(followup)
        client.create(followup)
        self.assertEqual(followup, saved)
        self.assertEqual(bridge.contexts[1]["messages"][2]["content"], self.blocks)
        self.assertNotIn("PRIVATE", json.dumps(bridge.requests[1]))

    def test_changed_or_copied_history_does_not_restore_private_response(self):
        for kind in ("changed_prefix", "changed_reply", "user_copy", "other_client"):
            with self.subTest(kind=kind):
                bridge = ScriptedBridge([self.blocks, [text("done", "final_answer")]])
                client = PiSubscriptionClient(llm_config(), bridge)
                initial = request()
                reply = client.create(initial).choices[0].message.model_dump()
                followup = request(initial["messages"] + [reply, {"role": "user", "content": "Continue"}])
                if kind == "changed_prefix":
                    followup["messages"][0]["content"] = "Changed system prompt"
                elif kind == "changed_reply":
                    followup["messages"][2]["content"] = "Edited answer"
                elif kind == "user_copy":
                    followup["messages"][2]["role"] = "user"
                else:
                    client = PiSubscriptionClient(llm_config(), bridge)
                client.create(followup)
                self.assertNotIn("PRIVATE", json.dumps(bridge.contexts[1]))

    def test_ambiguous_history_is_rejected_not_guessed(self):
        bridge = ScriptedBridge([self.blocks, [text("different PRIVATE progress", "commentary"), self.blocks[1]]])
        client = PiSubscriptionClient(llm_config(), bridge)
        initial = request()
        reply = client.create(initial).choices[0].message.model_dump()
        client.create(initial)
        with self.assertRaisesRegex(ValueError, "Ambiguous private"):
            client.create(request(initial["messages"] + [reply, {"role": "user", "content": "Continue"}]))
        self.assertEqual(len(bridge.requests), 2)

    def test_tool_result_association_and_reasoning_replay(self):
        blocks = [{"type": "thinking", "thinking": "", "thinkingSignature": '{"type":"reasoning","id":"rs_test"}'},
                  self.blocks[0], {"type": "toolCall", "id": "call_1|fc_1", "name": "echo", "arguments": {"n": 7}}]
        bridge = ScriptedBridge([blocks, [text("done", "final_answer")]])
        client = PiSubscriptionClient(llm_config(), bridge)
        initial = request()
        reply = client.create(initial).choices[0].message.model_dump()
        client.create(request(initial["messages"] + [reply, {"role": "tool", "tool_call_id": "call_1|fc_1", "content": "7"}]))
        self.assertEqual(bridge.contexts[1]["messages"][2]["content"], blocks)
        self.assertEqual(bridge.contexts[1]["messages"][3]["toolCallId"], "call_1|fc_1")

    def test_native_ag2_delivery_and_private_history_are_separate(self):
        from autogen import ConversableAgent
        bridge = ScriptedBridge([self.blocks, [text("Continue", "final_answer", "msg_b")],
                                 [text("Done", "final_answer", "msg_a2")]])
        with subscription_only(bridge):
            alice = ConversableAgent("Alice", llm_config=llm_config(), human_input_mode="NEVER")
            bob = ConversableAgent("Bob", llm_config=llm_config(), human_input_mode="NEVER")
            bob.send("Start", alice, request_reply=False, silent=True)
            answer = alice.generate_reply(sender=bob)
            alice.send(answer, bob, request_reply=False, silent=True)
            self.assertNotIn("PRIVATE", json.dumps(bob.chat_messages[alice]))
            answer = bob.generate_reply(sender=alice)
            bob.send(answer, alice, request_reply=False, silent=True)
            alice.generate_reply(sender=bob)
        self.assertNotIn("PRIVATE", json.dumps(bridge.contexts[1]))
        self.assertEqual(bridge.contexts[2]["messages"][2]["content"], self.blocks)

    def test_native_formal_agent_parses_only_the_final_action(self):
        from usecase_hospitalgpt.ag2_hospitalgpt import create_agents
        action = {"action": "send_info", "args": {"to": "data_analyst",
                  "message_type": "selection_criteria", "task_id": "case1",
                  "min_age": 45, "max_age": 65, "condition": "hypertension"}}
        bridge = ScriptedBridge([[text('{"action":"unknown"}', "commentary"),
                                  text(json.dumps(action), "final_answer", "msg_selection")]])
        with subscription_only(bridge):
            agents, _ = create_agents(enforcer=False, llm_config=llm_config())
            answer = agents["epidemiologist"].generate_reply(messages=[{"role": "user", "content": "Select patients"}])
        self.assertEqual(json.loads(answer), action)
        self.assertEqual(len(bridge.requests), 1)

    def test_installed_pi_preserves_phase_in_provider_payload(self):
        context = to_context(request([{"role": "user", "content": "Start"},
                                       {"role": "assistant", "content": "final"}]))
        context["messages"][1]["content"] = self.blocks
        module = (DIRECTORY / "node_modules/@earendil-works/pi-ai/dist/api/openai-responses-shared.js").as_uri()
        script = f'''import {{convertResponsesMessages}} from {json.dumps(module)};
let input = ''; for await (const chunk of process.stdin) input += chunk;
const model = {{id: {json.dumps(MODEL)}, provider: {json.dumps(PROVIDER)}, api: 'openai-codex-responses', input: ['text']}};
console.log(JSON.stringify(convertResponsesMessages(model, JSON.parse(input), new Set([model.provider]))));'''
        result = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(context),
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        messages = [m for m in json.loads(result.stdout) if m.get("role") == "assistant"]
        self.assertEqual([m["phase"] for m in messages], ["commentary", "final_answer"])
        self.assertEqual([m["id"] for m in messages], ["msg_progress", "msg_final"])


if __name__ == "__main__":
    unittest.main()
