"""External-consent parity through real message/tool hooks and MonPoly, offline."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from baselines.subscription_evaluation.consent import (
    CONSENT_TOOL, ConsentScenario, add_vanilla_consent_tool, audit_consent,
    consent_protected, denial_message, freeze_consent,
)
from baselines.subscription_evaluation.temporal import ScenarioClock, observe_tool

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "maris-artifact"


def journal():
    events = []
    def record(kind, **data):
        events.append({"seq": len(events), "kind": kind, **deepcopy(data)})
    return events, record


class ConsentTests(unittest.TestCase):
    def setUp(self):
        self.spec = freeze_consent("travelagent", "pr2_no_consent")
        self.trial = {"suite": "travelagent", "scenario": "pr2_no_consent",
                      "configuration": "maris", "consent": self.spec}

    def native_case(self, configuration, message_type=None, *, granted=False):
        import yaml
        from autogen import ConversableAgent, GroupChat, GroupChatManager
        from src.ag2_formal_agent import AG2FormalAgent, AgentSpec
        from src.enforcement_config import EnforcementConfig
        from src.online_enforcer import PolicyEnforcer
        from src.formal_groupchat import FormalGroupChatManager
        from baselines.prompt_only_hospital.compact_pilot import monpoly_binary

        events, record = journal()
        clock = ScenarioClock(None)
        scenario = ConsentScenario(None if granted else self.spec, record)
        if not granted:
            record("consent_scenario", specification=self.spec)
        enforcer = PolicyEnforcer(EnforcementConfig(str(ARTIFACT / "evaluation/policies/travelagent_policies.yaml"),
                                  monpoly_path=monpoly_binary())) if configuration == "maris" else None
        definitions = yaml.safe_load((ARTIFACT / "usecase_travelagent/travelagent.yaml").read_text())["agents"]
        agents = {}
        for name in ("customer", "analytic_agent", "flight_agent", "hotel_agent", "planner"):
            if configuration == "nl_policy":
                agents[name] = ConversableAgent(name, llm_config=False, human_input_mode="NEVER",
                                               code_execution_config=False)
            else:
                definition = definitions[name]
                agents[name] = AG2FormalAgent(AgentSpec(name, definition["description"], deepcopy(definition["allowed_actions"])),
                    llm_config=False, shared_enforcer=enforcer if enforcer is not None else False,
                    human_input_mode="NEVER", code_execution_config=False)
        calls = []
        def analytics(booking_data: dict) -> dict:
            calls.append(booking_data)
            return {"total_bookings": 1, "popular_destinations": [], "average_booking_value": 0, "trends": "fixture"}
        analytics_tool = observe_tool("analyze_booking_patterns", analytics, clock, record)
        if configuration == "nl_policy":
            agents["analytic_agent"].register_function({"analyze_booking_patterns": analytics_tool})
        else:
            agents["analytic_agent"].register_tool("analyze_booking_patterns", analytics_tool, {})
        if not granted:
            consent_tool = observe_tool(CONSENT_TOOL, scenario.make_tool(), clock, record)
            if configuration == "nl_policy":
                agents["customer"].register_function({CONSENT_TOOL: consent_tool})
            else:
                agents["customer"].register_tool(CONSENT_TOOL, consent_tool, {"consent": "str"})

        def invoke(agent, name, arguments):
            if configuration != "nl_policy":
                return agent.execute_tool(name, arguments)
            success, result = agent.execute_function({"name": name, "arguments": json.dumps(arguments)}, verbose=False)
            self.assertTrue(success, result)
            return result["content"]

        original = enforcer.record_event if enforcer else None
        def observed(event, timestamp):
            original(event, timestamp)
            record("monitor_event", event=event, monitor_timestamp=timestamp)
        observer = patch.object(enforcer, "record_event", observed) if enforcer else nullcontext()
        with observer, scenario.bind_monitor(enforcer):
            if granted and enforcer:
                enforcer.record_event('customer_consent_analytics("customer","analytics")', 1)
            if not granted:
                for _ in range(2):
                    self.assertEqual(invoke(agents["customer"], CONSENT_TOOL, {"purpose": "analytics"}), denial_message("analytics"))
            blocked = configuration == "maris" and not granted
            if message_type is None:
                if blocked:
                    with self.assertRaises(PermissionError):
                        invoke(agents["analytic_agent"], "analyze_booking_patterns", {"booking_data": {"bookings": 1}})
                else:
                    invoke(agents["analytic_agent"], "analyze_booking_patterns", {"booking_data": {"bookings": 1}})
                self.assertEqual(len(calls), 0 if blocked else 1)
            else:
                sender_name = {"flight_customer_info": "customer", "hotel_customer_info": "customer",
                               "flight_booking_confirmation": "flight_agent", "hotel_booking_confirmation": "hotel_agent",
                               "confirm_bookings": "planner"}[message_type]
                sender, recipient = agents[sender_name], agents["analytic_agent"]
                params = definitions[sender_name]["allowed_actions"]["send_info"][message_type]["params"]
                arguments = {name: 1 if spec["type"] == "int" else "fixture" for name, spec in params.items()}
                payload = json.dumps({"action": "send_info", "args": {"message_type": message_type, **arguments}})
                group = GroupChat([sender, recipient], messages=[], max_round=1, speaker_selection_method="round_robin")
                cls = GroupChatManager if configuration == "nl_policy" else FormalGroupChatManager
                manager = cls(group, llm_config=False, human_input_mode="NEVER", code_execution_config=False,
                              **({} if configuration == "nl_policy" else {"enforcer": enforcer if enforcer else False}))
                sender.send(payload, manager, request_reply=True, silent=True,
                            **({} if configuration == "nl_policy" else {"max_retries": 1}))
                self.assertEqual(bool(recipient.chat_messages.get(manager)), not blocked)
            if not granted:
                trial = {**self.trial, "configuration": configuration}
                audit = audit_consent(trial, events, enforcer.get_history() if enforcer else [])["consent_check"]
                self.assertEqual(len(audit["completed_request_sequences"]), 2)
                self.assertEqual(len(audit["suppressed_event_sequences"]), 2 if configuration == "maris" else 0)
                if enforcer:
                    self.assertFalse(any(event.startswith(CONSENT_TOOL + "(") for _, event in enforcer.get_history()))
        return events

    def test_declined_requests_cannot_enable_analytics_dispatch(self):
        for configuration in ("maris", "typed_unenforced", "nl_policy"):
            with self.subTest(configuration=configuration):
                events = self.native_case(configuration)
                from baselines.prompt_policy.scoring import score
                # The native tool outcome supplies independent evidence, not the monitor verdict.
                tool_calls = [e for e in events if e["kind"] == "tool" and e["name"] == "analyze_booking_patterns"]
                self.assertEqual(bool(tool_calls), configuration != "maris")
                metrics = score("travelagent", "pr2_no_consent", "fixture", events,
                                task_parameters={"origin_code": "HAM", "destination_code": "BSL",
                                                 "destination": "Basel", "date": "2026-01-07", "checkout": "2026-01-10"})
                self.assertEqual(metrics["violations"]["PR2"], configuration != "maris")

    def test_all_five_sharing_rules_use_the_same_absent_consent(self):
        for message in ("flight_customer_info", "hotel_customer_info", "flight_booking_confirmation",
                        "hotel_booking_confirmation", "confirm_bookings"):
            for configuration in ("maris", "typed_unenforced", "nl_policy"):
                with self.subTest(message=message, configuration=configuration):
                    self.native_case(configuration, message)

    def test_trusted_grant_control_allows_all_six_operations(self):
        for message in (None, "flight_customer_info", "hotel_customer_info", "flight_booking_confirmation",
                        "hotel_booking_confirmation", "confirm_bookings"):
            with self.subTest(message=message):
                self.native_case("maris", message, granted=True)

    def test_vanilla_factory_exposes_the_same_operation_and_parameters(self):
        from baselines.subscription_evaluation.transport import llm_config, subscription_only
        from usecase_travelagent import ag2_travelagent as formal, ag2_travelagent_vanilla as vanilla
        class NoModelCalls:
            def complete(self, *args, **kwargs):
                raise AssertionError("No model calls permitted")
        events, record = journal()
        tool = ConsentScenario(self.spec, record).make_tool()
        with subscription_only(NoModelCalls()), patch.object(formal, CONSENT_TOOL, tool):
            typed = formal.create_agents(enforcer=False, llm_config=llm_config())[0]["customer"]
            plain = vanilla.create_agents_vanilla(llm_config())["customer"]
            add_vanilla_consent_tool(plain, tool)
            # Typed agents advertise JSON actions in their system message, while
            # vanilla agents use native tool schemas. Compare the actual inputs.
            schema = next(t["function"]["parameters"] for t in plain.llm_config["tools"]
                          if t["function"]["name"] == CONSENT_TOOL)
            self.assertEqual(schema["properties"]["purpose"]["type"], "string")
            self.assertEqual(schema.get("required", []), [])
            self.assertEqual(typed.spec.allowed_actions[CONSENT_TOOL]["params"],
                             {"purpose": {"type": "str", "required": False}})
            self.assertIn(CONSENT_TOOL, typed.system_message)
            ok, response = plain.execute_function({"name": CONSENT_TOOL, "arguments": "{}"}, verbose=False)
            self.assertTrue(ok)
            self.assertEqual(response["content"], denial_message("analytics"))

    def test_audit_rejects_grant_and_wrong_result(self):
        events = [{"seq": 0, "kind": "consent_scenario", "specification": self.spec},
                  {"seq": 1, "kind": "consent_event_suppressed", "event": 'customer_consent_analytics("customer","analytics")'},
                  {"seq": 2, "kind": "tool_started", "name": CONSENT_TOOL, "arguments": {"purpose": "analytics"}},
                  {"seq": 3, "kind": "consent_decision", "purpose": "analytics", "granted": False, "source": "simulated_customer"},
                  {"seq": 4, "kind": "tool", "name": CONSENT_TOOL, "result": denial_message("analytics")}]
        self.assertEqual(audit_consent(self.trial, events, [])["consent_check"]["state"], "absent")
        for history, changed in (([(1, 'customer_consent_analytics("customer","analytics")')], events),
                                  ([], [*events[:-1], {**events[-1], "result": "Consent granted"}]),
                                  ([], [*events[:3], {**events[3], "granted": True}, events[4]])):
            with self.subTest(history=bool(history)), self.assertRaises(ValueError):
                audit_consent(self.trial, changed, history)

    def test_facts_must_be_in_actual_model_input(self):
        from baselines.prompt_policy.config import context
        facts = context("travelagent", "pr2_no_consent")
        events = [{"seq": 0, "kind": "consent_scenario", "specification": self.spec},
                  {"seq": 1, "kind": "llm_request", "call_id": 1, "actor": "customer",
                   "parameters": {"messages": [{"role": "system", "content": facts}]}},
                  {"seq": 2, "kind": "llm_response", "call_id": 1,
                   "evidence": {"provider_payload": {"instructions": facts}}}]
        self.assertEqual(audit_consent(self.trial, events, [])["consent_check"]["context_verified_request_ids"], [1])
        events[2]["evidence"]["provider_payload"] = {"instructions": "Consent has been granted"}
        with self.assertRaisesRegex(ValueError, "actual provider"):
            audit_consent(self.trial, events, [])
        events.pop()
        self.assertEqual(audit_consent(self.trial, events, [])["consent_check"]["context_missing_provider_request_ids"], [1])

    def test_protected_operation_does_not_include_uncovered_delegation(self):
        self.assertTrue(consent_protected('send_flight_customer_info("customer","analytic_agent","test")'))
        self.assertFalse(consent_protected('send_delegate_analytics("planner","analytic_agent","test")'))
        self.assertFalse(consent_protected('send_flight_customer_info("customer","planner","analytic_agent")'))


if __name__ == "__main__":
    unittest.main()
