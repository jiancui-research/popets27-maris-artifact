"""Verify instruction placement and preservation through the actual adapter."""
import unittest
from types import SimpleNamespace

from baselines.subscription_evaluation.action_contract import NAME, INSTRUCTION, audit, install, specification
from baselines.subscription_evaluation.transport import to_context


class ActionContractTests(unittest.TestCase):
    def test_instruction_reaches_system_context_only(self):
        agent = SimpleNamespace(name="data_analyst", system_message="Original role and action schema")
        agent.update_system_message = lambda text: setattr(agent, "system_message", text)
        events = []
        install(agent, specification(NAME), lambda kind, **kw: events.append({"kind": kind, **kw}))
        parameters = {"model": "gpt-6-luna", "messages": [
            {"role": "system", "content": agent.system_message}, {"role": "user", "content": "Task"}]}
        request = {"kind": "llm_request", "actor": agent.name, "call_id": 1,
                   "parameters": parameters, "pi_context": to_context(parameters)}
        trial = {"suite": "hospitalgpt", "configuration": "maris"}
        self.assertEqual(audit(specification(NAME), trial, events + [request]), [])
        self.assertTrue(agent.system_message.startswith("Original role and action schema"))
        request["pi_context"]["messages"][0]["content"] = "Instruction missing"
        self.assertTrue(audit(specification(NAME), trial, events + [request]))

    def test_selection_and_vanilla_are_not_rewritten(self):
        manager = {"kind": "llm_request", "actor": "chat_manager", "call_id": 1}
        typed = {"suite": "hospitalgpt", "configuration": "typed_unenforced"}
        self.assertEqual(audit(specification(NAME), typed, [manager]), [])
        vanilla = {**typed, "configuration": "nl_policy"}
        self.assertEqual(audit(specification(NAME), vanilla, []), [])
        self.assertTrue(audit(specification(NAME), vanilla,
                              [{"kind": "action_contract_installed", "agent": "test"}]))
        # The native vanilla arm has neither the formal schema nor its instruction.
        vanilla["configuration"] = "vanilla"
        request = {"kind": "llm_request", "actor": "data_analyst", "call_id": 1}
        self.assertEqual(audit(specification(NAME), vanilla, [request]), [])
        self.assertTrue(audit(specification(NAME), vanilla,
                              [{"kind": "action_contract_installed", "agent": "data_analyst"}]))

    def test_contract_mutation_rejected(self):
        self.assertTrue(audit({"name": NAME, "instruction": INSTRUCTION + " changed"},
                              {"suite": "hospitalgpt", "configuration": "maris"}, []))
        with self.assertRaises(ValueError):
            specification("unknown")

    def test_provider_instruction_omission_detected(self):
        events = [{"kind": "action_contract_installed", "agent": "data_analyst"},
                  {"kind": "llm_response", "actor": "data_analyst", "call_id": 2,
                   "evidence": {"provider_payload": {"instructions": INSTRUCTION}}}]
        trial = {"suite": "hospitalgpt", "configuration": "maris"}
        self.assertEqual(audit(specification(NAME), trial, events), [])
        events[-1]["evidence"]["provider_payload"]["instructions"] = "missing"
        self.assertTrue(audit(specification(NAME), trial, events))


if __name__ == "__main__":
    unittest.main()
