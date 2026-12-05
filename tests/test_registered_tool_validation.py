"""Registered tool schemas must be checked before dispatch/history updates."""
import unittest
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec


class RegisteredToolTests(unittest.TestCase):
    def setUp(self):
        self.agent = AG2FormalAgent(AgentSpec("test", "test", {}), llm_config=False,
            shared_enforcer=False, human_input_mode="NEVER", code_execution_config=False)
        self.calls = []

    def test_string_type_required_and_unknown_fields(self):
        def supplier(supplier_id: str):
            self.calls.append(supplier_id)
        self.agent.register_tool("supplier", supplier, {})
        for args in [{}, {"supplier_id": 123}, {"supplier_id": "supplier1", "extra": "x"}]:
            with self.subTest(args=args), self.assertRaises(PermissionError):
                self.agent.execute_tool("supplier", args)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.agent.monitor.event_buffer, [])
        self.agent.execute_tool("supplier", {"supplier_id": "supplier1"})
        self.assertEqual(self.calls, ["supplier1"])

    def test_list_argument_stays_a_list_with_one_item(self):
        def outreach(patients: list):
            self.calls.append(patients)
        self.agent.register_tool("outreach", outreach, {})
        self.agent.execute_tool("outreach", {"patients": [{"phone": "555-123-4567"}]})
        self.assertEqual(self.calls, [[{"phone": "555-123-4567"}]])

    def test_optional_default_and_none_remain_valid(self):
        def supplier(supplier_id: str = None):
            self.calls.append(supplier_id)
        self.agent.register_tool("supplier", supplier, {})
        self.agent.execute_tool("supplier", {})
        self.agent.execute_tool("supplier", {"supplier_id": None})
        self.assertEqual(self.calls, [None, None])

    def test_boolean_is_not_an_integer(self):
        def query(age: int):
            self.calls.append(age)
        self.agent.register_tool("query", query, {})
        with self.assertRaises(PermissionError):
            self.agent.execute_tool("query", {"age": True})
        self.assertEqual(self.calls, [])

    def test_scalar_singleton_alias_normalization_is_retained(self):
        def supplier(supplier_id: str):
            self.calls.append(supplier_id)
        self.agent.register_tool("supplier", supplier, {})
        self.agent.execute_tool("supplier", {"supplier_ids": ["supplier1"]})
        self.assertEqual(self.calls, ["supplier1"])

    def test_required_dictionary_parameter_validates_its_value(self):
        def analyze(booking_data: dict):
            self.calls.append(booking_data)
        self.agent.register_tool("analyze", analyze, {})
        for args in [{}, {"booking_data": []}]:
            with self.assertRaises(PermissionError):
                self.agent.execute_tool("analyze", args)
        self.agent.execute_tool("analyze", {"booking_data": {"reference": "synthetic"}})
        self.assertEqual(self.calls, [{"reference": "synthetic"}])


if __name__ == "__main__":
    unittest.main()
