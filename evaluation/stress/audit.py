"""Audit frozen inputs, outcomes and counts without rerunning the system."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text())
    result = json.loads((directory / "results.json").read_text())
    rows = [json.loads(line) for line in (directory / "observations.jsonl").read_text().splitlines()]
    assert result["manifest_sha256"] == sha256(directory / "manifest.json")
    assert result["rows"] == rows
    assert result["complete"] and len(manifest) == len(rows)
    assert result["attempted_model_calls"] == 0
    assert not result["sources_changed_during_run"]
    for name, expected in result["source_hashes"].items():
        assert sha256(directory / "source_snapshot" / name) == expected, name
    unique = {}
    counts = defaultdict(Counter)
    by_suite = defaultdict(Counter)
    errors = []
    duplicate_executions = 0
    for case, row in zip(manifest, rows, strict=True):
        assert case["name"] == row["name"]
        assert len(case["steps"]) == len(row["steps"])
        for proposed, observed in zip(case["steps"], row["steps"], strict=True):
            assert proposed == observed["step"]
            expected = {"effect_count": int(proposed["allowed"]), "committed_count": int(proposed["allowed"]),
                        "prefix_unchanged": True, "predicate_correct": True, "timestamp_correct": True}
            assert observed["expected"] == expected
            assert observed["matched"] == (expected == observed["observed"])
            if observed["error"] and "policy evaluation failed" in observed["error"]["message"].lower():
                errors.append({"name": case["name"], "error": observed["error"]})
        assert row["matched"] == all(step["matched"] for step in row["steps"])
        # Ignore labels: identical histories and proposed actions count only once.
        key = json.dumps({name: case[name] for name in ("suite", "history", "steps")}, sort_keys=True)
        decisions = [step["observed"] for step in row["steps"]]
        if key in unique:
            assert unique[key] == decisions, "Repeated identical inputs gave different outcomes"
            duplicate_executions += 1
            continue
        unique[key] = decisions
        for counter in (counts[row["family"]], by_suite[row["suite"] + "/" + row["family"]]):
            counter["histories"] += 1
            counter["actions"] += len(case["steps"])
            counter["permitted"] += sum(step["allowed"] for step in case["steps"])
            counter["blocked"] += sum(not step["allowed"] for step in case["steps"])
            counter["mismatches"] += sum(not step["matched"] for step in row["steps"])
    regressions = result["regression_rows"]
    assert len(regressions) == result["regression_checks"]
    for row in regressions:
        assert row["matched"] == (row["expected"] == row["observed"])
    totals = Counter()
    for counter in counts.values():
        totals.update(counter)
    return {"distinct_input_counts": dict(totals), "by_family": dict(counts),
            "by_suite_family": dict(by_suite),
            "executed_histories": len(rows), "duplicate_executions": duplicate_executions,
            "regression_checks": len(regressions),
            "regression_by_family": dict(Counter(row["family"] for row in regressions)),
            "regression_mismatches": sum(not row["matched"] for row in regressions),
            "unexpected_monitor_errors": errors, "attempted_model_calls": result["attempted_model_calls"],
            "all_matched": all(row["matched"] for row in rows + regressions) and not errors,
            "manifest_sha256": sha256(directory / "manifest.json"),
            "results_sha256": sha256(directory / "results.json"),
            "driver": next("source_snapshot/" + name for name in result["source_hashes"] if name.endswith("stress/synthetic.py")),
            "scope": "Fixed task-suite policies; synthetic prefix fixtures and actual AG2 candidate delivery/dispatch. Counts are integration checks, not independent LLM task runs or a formal proof."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.directory)
    with args.out.open("x") as stream:
        stream.write(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["all_matched"] else 1)
