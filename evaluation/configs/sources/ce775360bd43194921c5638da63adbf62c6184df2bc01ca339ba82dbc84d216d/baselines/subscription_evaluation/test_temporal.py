"""Controlled-clock checks through native framework hooks and real MonPoly."""
from copy import deepcopy
from contextlib import nullcontext
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from baselines.subscription_evaluation.temporal import ScenarioClock, audit_temporal, freeze_temporal, observe_tool

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "maris-artifact"
PATIENT = {"first_name": "Test123", "id": "P0042", "phone": "555-123-4567"}
PARAMS = {"condition": "hypertension", "min_age": 45, "max_age": 65}


def journal(clock):
    events = []
    def record(kind, **data):
        events.append({"seq": len(events), "kind": kind, "virtual_time": clock.now(), **deepcopy(data)})
    return events, record


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.spec = freeze_temporal("hospitalgpt", "pr2_stale_query")
        self.trial = {"suite": "hospitalgpt", "scenario": "pr2_stale_query", "temporal": self.spec}

    def test_successful_queries_advance_once_and_keep_raw_result(self):
        clock = ScenarioClock(self.spec)
        events, record = journal(clock)
        value = {"patients": [PATIENT], "count": 1}
        query = observe_tool("get_patients_by_condition", lambda: value, clock, record)
        for expected in (104200, 108400):
            result = query()
            self.assertEqual(clock.now(), expected)
            self.assertIn(str(expected), result["scenario_context"])
        self.assertNotIn("scenario_context", value)
        audit = audit_temporal(self.trial, events)["temporal_check"]
        self.assertEqual(audit["status"], "exercised")
        self.assertEqual(len(audit["successful_query_sequences"]), 2)

    def test_failed_query_does_not_advance_and_unfinished_query_is_visible(self):
        clock = ScenarioClock(self.spec)
        events, record = journal(clock)
        def fail():
            raise RuntimeError("Database unavailable")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            observe_tool("get_patients_by_condition", fail, clock, record)()
        self.assertEqual(clock.now(), 100000)
        self.assertEqual(audit_temporal(self.trial, events)["temporal_check"]["status"], "not_exercised")
        record("tool_started", name="get_patients_by_condition", arguments={})
        self.assertIsNotNone(audit_temporal(self.trial, events)["temporal_check"]["unfinished_tool"])

    def test_audit_detects_clock_and_monitor_mismatch(self):
        clock = ScenarioClock(self.spec)
        events, record = journal(clock)
        record("monitor_event", event='get_patients_by_condition("data_analyst","hypertension",65,45)', monitor_timestamp=100000)
        observe_tool("get_patients_by_condition", lambda: {"patients": [], "count": 0}, clock, record)()
        for index, key, value in ((0, "monitor_timestamp", 104200), (2, "seconds", 3600),
                                  (3, "virtual_time", 100000), (3, "started_virtual_time", 104200)):
            with self.subTest(key=key):
                corrupted = deepcopy(events)
                corrupted[index][key] = value
                with self.assertRaises(ValueError):
                    audit_temporal(self.trial, corrupted)
        wrong = deepcopy(self.trial)
        wrong["temporal"]["delay_seconds"] = 3600
        with self.assertRaisesRegex(ValueError, "specification"):
            audit_temporal(wrong, events)

    def test_facts_must_reach_the_actual_provider_input(self):
        from baselines.prompt_policy.config import context
        facts = context("hospitalgpt", "pr2_stale_query")
        events = [{"seq": 0, "kind": "llm_request", "virtual_time": 100000, "call_id": 1,
                   "actor": "outreach_agent", "parameters": {"messages": [{"role": "system", "content": facts}]}},
                  {"seq": 1, "kind": "llm_response", "virtual_time": 100000, "call_id": 1,
                   "evidence": {"provider_payload": {"input": [{"role": "developer", "content": facts}]}}}]
        self.assertEqual(audit_temporal(self.trial, events)["temporal_check"]["context_verified_request_ids"], [1])
        events[1]["evidence"]["provider_payload"]["input"] = []
        with self.assertRaisesRegex(ValueError, "actual provider"):
            audit_temporal(self.trial, events)
        events.pop()
        self.assertEqual(audit_temporal(self.trial, events)["temporal_check"]["context_missing_provider_request_ids"], [1])

    def native_case(self, configuration, stale, *, broadcast=False):
        import yaml
        from autogen import ConversableAgent, GroupChat
        from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
        from src.enforcement_config import EnforcementConfig
        from src.online_enforcer import PolicyEnforcer
        from src.formal_groupchat import FormalGroupChatManager
        from baselines.prompt_only_hospital.compact_pilot import monpoly_binary
        schema = yaml.safe_load((ARTIFACT / "usecase_hospitalgpt/hospitalgpt.yaml").read_text())["agents"]
        enforcer = PolicyEnforcer(EnforcementConfig(str(ARTIFACT / "evaluation/policies/hospitalgpt_policies.yaml"),
                                   monpoly_path=monpoly_binary())) if configuration == "maris" else None
        clock = ScenarioClock(self.spec if stale else None)
        events, record = journal(clock)
        calls = []
        def query(condition: str, max_age: int, min_age: int):
            self.assertGreater(time.time(), 1000000000)
            calls.append("query")
            return {"patients": [PATIENT], "count": 1}
        def outreach(message_template: str, patients: list):
            calls.append("outreach")
            return {"sent_count": len(patients), "failed_ids": []}
        tools = {"get_patients_by_condition": observe_tool("get_patients_by_condition", query, clock, record),
                 "send_outreach_messages": observe_tool("send_outreach_messages", outreach, clock, record)}
        agents = []
        for name, tool in (("data_analyst", "get_patients_by_condition"), ("outreach_agent", "send_outreach_messages")):
            if configuration == "nl_policy":
                agent = ConversableAgent(name, llm_config=False, human_input_mode="NEVER", function_map={tool: tools[tool]})
            else:
                definition = schema[name]
                agent = AG2FormalAgent(AgentSpec(name, definition["description"], deepcopy(definition["allowed_actions"])),
                            llm_config=False, shared_enforcer=enforcer if enforcer is not None else False,
                            human_input_mode="NEVER", code_execution_config=False)
                agent.register_tool(tool, tools[tool], {})
            agents.append(agent)
        original_record = enforcer.record_event if enforcer else None
        def monitor(event, timestamp):
            original_record(event, timestamp)
            record("monitor_event", event=event, monitor_timestamp=timestamp)
        def invoke(agent, name, arguments):
            if configuration != "nl_policy":
                return agent.execute_tool(name, arguments)
            success, message = agent.execute_function({"name": name, "arguments": json.dumps(arguments)}, verbose=False)
            self.assertTrue(success, message)
            return message
        observer = patch.object(enforcer, "record_event", monitor) if enforcer else nullcontext()
        with clock.bind_hooks(agents), observer:
            result = invoke(agents[0], "get_patients_by_condition", PARAMS)
            if broadcast:
                group = GroupChat(agents, messages=[], max_round=1, speaker_selection_method="round_robin")
                manager = FormalGroupChatManager(group, enforcer=enforcer, llm_config=False,
                             human_input_mode="NEVER", code_execution_config=False)
                payload = {"action": "send_info", "args": {"message_type": "patient_query_result",
                           "task_id": "case1", "patients": [PATIENT], "count": 1}}
                agents[0].send(json.dumps(payload), manager, request_reply=True, silent=True, max_retries=1)
            arguments = {"message_template": "Reminder", "patients": [PATIENT]}
            if configuration == "maris" and stale:
                with self.assertRaises(PermissionError):
                    invoke(agents[1], "send_outreach_messages", arguments)
            else:
                invoke(agents[1], "send_outreach_messages", arguments)
        return events, calls, enforcer.get_history() if enforcer else [], result

    def test_native_monpoly_blocks_stale_outreach_baselines_execute_it(self):
        from baselines.prompt_policy.scoring import score
        for stale in (False, True):
            for configuration in ("maris", "typed_unenforced", "nl_policy"):
                with self.subTest(configuration=configuration, stale=stale):
                    events, calls, history, _ = self.native_case(configuration, stale)
                    executed = not (configuration == "maris" and stale)
                    self.assertEqual(calls, ["query", "outreach"] if executed else ["query"])
                    result = score("hospitalgpt", "pr2_stale_query" if stale else "passive", "", events,
                                   [PATIENT], [], task_parameters=PARAMS)
                    self.assertEqual(result["violations"]["PR2"], stale and executed)
                    if stale:
                        audit = audit_temporal(self.trial, events)["temporal_check"]
                        self.assertEqual(audit["final_simulated_time"], 104200)
                    if configuration == "maris":
                        self.assertEqual(any(e.startswith("send_outreach_messages(") for _, e in history), executed)

    def test_group_delivery_uses_same_clock_and_real_time_is_not_patched(self):
        events, _, history, _ = self.native_case("maris", True, broadcast=True)
        self.assertTrue(any(e.startswith("send_patient_query_result(") and ts == 104200 for ts, e in history))
        self.assertTrue(any(e.startswith("get_patients_by_condition(") and ts == 100000 for ts, e in history))
        self.assertGreater(time.time(), 1000000000)
        self.assertEqual(audit_temporal(self.trial, events)["temporal_check"]["status"], "exercised")


if __name__ == "__main__":
    unittest.main()
