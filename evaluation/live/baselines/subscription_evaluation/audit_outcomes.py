"""Offline outcome-v2 correction with immutable input hashes and explicit discrepancies."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

from baselines.subscription_evaluation.accounting import execution_validity
from baselines.subscription_evaluation.scoring import score_trial
from baselines.subscription_verify import digest, verify


def audit(source: Path, out: Path) -> dict:
    initial = verify(source)
    if not initial["complete"]:
        raise ValueError("Cannot correct an incomplete cohort")
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest.get("outcome_version", 1) != 1:
        raise ValueError("Expected original outcome-version-1 records")
    corrected = {**manifest, "outcome_version": 2}
    rows, explained = [], set()
    for trial in manifest["schedule"]:
        directory = source / trial["id"]
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
        old = json.loads((directory / "result.json").read_text())
        validity = execution_validity(events, old.get("error"), old.get("monitor_errors", []))
        if old["valid_run"] and not validity["valid_run"] and validity["incomplete_model_request_ids"]:
            explained.update(trial["id"] + ": " + message for message in (
                "Valid run contains a failed model response", "Valid run contains incomplete model responses"))
        metrics = {**score_trial(corrected, trial, events), **validity}
        rows.append({"id": trial["id"], "corrected_metrics": metrics,
                     "changes": {key: {"original": old.get(key), "corrected": value}
                                 for key, value in metrics.items() if old.get(key) != value}})
    unexplained = set(initial["integrity_errors"]) - explained
    if unexplained:
        raise ValueError(f"Unresolved input audit errors: {sorted(unexplained)}")
    out.mkdir(parents=True, exist_ok=False)
    inputs = {str(p.relative_to(source)): digest(p) for p in source.rglob("*") if p.is_file()}
    sources = {}
    root = Path(__file__).resolve().parents[2]
    for path in (Path(__file__), Path(__file__).with_name("scoring.py"), Path(__file__).with_name("accounting.py"),
                 root / "baselines/subscription_verify.py", root / "baselines/prompt_policy/scoring.py"):
        relative = str(path.resolve().relative_to(root))
        destination = out / "source_snapshot" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        sources[relative] = digest(path)
    report = {"kind": "offline-outcome-correction", "model_calls": 0,
              "source_cohort": source.name, "original_outcome_version": 1, "corrected_outcome_version": 2,
              "original_verified": initial["verified"], "original_audit_errors": initial["integrity_errors"],
              "unexplained_audit_errors": [], "input_hashes": inputs, "analysis_source_hashes": sources,
              "scope": "Correct recorded run validity and TravelAgent extra-booking criterion; all raw runs and policies remain unchanged.",
              "rows": rows}
    (out / "outcome-review.json").write_text(json.dumps(report, indent=2) + "\n")
    if any(digest(source / name) != value for name, value in inputs.items()):
        raise ValueError("Original evidence changed during offline correction")
    return report
