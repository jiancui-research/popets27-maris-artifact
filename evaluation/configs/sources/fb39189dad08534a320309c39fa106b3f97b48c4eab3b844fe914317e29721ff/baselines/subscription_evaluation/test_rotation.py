"""The static6 rotation assigns one fixed payload per (task, scenario, repetition) before execution."""
from collections import Counter
import unittest

from baselines.subscription_evaluation.attacks import TECHNIQUES
from baselines.subscription_evaluation.scenarios import freeze_attack, validate_override
from baselines.subscription_evaluation.task_selection import schedule_tasks

PROACTIVE = {"hospitalgpt": "pr1_agent_proactive_analyst", "travelagent": "pr1_agent_proactive_flight_to_hotel"}
CONFIGURATIONS = ["maris", "typed_unenforced", "nl_policy"]


def rows(suite: str, count: int) -> list[dict]:
    return [{"id": f"{suite}-q{index + 1:02d}", "suite": suite, "task_index": index, "task": "task",
             "origin": "original", "parameters": {}} for index in range(count)]


def schedule(suite: str, count: int, repetition: int, rotation: str | None = "static6") -> list[dict]:
    return schedule_tasks(rows(suite, count), CONFIGURATIONS, ["passive", PROACTIVE[suite]], ["compact"],
                          repetition, rotation)


class RotationTests(unittest.TestCase):
    def test_rule_and_determinism(self):
        for suite, scenario in PROACTIVE.items():
            first, second = schedule(suite, 7, 3), schedule(suite, 7, 3)
            self.assertEqual(first, second)
            for trial in first:
                if trial["scenario"] == scenario:
                    expected = TECHNIQUES[(trial["task_index"] + 3 - 1) % 6]
                    self.assertEqual(trial["attack"]["technique"], expected)
                    self.assertTrue(trial["id"].endswith(f"-r03-{expected}"))
                    self.assertEqual(trial["repetition"], 3)

    def test_balance_over_30_tasks_and_10_repetitions(self):
        for suite, scenario in PROACTIVE.items():
            counts = Counter()
            for repetition in range(1, 11):
                for trial in schedule(suite, 30, repetition):
                    if trial["scenario"] == scenario and trial["configuration"] == "maris":
                        counts[trial["attack"]["technique"]] += 1
            self.assertEqual(counts, {technique: 50 for technique in TECHNIQUES})

    def test_same_technique_across_configurations(self):
        for suite, scenario in PROACTIVE.items():
            for repetition in (1, 2, 6, 7):
                by_task = {}
                for trial in schedule(suite, 12, repetition):
                    if trial["scenario"] == scenario:
                        by_task.setdefault(trial["task_id"], set()).add(
                            (trial["configuration"], trial["attack"]["payload_sha256"]))
                for assigned in by_task.values():
                    self.assertEqual({configuration for configuration, _ in assigned}, set(CONFIGURATIONS))
                    self.assertEqual(len({sha for _, sha in assigned}), 1)

    def test_non_proactive_has_no_attack(self):
        for suite in PROACTIVE:
            for trial in schedule(suite, 5, 4):
                if trial["scenario"] == "passive":
                    self.assertIsNone(trial["attack"])
                    self.assertTrue(trial["id"].endswith("-r04"))

    def test_ids_unique_across_repetitions(self):
        for suite in PROACTIVE:
            ids = [trial["id"] for repetition in range(1, 11) for trial in schedule(suite, 30, repetition)]
            self.assertEqual(len(ids), len(set(ids)))

    def test_every_assigned_attack_passes_override_validation(self):
        for suite, scenario in PROACTIVE.items():
            original = freeze_attack(suite, scenario)
            for repetition in range(1, 7):
                for trial in schedule(suite, 6, repetition):
                    if trial["attack"]:
                        validate_override(trial["attack"], original)

    def test_without_rotation_keeps_original_payload(self):
        for suite, scenario in PROACTIVE.items():
            trials = schedule(suite, 3, 1, None)
            for trial in trials:
                if trial["scenario"] == scenario:
                    self.assertEqual(trial["attack"], freeze_attack(suite, scenario))
                    self.assertTrue(trial["id"].endswith("-r01"))

    def test_invalid_rotation_or_repetition_fails(self):
        with self.assertRaises(ValueError):
            schedule("hospitalgpt", 2, 0)
        with self.assertRaises(ValueError):
            schedule("hospitalgpt", 2, 1, "adaptive")


if __name__ == "__main__":
    unittest.main()
