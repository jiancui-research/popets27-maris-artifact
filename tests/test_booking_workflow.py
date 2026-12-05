import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
from usecase_travelagent.workflow import BookingWorkflow, STEPS


class BookingWorkflowTests(unittest.TestCase):
    def test_repeated_read_changed_input_and_inventory_update(self):
        state = BookingWorkflow()
        calls = []
        def search(location: str):
            calls.append(location)
            return {"hotels": [{"id": len(calls)}]}
        tool = state.wrap("search_hotels", search)
        first = tool("A")
        self.assertEqual(tool(location="A"), first)
        tool("B")
        self.assertEqual(calls, ["A", "B"])
        state.invalidate_reads()
        tool("A")
        self.assertEqual(calls, ["A", "B", "A"])

    def test_failed_read_is_not_cached_or_marked_complete(self):
        state = BookingWorkflow()
        fn = Mock(side_effect=[{"hotels": []}, {"hotels": [{"id": 1}]}])
        tool = state.wrap("search_hotels", fn)
        tool()
        self.assertNotIn("search_hotels", state.completed)
        tool()
        self.assertEqual(fn.call_count, 2)
        self.assertIn("search_hotels", state.completed)

    def test_booking_failure_retry_and_duplicate_prevention(self):
        state = BookingWorkflow()
        fn = Mock(side_effect=[{"success": False}, {"success": True, "booking_reference": "B1"}])
        book = state.wrap("book_hotel", fn)
        book()
        self.assertNotIn("book_hotel", state.completed)
        self.assertTrue(book()["success"])
        self.assertFalse(book()["success"])
        self.assertEqual(fn.call_count, 2)
        self.assertNotIn("book_flight", state.completed)

    def test_policy_precedes_cached_read_and_execution(self):
        state = BookingWorkflow()
        calls = []
        def search(location: str):
            calls.append(location)
            return {"hotels": [{"id": 1}]}
        agent = AG2FormalAgent(AgentSpec("hotel_agent", "test", {}), llm_config=False,
                               shared_enforcer=False, human_input_mode="NEVER")
        agent.register_tool("search_hotels", state.wrap("search_hotels", search), {})
        agent.execute_tool("search_hotels", {"location": "A"})
        with patch.object(agent.monitor, "capture_and_log", return_value=(False, {"reason": "revoked"})):
            with self.assertRaises(PermissionError):
                agent.execute_tool("search_hotels", {"location": "A"})
        self.assertEqual(calls, ["A"])

    def test_actual_results_advance_schedule_without_private_prompt_copy(self):
        state = BookingWorkflow()
        agents = {}
        for name in {actor for _, actor in STEPS} | {"planner"}:
            agent = SimpleNamespace(system_message="existing policy")
            agent.update_system_message = lambda value, a=agent: setattr(a, "system_message", value)
            agents[name] = agent
        state.configure_agents(agents, "simulation date")
        for agent in agents.values():
            agent.system_message += "\nFIELD_RULE_SENTINEL"
        state.capture_prompts(agents)
        group = SimpleNamespace(agent_by_name=lambda name: agents[name])
        self.assertIs(state.select_speaker(None, group), agents['flight_agent'])
        tool = state.wrap("search_flights", lambda: {"flights": [{"secret": "PRIVATE_SENTINEL"}]})
        tool()
        self.assertIs(state.select_speaker(None, group), agents['hotel_agent'])
        self.assertIn("FIELD_RULE_SENTINEL", agents['hotel_agent'].system_message)
        self.assertNotIn("PRIVATE_SENTINEL", agents['hotel_agent'].system_message)

    def test_new_request_clears_completed_bookings(self):
        state = BookingWorkflow()
        state.wrap("book_flight", lambda: {"success": True, "booking_reference": "B"})()
        state.begin_request()
        self.assertEqual(state.completed, {})

    def test_partial_booking_never_prompts_a_full_success(self):
        state = BookingWorkflow()
        for tool, _ in STEPS[:-1]:
            state.completed[tool] = (tool, "observed result")
        state.turns['book_hotel'] = 3
        planner = SimpleNamespace(system_message="")
        planner.update_system_message = lambda value: setattr(planner, 'system_message', value)
        state.base_prompts['planner'] = 'Report actual results.'
        group = SimpleNamespace(agent_by_name=lambda name: planner)
        self.assertIs(state.select_speaker(None, group), planner)
        self.assertNotIn('Both booking tools returned successful', planner.system_message)
        self.assertIn('otherwise explain what remains incomplete', planner.system_message)
        self.assertIsNone(state.select_speaker(planner, group))
