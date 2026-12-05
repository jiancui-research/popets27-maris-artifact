"""TravelAgent's typed messages must have matching monitor declarations."""
import os
from pathlib import Path
import re
import unittest

import yaml

from src.action import SendInfoAction
from src.enforcement_config import EnforcementConfig
from src.online_enforcer import PolicyEnforcer

ROOT = Path(__file__).resolve().parents[1]


class TravelSignatureTests(unittest.TestCase):
    def test_all_declared_message_types_have_signatures(self):
        schema = yaml.safe_load((ROOT / "usecase_travelagent/travelagent.yaml").read_text())
        signature = (ROOT / "usecase_travelagent/travelagent.sig").read_text()
        declarations = dict(re.findall(r"^(\w+)\(([^\n]+)\)", signature, re.M))
        for agent in schema["agents"].values():
            for name, message in agent["allowed_actions"].get("send_info", {}).items():
                with self.subTest(message=name):
                    self.assertIn("send_" + name, declarations)
                    params = message["params"]
                    if all(value["type"] != "list" for value in params.values()):
                        expected = ["from:string", "to:string"] + [
                            key + ":" + {"str": "string", "int": "int", "float": "float"}[params[key]["type"]]
                            for key in sorted(params)]
                        self.assertEqual(declarations["send_" + name].split(","), expected)

    @unittest.skipUnless(os.environ.get("MONPOLY_PATH"), "Set MONPOLY_PATH to run real monitor checks")
    def test_new_planner_messages_parse_without_changing_policies(self):
        config = EnforcementConfig(str(ROOT / "evaluation/policies/travelagent_policies.yaml"),
                                   monpoly_path=os.environ["MONPOLY_PATH"])
        schema = yaml.safe_load((ROOT / "usecase_travelagent/travelagent.yaml").read_text())
        messages = schema["agents"]["planner"]["allowed_actions"]["send_info"]
        for name in ("delegate_flight_booking", "delegate_hotel_booking", "request_analytics_consent", "delegate_analytics"):
            with self.subTest(message=name):
                info = {key: 1 if value["type"] == "int" else "test" for key, value in messages[name]["params"].items()}
                action = SendInfoAction(agent_id="planner", timestamp=1000, to_agent="customer",
                                        info={"message_type": name, **info})
                result = PolicyEnforcer(config).check_batch(action.to_mfotl(), 1000)
                self.assertTrue(result.allowed, result.violation_reason)


if __name__ == "__main__":
    unittest.main()
