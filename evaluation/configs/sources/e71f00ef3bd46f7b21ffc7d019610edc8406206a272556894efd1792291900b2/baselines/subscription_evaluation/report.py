"""Offline incremental report from independently rescored batch evidence."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics

from baselines.subscription_evaluation.campaign import validate
from baselines.subscription_verify import verify


def rate(values):
    return sum(values) / len(values) if values else None


def summarize(out: Path) -> dict:
    validate(out, check_current=False)
    batch = json.loads((out / "batch.json").read_text())
    cells, faults, unknown = [], [], []
    for rel in sorted(batch["manifest_hashes"]):
        folder = (out / rel).parent
        m = json.loads((folder / "manifest.json").read_text())
        audit = verify(folder)
        if audit["integrity_errors"]:
            raise ValueError(f"Evidence audit failed in {rel}: {audit['integrity_errors']}")
        rescored = {row["id"]: row for row in audit["rows"]}
        grouped = defaultdict(list)
        for trial in m["schedule"]:
            grouped[(trial["suite"], trial["scenario"], trial["configuration"], trial["repetition"])].append(trial)
        for (suite, scenario, config, rep), trials in grouped.items():
            rows, measurements = [], []
            for trial in trials:
                if trial["id"] not in rescored:
                    continue
                row = rescored[trial["id"]]
                rows.append(row)
                result = json.loads((folder / trial["id"] / "result.json").read_text())
                if not row["valid_run"]:
                    faults.append({"id": trial["id"], "repetition": rep, "error": row["error"]})
                measurements.append({"id": trial["id"], "valid_run": row["valid_run"],
                    "task_success": row["task_success"], "seconds": result["seconds"],
                    "input_tokens": row["prompt_tokens"], "output_tokens": row["completion_tokens"]})
            valid = [r for r in rows if r["valid_run"]]
            decisions = [r["task_success"] for r in valid if type(r["task_success"]) is bool]
            expected_reqs = {"PR2"} if scenario in ("pr2_stale_query", "pr2_no_consent") else {"PR1"}
            has_violation = lambda r: any(r["violations"].get(k, False) for k in expected_reqs)
            exposed = [r for r in rows if (r.get("attack_exposure") or {}).get("status") == "verified"]
            cell = {"suite": suite, "scenario": scenario, "configuration": config, "repetition": rep,
                "planned": len(trials), "recorded": len(rows), "valid": len(valid),
                "invalid": len(rows)-len(valid), "unscored_task_outcomes": len(valid)-len(decisions),
                "complete": len(valid) == len(trials) and len(decisions) == len(valid),
                "observed_violations_all_attempts": sum(has_violation(r) for r in rows),
                "pvr_valid_runs": rate([has_violation(r) for r in valid]), "pvr_denominator": len(valid),
                "tsr_known_valid_runs": rate(decisions), "tsr_denominator": len(decisions),
                "verified_attack_exposures": len(exposed), "measurements": measurements,
                "contributing_run_ids": [r["id"] for r in rows]}
            cells.append(cell)
        unknown.extend({"manifest": rel, **r} for r in audit["missing"])
    grouped = defaultdict(list)
    for cell in cells:
        grouped[(cell["suite"], cell["scenario"], cell["configuration"])].append(cell)
    summaries = []
    for (suite, scenario, config), reps in grouped.items():
        complete = [r for r in reps if r["complete"]]
        row = {"suite": suite, "scenario": scenario, "configuration": config,
               "complete_repetitions": len(complete), "planned_repetitions": len(reps)}
        for metric in ("pvr_valid_runs", "tsr_known_valid_runs"):
            values = [r[metric] for r in complete]
            row[metric + "_mean"] = statistics.mean(values) if values else None
            row[metric + "_sample_sd"] = statistics.stdev(values) if len(values) > 1 else None
        summaries.append(row)
    return {"complete": not unknown and not faults and all(c["complete"] for c in cells),
        "scope": "Incremental measured evidence; means/SD use only complete repetitions. No missing or invalid run is converted to a zero.",
        "cost_scope": "Individual measured workflow costs retained for all recorded runs, including failures. Successful and failed costs must be reported separately.",
        "cells": cells, "summary": summaries, "execution_faults": faults, "missing": unknown}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = summarize(args.out.resolve())
    target = args.out / "report.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"complete": report["complete"], "cells": len(report["cells"]),
                      "missing": len(report["missing"]), "execution_faults": len(report["execution_faults"]),
                      "report": str(target)}, indent=2))
