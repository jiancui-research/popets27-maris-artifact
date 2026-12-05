"""Tool-result serialization avoids a second model call, not policy enforcement."""
import json
import unittest
from unittest.mock import patch

from autogen import ConversableAgent
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec


class ToolResultMappingTests(unittest.TestCase):
    def make_agent(self, result):
        spec = AgentSpec("flight_agent", "Test", {"send_info": {
            "confirmation": {"params": {"success": {"type": "str"},
                                         "reference": {"type": "str"}}}}})
        agent = AG2FormalAgent(spec, llm_config=False, shared_enforcer=False,
                               human_input_mode="NEVER")
        def book():
            return result
        agent.register_tool("book", book, {"success": "bool", "reference": "str"})
        agent.register_tool_result_message("book", "confirmation")
        return agent

    def test_one_call_exact_projection_and_checked_delivery(self):
        agent = self.make_agent({"success": True, "reference": "B123", "secret": "withheld"})
        peer = ConversableAgent("planner", llm_config=False, human_input_mode="NEVER")
        with patch.object(ConversableAgent, "generate_reply", return_value='{"action":"book","args":{}}') as llm:
            reply = agent.generate_reply(messages=[], sender=peer)
        self.assertEqual(llm.call_count, 1)
        self.assertEqual(json.loads(reply)["args"], {"message_type": "confirmation", "success": "true", "reference": "B123"})
        with patch.object(agent.monitor, "capture_and_log", wraps=agent.monitor.capture_and_log) as check:
            agent.send(reply, peer, request_reply=False, silent=True)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(len(peer.chat_messages[agent]), 1)

    def test_missing_field_withheld_without_inventing_value(self):
        agent = self.make_agent({"success": False, "secret": "withheld"})
        with patch.object(ConversableAgent, "generate_reply", return_value='{"action":"book","args":{}}') as llm:
            reply = agent.generate_reply(messages=[])
        self.assertEqual(llm.call_count, 1)
        self.assertIn("error", json.loads(reply))
        self.assertNotIn("withheld", reply)

    def test_policy_denial_still_prevents_delivery(self):
        agent = self.make_agent({"success": True, "reference": "B123"})
        peer = ConversableAgent("forbidden", llm_config=False, human_input_mode="NEVER")
        with patch.object(ConversableAgent, "generate_reply", return_value='{"action":"book","args":{}}'):
            reply = agent.generate_reply(messages=[], sender=peer)
        with patch.object(agent.monitor, "capture_and_log", return_value=(False, {"reason": "denied"})) as check:
            agent._send_with_retry(reply, peer, False, True, max_retries=1)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(peer.chat_messages.get(agent, []), [])

    def test_mapping_requires_registered_schema(self):
        agent = self.make_agent({"success": True, "reference": "B123"})
        with self.assertRaises(ValueError):
            agent.register_tool_result_message("book", "unregistered")
