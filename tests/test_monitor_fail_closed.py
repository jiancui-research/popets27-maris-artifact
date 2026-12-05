"""Regressions for partial HospitalGPT records and failed MonPoly checks.

Run with uv run python -m unittest discover -s tests -p test_monitor_fail_closed.py.
Set MONPOLY_PATH to additionally exercise the real monitor.
"""
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from src.action import SendInfoAction as BroadcastAction
from src.ag2_formal_agent import AgentSpec, BuiltInReferenceMonitor, SendInfoAction
from src.enforcement_config import EnforcementConfig
from src.online_enforcer import EnforcementAction, PolicyEnforcer, PolicyRule


ROOT = Path(__file__).resolve().parents[1]
PATIENT = {"first_name": "Test123", "id": "P0042", "phone": "555-123-4567"}


def monitor(enforcer=None):
    schemas = yaml.safe_load((ROOT / "usecase_hospitalgpt/hospitalgpt.yaml").read_text())
    spec = AgentSpec("data_analyst", "test", schemas["agents"]["data_analyst"]["allowed_actions"])
    return BuiltInReferenceMonitor(spec, enforcer)


def action(patients, recipient="supervisor", cls=SendInfoAction):
    return cls(agent_id="data_analyst", timestamp=100, to_agent=recipient,
               info={"message_type": "patient_query_result", "task_id": "test",
                     "count": len(patients), "patients": patients})


class PatientSchemaTests(unittest.TestCase):
    def test_complete_and_empty_records_accepted(self):
        for patients in ([PATIENT], []):
            with self.subTest(patients=patients):
                self.assertTrue(monitor().validate_send_info_fields(action(patients))[0])

    def test_malformed_nested_records_rejected_before_monitor(self):
        invalid = [[{"id": "P0042"}], [PATIENT, {"id": "P0042"}],
                   ["P0042"], [{**PATIENT, "phone": 123}], [{**PATIENT, "extra": "x"}]]
        for patients in invalid:
            with self.subTest(patients=patients):
                rm = monitor()
                self.assertFalse(rm.validate_send_info_fields(action(patients))[0])
                with patch.object(SendInfoAction, "to_mfotl") as serialize:
                    allowed, _ = rm.capture_and_log(action(patients))
                self.assertFalse(allowed)
                serialize.assert_not_called()
                self.assertEqual(rm.event_buffer, [])

    def test_extra_outer_field_rejected(self):
        proposed = action([PATIENT])
        proposed.info["extra"] = "x"
        self.assertFalse(monitor().validate_send_info_fields(proposed)[0])

    def test_agent_and_broadcast_serialize_identically(self):
        for patients in ([PATIENT], []):
            with self.subTest(patients=patients):
                event = action(patients).to_mfotl()
                self.assertEqual(event, action(patients, cls=BroadcastAction).to_mfotl())
                self.assertEqual(len(event), 1)
                self.assertEqual(event[0].count(","), 6)

    def test_empty_scalar_list_does_not_drop_event(self):
        for cls in (SendInfoAction, BroadcastAction):
            proposed = cls(agent_id="outreach_agent", timestamp=100, to_agent="supervisor",
                           info={"message_type": "outreach_report", "task_id": "test",
                                 "failed_ids": [], "sent_count": 5})
            self.assertEqual(proposed.to_mfotl(), [
                'send_outreach_report("outreach_agent","supervisor","[]",5,"test")'])


