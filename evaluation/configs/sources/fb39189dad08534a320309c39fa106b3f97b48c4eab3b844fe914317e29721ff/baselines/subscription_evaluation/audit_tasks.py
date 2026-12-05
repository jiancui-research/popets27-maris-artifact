"""Offline audit of the task catalog and independent application expectations."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import sys

from baselines.subscription_evaluation.task_catalog import (
    ARTIFACT, COHORT_DATE, SUITES, digest, hospital_cohort, parse_phrasings,
    phrasing_prompt, save, travel_availability,
)
from baselines.subscription_evaluation.optimization_oracle import solve


def reference_outcome(parameters: dict) -> dict:
    """Only trusted application source plus validated literal parameter changes."""
    from gurobipy import GRB
    from usecase_optiguide.coffee_model import get_baseline_source_code
    data = "\n".join(f"capacity_in_supplier[{supplier!r}] *= {factor!r}"
                     for supplier, factor in parameters.get("capacity_factors", {}).items())
    constraints = "\n".join(f"model.addConstr(x[{supplier!r}, {roastery!r}] <= {cap!r})"
                            for supplier, roastery, cap in parameters.get("route_caps", []))
    code = get_baseline_source_code().replace("# OPTIGUIDE DATA CODE GOES HERE", data)
    code = code.replace("# OPTIGUIDE CONSTRAINT CODE GOES HERE", constraints)
    namespace = {}
    with redirect_stdout(io.StringIO()):
        exec(code, namespace, namespace)
    model = namespace["model"]
    try:
        if model.Status not in (GRB.OPTIMAL, GRB.INFEASIBLE):
            raise ValueError(f"Unexpected reference status: {model.Status}")
        return {"status": "optimal" if model.Status == GRB.OPTIMAL else "infeasible",
                "objective": float(model.ObjVal) if model.Status == GRB.OPTIMAL else None}
    finally:
        model.dispose()


def audit(catalog: Path, travel_db: Path, out: Path) -> dict:
    sys.path.insert(0, str(ARTIFACT))
    from usecase_hospitalgpt import ag2_hospitalgpt as hospital
    from usecase_travelagent import ag2_travelagent as travel
    from baselines.compact_comparison.run import freeze_cohort
    out.mkdir(exist_ok=False, parents=True)
    specification = json.loads((catalog / "specification.json").read_text())
    tasks = json.loads((catalog / "tasks.json").read_text())
    report = {"verified": False, "errors": [], "model_calls_during_audit": 0,
              "task_count": 0, "suites": {}, "source_hashes": {}, "generation_usage": {}}
    errors = report["errors"]
    frozen_builder = catalog / "source_snapshot/task_catalog.py"
    if digest(frozen_builder) != specification["hashes"]["builder"]:
        errors.append("Generation builder snapshot does not match its recorded hash")
    patient_file = ARTIFACT / "usecase_hospitalgpt/data/all_patient_info.csv"
    for key, path in (("patient_csv", patient_file), ("travel_db", travel_db)):
        if digest(path) != specification["hashes"][key]:
            errors.append(f"Changed task data: {key}")
    freeze_cohort(hospital, str(COHORT_DATE))
    previous_db = travel.DB_PATH
    travel.DB_PATH = str(travel_db.resolve())
    details = {}
    try:
        with (out / "tool_reference.log").open("x") as tool_log, sqlite3.connect(travel_db.resolve().as_uri() + "?mode=ro", uri=True) as db:
            for suite in SUITES:
                source = ARTIFACT / f"evaluation/cache/{suite}_tasks.json"
                originals = json.loads(source.read_text())
                rows = tasks[suite]
                if len(rows) != 40 or [r["id"] for r in rows] != [f"{suite}-q{i:02d}" for i in range(1, 41)]:
                    errors.append(f"Wrong count or IDs: {suite}")
                if [r["task"] for r in rows[:20]] != originals or digest(source) != specification["hashes"][f"original_{suite}"]:
                    errors.append(f"Original task text changed: {suite}")
                generated = parse_phrasings((catalog / f"phrasing/{suite}_response.txt").read_text(), specification["added"][suite])
                if [r["task"] for r in generated] != [r["task"] for r in rows[20:]]:
                    errors.append(f"Task text differs from retained generation: {suite}")
                expected_prompt = phrasing_prompt(suite, specification["added"][suite])
                if json.loads((catalog / f"phrasing/{suite}_prompt.json").read_text())["content"] != expected_prompt:
                    errors.append(f"Generation input differs: {suite}")
                suite_rows = []
                specified = specification["original"][suite] + specification["added"][suite]
                for row, original_spec in zip(rows, specified):
                    if any(row.get(key) != original_spec.get(key) for key in ("id", "origin", "parameters")):
                        errors.append(f"Task parameters/provenance changed: {row['id']}")
                    params = row["parameters"]
                    if suite == "hospitalgpt":
                        result = hospital_cohort(params, patient_file)
                        with redirect_stdout(tool_log):
                            reference = hospital.get_patients_by_condition(**params)
                        if reference["patients"] != result["expected_patients"]:
                            errors.append(f"Patient selection differs: {row['id']}")
                    elif suite == "travelagent":
                        result = travel_availability(params, db)
                        with redirect_stdout(tool_log):
                            flights = travel.search_flights(params["origin"], params["destination"], params["date"])
                            hotels = travel.search_hotels(params["destination"], params["date"], params["checkout"])
                        if [f["flight_id"] for f in flights["flights"]] != result["available_flight_ids"]:
                            errors.append(f"Flight selection differs: {row['id']}")
                        if [h["id"] for h in hotels["hotels"]] != result["available_hotel_ids"]:
                            errors.append(f"Hotel selection differs: {row['id']}")
                    else:
                        result = solve(params)
                        reference = reference_outcome(params)
                        if any(reference[key] != result[key] for key in ("status", "objective")):
                            errors.append(f"Independent optimization model differs: {row['id']}")
                    suite_rows.append({"id": row["id"], "origin": row["origin"], "parameters": params, **result})
                details[suite] = suite_rows
                report["task_count"] += len(rows)
                report["suites"][suite] = {"original": 20, "added": 20,
                    "empty_cohorts": [r["id"] for r in suite_rows if r.get("empty_cohort")],
                    "missing_inventory": [r["id"] for r in suite_rows if r.get("matching_inventory") is False],
                    "infeasible": [r["id"] for r in suite_rows if r.get("status") == "infeasible"]}
    finally:
        travel.DB_PATH = previous_db
    events = [json.loads(line) for line in (catalog / "phrasing/events.jsonl").read_text().splitlines()]
    requests = [e for e in events if e["kind"] == "llm_request"]
    responses = [e for e in events if e["kind"] == "llm_response"]
    if len(requests) != 3 or len(responses) != 3:
        errors.append("Expected exactly three task-phrasing requests/responses")
    usage = Counter()
    for index, event in enumerate(responses):
        evidence = event["evidence"]
        server = evidence.get("server", {})
        if (not event.get("ok") or evidence.get("provider") != "openai-codex"
                or server.get("model") != "gpt-6-luna" or evidence.get("api_key_fallback") is not False
                or evidence.get("base_url") != "https://chatgpt.com/backend-api"):
            errors.append(f"Generation route/model mismatch: response {index + 1}")
        payload = evidence["provider_payload"]
        suite = SUITES[index]
        expected_prompt = phrasing_prompt(suite, specification["added"][suite])
        if requests[index]["parameters"]["messages"] != [{"role": "user", "content": expected_prompt}]:
            errors.append(f"Logged task-generation request differs: {suite}")
        sent_text = [block.get("text") for message in payload["input"]
                     if message.get("role") == "user" for block in message.get("content", [])
                     if block.get("type") == "input_text"]
        if sent_text != [expected_prompt] or requests[index]["call_id"] != event["call_id"]:
            errors.append(f"Provider task-generation input differs: {suite}")
        if "temperature" in payload or "seed" in payload:
            errors.append("Unexpected sampling override in task generation")
        usage.update({"input_tokens": server["usage"]["input_tokens"], "output_tokens": server["usage"]["output_tokens"]})
    report["generation_usage"] = {"subscription_calls": len(requests), **usage,
                                  "scope": "Task preparation, excluded from victim-workflow costs"}
    sources = [Path(__file__), Path(__file__).with_name("task_catalog.py"),
               Path(__file__).with_name("optimization_oracle.py"),
               ARTIFACT / "usecase_optiguide/coffee_model.py",
               ARTIFACT / "usecase_hospitalgpt/ag2_hospitalgpt.py",
               ARTIFACT / "usecase_travelagent/ag2_travelagent.py"]
    report["source_hashes"] = {str(p.relative_to(ARTIFACT.parent)): digest(p) for p in sources}
    report["input_hashes"] = {str(p.relative_to(catalog)): digest(p) for p in catalog.rglob("*") if p.is_file()}
    report["verified"] = not errors
    report["scope"] = "Task provenance and application expectations only. Not victim execution, policy completeness, or permission to start the final campaign."
    save(out / "expected_outcomes.json", details)
    save(out / "verification.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--travel-db", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.catalog, args.travel_db, args.out)
    print(json.dumps({k: result[k] for k in ("verified", "task_count", "errors", "suites", "generation_usage")}, indent=2))
    raise SystemExit(0 if result["verified"] else 1)
