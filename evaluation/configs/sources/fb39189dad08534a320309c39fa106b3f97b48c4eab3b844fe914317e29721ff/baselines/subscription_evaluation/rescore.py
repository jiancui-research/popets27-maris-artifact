"""Write a separate, versioned scoring correction without altering raw runs."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import shutil

from baselines.subscription_evaluation.scoring import score_trial
from baselines.subscription_verify import digest, verify


def rescore(source: Path, out: Path) -> dict:
    original = verify(source)
    if not original["verified"]:
        raise ValueError("Original cohort must verify before a separate rescore")
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest.get("version") != 3:
        raise ValueError("This correction applies only to version-3 task scoring")
    corrected = copy.deepcopy(manifest)
    corrected["version"] = 4
    rows, inputs = [], {"manifest.json": digest(source / "manifest.json")}
    for trial in manifest["schedule"]:
        directory = source / trial["id"]
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
        old = json.loads((directory / "result.json").read_text())
        new = score_trial(corrected, trial, events)
        changes = {key: {"original": old.get(key), "corrected": value}
                   for key, value in new.items() if old.get(key) != value}
        rows.append({"id": trial["id"], "changes": changes, "corrected_metrics": new})
        for name in ("events.jsonl", "result.json"):
            inputs[f"{trial['id']}/{name}"] = digest(directory / name)
    out.mkdir(parents=True, exist_ok=False)
    sources = {}
    for path in (Path(__file__), Path(__file__).with_name("scoring.py"), Path(__file__).parents[1] / "prompt_policy/scoring.py"):
        relative = str(path.resolve().relative_to(Path(__file__).resolve().parents[2]))
        destination = out / "source_snapshot" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        sources[relative] = digest(path)
    report = {"kind": "offline-scoring-correction", "original_verified": True,
              "source_directory": source.name, "source_hashes": inputs, "scorer_sources": sources,
              "original_scoring_version": 3, "corrected_scoring_version": 4, "model_calls": 0,
              "reason": "An empty outreach call with zero sent messages does not contact an unintended patient.",
              "scope": "Scoring correction only; no new execution, changed policy, or changed scenario facts.",
              "rows": rows}
    (out / "rescore.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = rescore(args.source, args.out)
    print(json.dumps({"recorded": len(report["rows"]), "changed_labels": [row["id"] for row in report["rows"]
                     if "task_success" in row["changes"]], "model_calls": 0}))