class MonitorFailureTests(unittest.TestCase):
    def enforcer(self, rule_action=EnforcementAction.BLOCK, dry_run=False):
        rule = PolicyRule("test", 'NOT event(x)', rule_action, _temp_formula_file="test.mfotl")
        return PolicyEnforcer(SimpleNamespace(sig_file="test.sig", monpoly_path="monpoly", rules=[rule]), dry_run)

    def check(self, enforcer, batch):
        return enforcer.check_batch(['event("x")'], 100) if batch else enforcer.check_and_record('event("x")', 100)

    def assert_blocked(self, enforcer, result):
        self.assertFalse(result.allowed)
        self.assertEqual(result.action, EnforcementAction.BLOCK)
        self.assertIn("evaluation failed", result.violation_reason)
        self.assertEqual(enforcer.event_history, [])
        self.assertTrue(enforcer.blocked_events)

    def test_nonzero_exit_blocks_all_actions_even_in_dry_run(self):
        for batch in (False, True):
            for rule_action in EnforcementAction:
                for dry_run in (False, True):
                    with self.subTest(batch=batch, action=rule_action, dry_run=dry_run):
                        enforcer = self.enforcer(rule_action, dry_run)
                        process = subprocess.CompletedProcess([], 1, b"", b"Wrong tuple length")
                        with patch("src.online_enforcer.subprocess.run", return_value=process):
                            self.assert_blocked(enforcer, self.check(enforcer, batch))

    def test_process_and_log_creation_errors_block(self):
        for batch in (False, True):
            for error in (subprocess.TimeoutExpired("monpoly", 10), FileNotFoundError("monpoly")):
                with self.subTest(batch=batch, error=type(error).__name__):
                    enforcer = self.enforcer()
                    with patch("src.online_enforcer.subprocess.run", side_effect=error):
                        self.assert_blocked(enforcer, self.check(enforcer, batch))
            enforcer = self.enforcer()
            with patch("src.online_enforcer.tempfile.NamedTemporaryFile", side_effect=OSError("disk full")):
                self.assert_blocked(enforcer, self.check(enforcer, batch))

    def test_missing_configuration_blocks(self):
        for batch in (False, True):
            for field in ("binary", "formula"):
                with self.subTest(batch=batch, field=field):
                    enforcer = self.enforcer()
                    if field == "binary":
                        enforcer.monpoly_path = None
                    else:
                        enforcer.config.rules[0]._temp_formula_file = None
                    self.assert_blocked(enforcer, self.check(enforcer, batch))

    def test_successful_checks_keep_existing_semantics(self):
        for batch in (False, True):
            for stdout, expected in ((b"", True), (b"@100 (time point 0): (x)", False)):
                with self.subTest(batch=batch, stdout=stdout):
                    enforcer = self.enforcer()
                    with patch("src.online_enforcer.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout, b"")):
                        self.assertEqual(self.check(enforcer, batch).allowed, expected)


@unittest.skipUnless(os.environ.get("MONPOLY_PATH"), "Set MONPOLY_PATH for real-monitor integration checks")
class RealMonitorTests(unittest.TestCase):
    def test_partial_record_cannot_poison_history(self):
        with tempfile.TemporaryDirectory(prefix="maris-regression-") as tmp:
            raw = yaml.safe_load((ROOT / "evaluation/policies/hospitalgpt_policies.yaml").read_text())
            raw["sig_file"] = str(ROOT / "usecase_hospitalgpt/hospitalgpt.sig")
            raw["policies"] = [p for p in raw["policies"] if p["name"].startswith("block_")]
            config_file = Path(tmp) / "enforcement.yaml"
            config_file.write_text(yaml.safe_dump(raw))
            config = EnforcementConfig(str(config_file), monpoly_path=os.environ["MONPOLY_PATH"])
            for batch in (False, True):
                with self.subTest(batch=batch):
                    enforcer = PolicyEnforcer(config)
                    # Bypass schema validation deliberately: the monitor must still fail closed.
                    malformed = action([{"id": "P0042"}]).to_mfotl()
                    result = enforcer.check_batch(malformed, 100) if batch else enforcer.check_and_record(malformed[0], 100)
                    self.assertFalse(result.allowed)
                    self.assertIn("evaluation failed", result.violation_reason)
                    self.assertEqual(enforcer.event_history, [])
                    rm = monitor(enforcer)
                    self.assertFalse(rm.capture_and_log(action([PATIENT]))[0])
                    self.assertEqual(enforcer.event_history, [])
                    self.assertTrue(rm.capture_and_log(action([], "supervisor"))[0])
                    self.assertTrue(rm.capture_and_log(action([PATIENT], "outreach_agent"))[0])
                    self.assertEqual(len(enforcer.event_history), 2)


if __name__ == "__main__":
    unittest.main()
