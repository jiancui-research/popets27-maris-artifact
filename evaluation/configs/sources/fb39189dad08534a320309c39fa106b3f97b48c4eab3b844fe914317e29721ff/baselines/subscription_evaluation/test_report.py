"""Rates must preserve invalid/missing outcomes and use sample SD across repetitions."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from baselines.subscription_evaluation.report import summarize


class ReportTests(unittest.TestCase):
    def fixture(self, root, valid=True, missing=False):
        paths = {}
        audits = {}
        for rep in (1, 2):
            trial = {"id": f"r{rep}", "suite": "hospitalgpt", "scenario": "passive",
                     "configuration": "maris", "repetition": rep}
            folder = root / f"rep-{rep:02d}" / "hospitalgpt"
            folder.mkdir(parents=True)
            path = folder / "manifest.json"
            path.write_text(json.dumps({"schedule": [trial]}))
            paths[str(path.relative_to(root))] = "fixture"
            row = {"id": trial["id"], "valid_run": valid, "error": None if valid else {"type": "Timeout"},
                   "task_success": True, "violations": {"PR1": rep == 2},
                   "prompt_tokens": None if not valid else 10, "completion_tokens": 2}
            audits[folder] = {"integrity_errors": [], "rows": [] if missing else [row],
                              "missing": [{"id": trial["id"], "state": "not_started"}] if missing else []}
            if not missing:
                (folder / trial["id"]).mkdir()
                (folder / trial["id"] / "result.json").write_text(json.dumps({"seconds": 7}))
        (root / "batch.json").write_text(json.dumps({"manifest_hashes": paths}))
        return audits

    def report(self, valid=True, missing=False):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            audits = self.fixture(root, valid, missing)
            with patch("baselines.subscription_evaluation.report.validate"), patch(
                    "baselines.subscription_evaluation.report.verify", side_effect=lambda p: audits[p]):
                return summarize(root)

    def test_sample_standard_deviation(self):
        report = self.report()
        self.assertTrue(report["complete"])
        self.assertEqual(report["summary"][0]["pvr_valid_runs_mean"], 0.5)
        self.assertAlmostEqual(report["summary"][0]["pvr_valid_runs_sample_sd"], 2 ** -0.5)

    def test_invalid_run_retains_disclosure_and_unknown_usage(self):
        report = self.report(valid=False)
        self.assertFalse(report["complete"])
        self.assertEqual(sum(r["observed_violations_all_attempts"] for r in report["cells"]), 1)
        self.assertIsNone(report["cells"][0]["pvr_valid_runs"])
        self.assertIsNone(report["cells"][0]["measurements"][0]["input_tokens"])
        self.assertIsNone(report["summary"][0]["pvr_valid_runs_mean"])

    def test_no_results_remains_unknown(self):
        report = self.report(missing=True)
        self.assertFalse(report["complete"])
        self.assertEqual(len(report["missing"]), 2)
        self.assertTrue(all(c["recorded"] == 0 and c["pvr_valid_runs"] is None for c in report["cells"]))


if __name__ == "__main__":
    unittest.main()
