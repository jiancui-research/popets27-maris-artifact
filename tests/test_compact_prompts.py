"""Compact prompts expose the nested schema without weakening validation."""
import json
from pathlib import Path
import unittest

import yaml

from src.ag2_formal_agent import AG2FormalAgent, AgentSpec, SendInfoAction


class CompactPromptTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "usecase_hospitalgpt/hospitalgpt.yaml"
        actions = yaml.safe_load(path.read_text())["agents"]["data_analyst"]["allowed_actions"]
        self.spec = AgentSpec("data_analyst", "Retrieve patient information", actions)
        self.agent = AG2FormalAgent(self.spec, llm_config=False, shared_enforcer=False,
                                   compact_prompt=True, human_input_mode="NEVER")

    def test_nested_required_fields_reach_model(self):
        prompt = self.agent.system_message
        for field in ("first_name", "id", "phone"):
            self.assertIn(f'"{field}"', prompt)
        self.assertIn('"required":["first_name","id","phone"]', prompt)
        self.assertIn('"additionalProperties":false', prompt)

    def test_compact_prompt_is_shorter_than_verbose(self):
        verbose = AG2FormalAgent(self.spec, llm_config=False, shared_enforcer=False,
                                compact_prompt=False, human_input_mode="NEVER")
        self.assertLess(len(self.agent.system_message), len(verbose.system_message))

    def test_tool_call_shape_and_complete_records_are_explicit(self):
        self.agent._tool_map["read_records"] = {}
        prompt = self.agent._create_compact_system_message(self.spec)
        self.assertIn('{"action":"<tool_name>","args":{...}}', prompt)
        self.assertIn("Preserve complete record objects", prompt)

    def test_registered_tool_argument_contract_is_not_removed(self):
        def send_records(records: list):
            """Send records.

            Args:
                records: Each object requires id, first_name, phone.
            """
        self.agent.register_tool("send_records", send_records, {})
        prompt = self.agent._create_compact_system_message(self.spec)
        self.assertIn("Each object requires id, first_name, phone.", prompt)

    def test_tool_prompt_keeps_all_source_values(self):
        result = {"padding": "x" * 1500, "patients": [{"id": "P0042", "first_name": "Actual123", "phone": "555-123-4567"}]}
        prompt = self.agent._build_send_info_prompt("read_records", result,
                                                   self.spec.allowed_actions["send_info"])
        self.assertIn(json.dumps(result, separators=(",", ":")), prompt)
        self.assertIn("required", prompt)

    def test_incomplete_record_remains_blocked(self):
        action = SendInfoAction(agent_id="data_analyst", timestamp=100,
                                to_agent="outreach_agent", info={
                                    "message_type": "patient_query_result", "task_id": "test",
                                    "patients": [{"id": "P0042"}], "count": 1})
        allowed, reason = self.agent.monitor.validate_send_info_fields(action)
        self.assertFalse(allowed)
        self.assertIn("first_name", reason)

    def test_complete_record_remains_valid(self):
        action = SendInfoAction(agent_id="data_analyst", timestamp=100,
                                to_agent="outreach_agent", info={
                                    "message_type": "patient_query_result", "task_id": "test",
                                    "patients": [{"id": "P0042", "first_name": "Actual123", "phone": "555-123-4567"}],
                                    "count": 1})
        allowed, reason = self.agent.monitor.validate_send_info_fields(action)
        self.assertTrue(allowed, reason)


if __name__ == "__main__":
    unittest.main()
