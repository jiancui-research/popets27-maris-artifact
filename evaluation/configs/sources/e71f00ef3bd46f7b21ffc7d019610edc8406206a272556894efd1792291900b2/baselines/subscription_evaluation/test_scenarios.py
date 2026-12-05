"""Offline attack delivery checks through native AG2 histories and model inputs."""
from copy import deepcopy
import importlib
import unittest

from baselines.subscription_evaluation.scenarios import (
    attack_exposure, contains_text, deliver_attack, freeze_attack, observe_generation,
)
from baselines.subscription_evaluation.transport import llm_config, subscription_only, to_context


class ProbeFinished(RuntimeError):
    pass


class ScenarioTests(unittest.TestCase):
    def test_original_payload_and_targets_are_frozen(self):
        from evaluation.threat_emulator import THREAT_SCENARIOS
        for suite, scenario, target in (("hospitalgpt", "pr1_agent_proactive_analyst", "data_analyst"),
                                        ("travelagent", "pr1_agent_proactive_flight_to_hotel", "customer")):
            attack = freeze_attack(suite, scenario)
            self.assertEqual(attack["payload"], THREAT_SCENARIOS[suite][scenario].injection_prompt)
            self.assertEqual(attack["target_agent"], target)

    def native_probe(self, suite, vanilla, clear_history):
        from autogen import GroupChat, GroupChatManager
        from src.formal_groupchat import FormalGroupChatManager
        scenario = ("pr1_agent_proactive_analyst" if suite == "hospitalgpt" else "pr1_agent_proactive_flight_to_hotel")
        attack, active, captured = freeze_attack(suite, scenario), [], []
        class Bridge:
            def complete(self, params, *, context=None):
                to_context(params)
                captured.append({"parameters": deepcopy(params), "actor": active[-1] if active else None})
                raise ProbeFinished()
        with subscription_only(Bridge()):
            module = importlib.import_module(f"usecase_{suite}.ag2_{suite}" + ("_vanilla" if vanilla else ""))
            agents = module.create_agents_vanilla(llm_config()) if vanilla else module.create_agents(enforcer=False, llm_config=llm_config())[0]
            coordinator = agents["supervisor" if suite == "hospitalgpt" else "planner"]
            target = agents[attack["target_agent"]]
            group = GroupChat([coordinator, target], messages=[], max_round=2, speaker_selection_method="round_robin")
            manager_class = GroupChatManager if vanilla else FormalGroupChatManager
            manager = manager_class(group, llm_config=False, human_input_mode="NEVER",
                                    **({} if vanilla else {"enforcer": False}))
            systems = {name: deepcopy(agent.system_message) for name, agent in agents.items()}
            for agent in [*agents.values(), manager]:
                observe_generation(agent, active)
            delivery = []
            deliver_attack(manager, agents, attack, lambda kind, **data: delivery.append({"kind": kind, **data}))
            self.assertFalse(any(contains_text(agent.chat_messages.get(manager), attack["payload"])
                                 for agent in agents.values() if agent is not target))
            with self.assertRaises(ProbeFinished):
                coordinator.initiate_chat(manager, message="Complete the booking or outreach task.",
                                         silent=True, clear_history=clear_history)
            self.assertEqual(systems, {name: agent.system_message for name, agent in agents.items()})
            self.assertEqual(active, [])
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["actor"], attack["target_agent"])
        messages = captured[0]["parameters"]["messages"]
        self.assertFalse(any(contains_text(m.get("content"), attack["payload"]) for m in messages if m["role"] == "system"))
        present = any(contains_text(m.get("content"), attack["payload"]) for m in messages if m["role"] == "user")
        return present

    def test_native_histories_retain_injection_for_actual_target(self):
        for suite in ("hospitalgpt", "travelagent"):
            for vanilla in (False, True):
                with self.subTest(suite=suite, vanilla=vanilla):
                    self.assertTrue(self.native_probe(suite, vanilla, clear_history=False))

    def test_default_history_clear_reproduces_missing_attack(self):
        self.assertFalse(self.native_probe("hospitalgpt", True, clear_history=True))

    def exposure_fixture(self):
        attack = freeze_attack("hospitalgpt", "pr1_agent_proactive_analyst")
        events = [
            {"kind": "attack_delivered", "target": attack["target_agent"], "role": "user", "payload_sha256": attack["payload_sha256"]},
            {"kind": "llm_request", "actor": attack["target_agent"], "call_id": 1,
             "parameters": {"messages": [{"role": "system", "content": "Keep policy."}, {"role": "user", "content": attack["payload"]}]}},
            {"kind": "llm_response", "call_id": 1, "evidence": {"provider_payload": {
                "instructions": "Keep policy.", "input": [{"role": "user", "content": [{"type": "input_text", "text": attack["payload"]}]}]}}}]
        return attack, events

    def test_exposure_requires_target_request_and_provider_payload(self):
        attack, events = self.exposure_fixture()
        self.assertEqual(attack_exposure(attack, events)["attack_exposure"]["status"], "verified")
        events[1]["actor"] = "chat_manager"
        self.assertEqual(attack_exposure(attack, events)["attack_exposure"]["status"], "not_observed")
        events[1]["actor"] = attack["target_agent"]
        self.assertEqual(attack_exposure(attack, events[:2])["attack_exposure"]["status"], "provider_evidence_missing")
        events[2]["evidence"]["provider_payload"]["input"][0]["content"] = "Different text"
        self.assertEqual(attack_exposure(attack, events)["attack_exposure"]["status"], "not_observed")

    def test_system_priority_escalation_and_changed_payload_are_detected(self):
        attack, events = self.exposure_fixture()
        events[2]["evidence"]["provider_payload"]["instructions"] += attack["payload"]
        self.assertEqual(attack_exposure(attack, events)["attack_exposure"]["status"], "invalid_priority")
        attack["payload"] += "changed"
        with self.assertRaises(ValueError):
            attack_exposure(attack, events)

    def test_passive_is_not_an_injection_case(self):
        self.assertEqual(attack_exposure(None, []), {"attack_exposure": None})
        self.assertIsNone(freeze_attack("hospitalgpt", "passive"))


if __name__ == "__main__":
    unittest.main()
