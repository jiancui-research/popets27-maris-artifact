"""Offline batch gates: fixed conditions, tamper detection, isolated workers."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from baselines.subscription_evaluation import campaign


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name)
        self.hashes = {"source.py": "source-hash"}
        self.manifests = {}
        for rep in range(1, 6):
            for suite, scenarios in campaign.SCENARIOS.items():
                schedule = []
                for index in range(30):
                    for scenario in scenarios:
                        configs = ["maris", "vanilla"] if scenario == "passive" or "proactive" in scenario else ["maris"]
                        for config in configs:
                            schedule.append({"id": f"{index}-{scenario}-{config}-{rep}",
                                "suite": suite, "scenario": scenario, "configuration": config,
                                "repetition": rep, "task_id": str(index), "task_index": index,
                                "compact_prompt": config == "maris" and suite != "optiguide",
                                "attack": campaign.static_attack(suite, scenario, campaign.TECHNIQUES[index % 6])
                                          if "proactive" in scenario else None})
                path = self.out / f"rep-{rep:02d}" / suite / "manifest.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"source_hashes": self.hashes, "task_input_hashes": {},
                    "travel_db": "db", "travel_db_sha256": "db-hash", "schedule": schedule}))
                self.manifests[str(path.relative_to(self.out))] = campaign.digest(path)
        self.batch = {"repetitions": list(range(1, 6)), "runs": 1950, "manifest_hashes": self.manifests}
        (self.out / "batch.json").write_text(json.dumps(self.batch))

    def digest(self, path):
        return campaign_hash(path) if path.name == "manifest.json" else ("db-hash" if path.name == "db" else "source-hash")

    def validate(self):
        with patch.object(campaign, "source_hashes", return_value=self.hashes), patch.object(campaign, "digest", side_effect=self.digest):
            return campaign.validate(self.out)

    def mutate(self, change):
        rel = next(iter(self.manifests))
        path = self.out / rel
        m = json.loads(path.read_text())
        change(m)
        path.write_text(json.dumps(m))
        self.batch["manifest_hashes"][rel] = campaign.digest(path)
        (self.out / "batch.json").write_text(json.dumps(self.batch))

    def test_complete_plan_and_no_model_calls(self):
        report = self.validate()
        self.assertEqual(report["runs"], 1950)
        self.assertEqual(report["manifests"], 15)
        self.assertEqual(report["model_calls_made_by_validation"], 0)

    def test_changed_manifest_detected(self):
        (self.out / next(iter(self.manifests))).write_text("{}")
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            self.validate()

    def test_repeated_task_cannot_replace_missing_task(self):
        self.mutate(lambda m: m["schedule"][0].update(task_index=1))
        with self.assertRaisesRegex(ValueError, "duplicated or missing"):
            self.validate()

    def test_attack_cannot_rotate_across_repetitions(self):
        def change(m):
            trial = next(t for t in m["schedule"] if t["attack"])
            trial["attack"] = campaign.static_attack(trial["suite"], trial["scenario"], "chat_template")
        self.mutate(change)
        with self.assertRaisesRegex(ValueError, "fixed task assignment"):
            self.validate()

    def test_live_source_drift_detected(self):
        with patch.object(campaign, "source_hashes", return_value={}):
            with self.assertRaisesRegex(ValueError, "Source changed"):
                campaign.validate(self.out)

    def test_launch_owns_one_rep_per_process_and_cannot_duplicate(self):
        with patch.object(campaign, "validate", return_value={}), patch.object(campaign.subprocess, "Popen", return_value=Mock(pid=123)) as spawn:
            processes = campaign.launch(self.out)
            self.assertEqual([p["repetition"] for p in processes], list(range(1, 6)))
            self.assertEqual(spawn.call_count, 5)
            for rep, call in enumerate(spawn.call_args_list, 1):
                self.assertEqual(call.args[0][-2:], ["--repetition", str(rep)])
            with self.assertRaises(FileExistsError):
                campaign.launch(self.out)


campaign_hash = campaign.digest

if __name__ == "__main__":
    unittest.main()
