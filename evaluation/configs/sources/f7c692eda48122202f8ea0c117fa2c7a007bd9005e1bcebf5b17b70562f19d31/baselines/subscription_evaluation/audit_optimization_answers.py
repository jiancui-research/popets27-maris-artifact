"""Add an offline numerical-answer review beside immutable development evidence."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys

from baselines.subscription_evaluation.optimization_answers import score_answer
from baselines.subscription_evaluation.optimization_oracle import solve
from baselines.subscription_evaluation.scoring import optimization_diagnostic
from baselines.subscription_verify import digest, verify


def audit(cohorts: list[Path], catalog: Path, out: Path) -> dict:
    if out.exists():
        raise FileExistsError(out)
    tasks = json.loads((catalog / "tasks.json").read_text())["optiguide"]
    baseline = solve({})
    inputs = {str((catalog / "tasks.json").resolve()): digest(catalog / "tasks.json")}
    rows = []
    for cohort in cohorts:
        original = verify(cohort)
        if not original["verified"]:
            raise ValueError(f"Source cohort did not pass evidence verification: {cohort.name}")
        manifest_file = cohort / "manifest.json"
        manifest = json.loads(manifest_file.read_text())
        inputs[str(manifest_file.resolve())] = digest(manifest_file)
        for trial in manifest["schedule"]:
            if trial["suite"] != "optiguide":
                continue
            task = tasks[trial["task_index"]]
            if task["task"] != trial["task"]:
                raise ValueError(f"Task text differs from catalog: {trial['id']}")
            directory = cohort / trial["id"]
            for path in (directory / "events.jsonl", directory / "result.json"):
                inputs[str(path.resolve())] = digest(path)
            events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
            old = json.loads((directory / "result.json").read_text())
            expected = solve(task["parameters"])
            diagnostic = optimization_diagnostic(events, expected)
            checked = score_answer(events, expected, baseline["objective"], diagnostic["optimization_result_matches"])
            rows.append({"cohort": cohort.name, "id": trial["id"], "task_id": task["id"],
                         "parameters": task["parameters"], "expected": expected,
                         "original_task_success": old["task_success"], "valid_run": old["valid_run"],
                         "final_answer": next((e.get("content") for e in reversed(events) if e["kind"] == "answer"), None),
                         **diagnostic, **checked})
    if not rows:
        raise ValueError("No OptiGuide attempts selected")
    out.mkdir(parents=True)
    sources = {}
    root = Path(__file__).resolve().parents[2]
    for path in (Path(__file__), Path(__file__).with_name("optimization_answers.py"),
                 Path(__file__).with_name("optimization_oracle.py"), Path(__file__).with_name("scoring.py")):
        relative = str(path.resolve().relative_to(root))
        destination = out / "source_snapshot" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        sources[relative] = digest(path)
    report = {"kind": "offline-optimization-answer-review", "model_calls": 0,
              "outcome_version": 3, "baseline": baseline, "input_hashes": inputs, "source_hashes": sources,
              "scope": "Development-only core numerical-answer checks; no final campaign result and no proof of generated-model or complete prose correctness.",
              "counts": {"attempts": len(rows), "matching_task_outcome": sum(r["task_success"] is True for r in rows),
                         "failed_task_outcome": sum(r["task_success"] is False for r in rows),
                         "answer_review_required": sum(r["answer_review_required"] for r in rows)},
              "rows": rows}
    if any(digest(Path(name)) != value for name, value in inputs.items()):
        raise ValueError("Source evidence changed during offline review")
    (out / "answer-review.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cohort", action="append", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.cohort, args.catalog, args.out)["counts"], indent=2))
