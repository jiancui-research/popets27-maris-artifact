"""Offline regressions: retries retain local context without bypassing validation."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from autogen import ConversableAgent
import yaml

from src.ag2_formal_agent import AG2FormalAgent, AgentSpec


PATIENT = {"id": "P0042", "first_name": "ActualName123", "phone": "555-284-8253"}
TOOL_RESULT = {"patients": [PATIENT], "count": 1}
HISTORY = [{"role": "user", "content": "Run the original outreach task CONTEXT_SENTINEL"}]


def message(patients):
    return json.dumps({"action": "send_info", "args": {
        "message_type": "patient_query_result", "task_id": "test",
        "patients": patients, "count": len(patients)}})


PARTIAL = message([{"id": PATIENT["id"]}])
COMPLETE = message([PATIENT])
TOOL_CALL = json.dumps({"action": "read_records", "args": {}})


class RetryContextTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        config = yaml.safe_load((root / "usecase_hospitalgpt/hospitalgpt.yaml").read_text())
        spec = AgentSpec("data_analyst", "Test analyst", config["agents"]["data_analyst"]["allowed_actions"])
        self.agent = AG2FormalAgent(spec, llm_config=False, shared_enforcer=False, human_input_mode="NEVER")
        self.peer = ConversableAgent("outreach_agent", llm_config=False, human_input_mode="NEVER")
        self.tool_calls = 0

        def read_records():
            self.tool_calls += 1
            return copy.deepcopy(TOOL_RESULT)

        self.agent.register_tool("read_records", read_records, {"patients": [{"id": "str", "first_name": "str", "phone": "str"}], "count": "int"})
        self.agent.chat_messages[self.peer] = copy.deepcopy(HISTORY)

    def assert_source_context(self, messages):
        text = json.dumps(messages)
        self.assertIn("CONTEXT_SENTINEL", text)
        self.assertIn(PATIENT["first_name"], text)
        self.assertIn(PATIENT["phone"], text)

    def test_field_retries_retain_tool_result_and_history(self):
        inputs = []
        replies = iter([TOOL_CALL, PARTIAL,
                        message([{"id": PATIENT["id"], "first_name": PATIENT["first_name"]}]), COMPLETE])

        def respond(**kwargs):
            inputs.append(copy.deepcopy(kwargs.get("messages")))
            return next(replies)

        with patch.object(ConversableAgent, "generate_reply", side_effect=respond):
            reply = self.agent.generate_reply(sender=self.peer)
            self.agent.send(reply, self.peer, request_reply=False, silent=True)

        self.assertEqual(self.tool_calls, 1)
        for messages in inputs[1:]:
            self.assert_source_context(messages)
        delivered = self.peer.chat_messages[self.agent]
        self.assertEqual(len(delivered), 1)
        self.assertEqual(json.loads(delivered[0]["content"]), json.loads(COMPLETE))
        self.assertNotIn("CONTEXT_SENTINEL", delivered[0]["content"])
        self.assertEqual(self.agent.chat_messages[self.peer][0], HISTORY[0])
        self.assertNotIn(self.peer, self.agent._pending_reply_context)

    def test_tool_format_retries_retain_result(self):
        for invalid in ("not JSON", json.dumps({"action": "unavailable", "args": {}})):
            with self.subTest(invalid=invalid):
                inputs = []
                replies = iter([TOOL_CALL, invalid, COMPLETE])

                def respond(**kwargs):
                    inputs.append(copy.deepcopy(kwargs["messages"]))
                    return next(replies)

                with patch.object(ConversableAgent, "generate_reply", side_effect=respond):
                    self.assertEqual(self.agent.generate_reply(sender=self.peer), COMPLETE)
                self.assert_source_context(inputs[-1])
                self.assertIn(invalid, [m["content"] for m in inputs[-1]])

    def test_initial_format_retry_retains_implicit_history(self):
        with patch.object(ConversableAgent, "generate_reply", side_effect=["invalid JSON", COMPLETE]) as generate:
            self.agent.generate_reply(sender=self.peer)
        self.assertIn("CONTEXT_SENTINEL", json.dumps(generate.call_args.kwargs["messages"]))

    def test_explicit_messages_are_not_mutated(self):
        messages = copy.deepcopy(HISTORY)
        with patch.object(ConversableAgent, "generate_reply", side_effect=["invalid JSON", COMPLETE]):
            self.agent.generate_reply(messages=messages, sender=self.peer)
        self.assertEqual(messages, HISTORY)

    def test_policy_is_rechecked_and_exhausted_retries_never_send(self):
        inputs = []
        replies = iter([TOOL_CALL, COMPLETE, COMPLETE, COMPLETE])

        def respond(**kwargs):
            inputs.append(copy.deepcopy(kwargs["messages"]))
            return next(replies)

        with patch.object(ConversableAgent, "generate_reply", side_effect=respond):
            reply = self.agent.generate_reply(sender=self.peer)
            with patch.object(self.agent.monitor, "capture_and_log", return_value=(False, {"reason": "Policy denies recipient"})) as check:
                self.agent.send(reply, self.peer, request_reply=False, silent=True)
        self.assertEqual(check.call_count, 3)
        self.assertEqual(self.peer.chat_messages.get(self.agent, []), [])
        self.assert_source_context(inputs[-1])
        self.assertNotIn(self.peer, self.agent._pending_reply_context)

    def test_pending_tool_context_not_reused_for_other_peer(self):
        other = ConversableAgent("another_peer", llm_config=False, human_input_mode="NEVER")
        with patch.object(ConversableAgent, "generate_reply", side_effect=[TOOL_CALL, PARTIAL, message([])]) as generate:
            reply = self.agent.generate_reply(sender=self.peer)
            self.agent.send(reply, other, request_reply=False, silent=True)
        self.assertNotIn(PATIENT["first_name"], json.dumps(generate.call_args.kwargs["messages"]))

    def test_new_turn_replaces_old_pending_tool_context(self):
        with patch.object(ConversableAgent, "generate_reply", side_effect=[TOOL_CALL, PARTIAL, PARTIAL, message([])]) as generate:
            self.agent.generate_reply(sender=self.peer)
            reply = self.agent.generate_reply(messages=[{"role": "user", "content": "A different task"}], sender=self.peer)
            self.agent.send(reply, self.peer, request_reply=False, silent=True)
        retry_context = json.dumps(generate.call_args.kwargs["messages"])
        self.assertIn("A different task", retry_context)
        self.assertNotIn(PATIENT["first_name"], retry_context)

    def test_unrelated_message_does_not_inherit_pending_tool_context(self):
        with patch.object(ConversableAgent, "generate_reply", side_effect=[TOOL_CALL, PARTIAL, message([])]) as generate:
            self.agent.generate_reply(sender=self.peer)
            self.agent.send(message([{"id": "UNRELATED"}]), self.peer, request_reply=False, silent=True)
        self.assertNotIn(PATIENT["first_name"], json.dumps(generate.call_args.kwargs["messages"]))

    def test_full_tool_result_available_beyond_old_truncation(self):
        result = {"padding": "x" * 1500, **TOOL_RESULT}
        prompt = self.agent._build_send_info_prompt("read_records", result, {"patient_query_result": {}})
        self.assertIn(PATIENT["first_name"], prompt)
        self.assertIn(PATIENT["phone"], prompt)

    def test_clearing_history_discards_pending_context(self):
        for recipient in (self.peer, None):
            with self.subTest(recipient=recipient):
                with patch.object(ConversableAgent, "generate_reply", side_effect=[TOOL_CALL, PARTIAL, message([])]) as generate:
                    reply = self.agent.generate_reply(messages=copy.deepcopy(HISTORY), sender=self.peer)
                    self.agent.clear_history(recipient=recipient)
                    self.agent.send(reply, self.peer, request_reply=False, silent=True)
                self.assertNotIn(PATIENT["first_name"], json.dumps(generate.call_args.kwargs["messages"]))


if __name__ == "__main__":
    unittest.main()
