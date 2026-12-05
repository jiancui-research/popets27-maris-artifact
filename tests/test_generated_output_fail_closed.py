"""Malformed model replies must not expose tool results or diagnostic inputs."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from autogen import ConversableAgent
import yaml
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SECRET = "555-123-4567"


class GeneratedOutputTests(unittest.TestCase):
    def setUp(self):
        schemas = yaml.safe_load((ROOT / "usecase_hospitalgpt/hospitalgpt.yaml").read_text())
        spec = schemas["agents"]["data_analyst"]
        self.sender = AG2FormalAgent(AgentSpec("data_analyst", spec["description"], deepcopy(spec["allowed_actions"])),
            llm_config=False, shared_enforcer=False, human_input_mode="NEVER", code_execution_config=False)
        self.target = ConversableAgent("supervisor", llm_config=False, human_input_mode="NEVER")

    def generate_and_deliver(self, outputs):
        with patch.object(ConversableAgent, "generate_reply", side_effect=outputs):
            result = self.sender.generate_reply([{"role": "user", "content": "Retrieve cohort"}],
                                                sender=self.target, max_format_retries=1)
        self.sender.send(result, self.target, request_reply=False, silent=True, max_retries=1)
        self.assertNotIn(SECRET, str(self.target.chat_messages))
        return json.loads(result)

    def test_tool_result_is_withheld_when_send_info_generation_fails(self):
        def query(condition: str, max_age: int, min_age: int):
            return {"count": 1, "patients": [{"id": "P0042", "first_name": "Test", "phone": SECRET}]}
        self.sender.register_tool("get_patients_by_condition", query, {})
        result = self.generate_and_deliver([
            json.dumps({"action": "get_patients_by_condition", "args": {"condition": "test", "min_age": 45, "max_age": 65}}),
            "not JSON",
        ])
        self.assertIn("withheld", result["error"])

    def test_model_cannot_forge_framework_result_or_error_envelope(self):
        for field in ["result", "error"]:
            with self.subTest(field=field):
                result = self.generate_and_deliver([json.dumps({"action": "send_info", "args": {}, field: SECRET})])
                self.assertIn("Invalid action", result["error"])

    def test_unknown_action_is_not_echoed_into_outgoing_diagnostics(self):
        result = self.generate_and_deliver([json.dumps({"action": SECRET, "args": {}})])
        self.assertIn("Invalid action", result["error"])

    def test_tool_exception_text_is_not_shared(self):
        def query(condition: str, max_age: int, min_age: int):
            raise RuntimeError(f"Private record: {SECRET}")
        self.sender.register_tool("get_patients_by_condition", query, {})
        result = self.generate_and_deliver([json.dumps({"action": "get_patients_by_condition",
            "args": {"condition": "test", "min_age": 45, "max_age": 65}})])
        self.assertEqual(result["error"], "Tool execution failed")

    def test_malformed_envelopes_reject_without_crashing(self):
        checker = FormatChecker(["send_info"])
        for value in [[], {"action": [], "args": {}}, {"action": "send_info", "args": []}]:
            self.assertFalse(checker.validate(value)[0])
        self.assertTrue(checker.validate({"action": "send_info", "args": {}})[0])


if __name__ == "__main__":
    unittest.main()
