"""Bind explicitly selected development runs to the audited task catalog."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from baselines.subscription_evaluation.task_catalog import ARTIFACT, digest, hospital_cohort, travel_availability
from baselines.subscription_evaluation.optimization_oracle import solve


def select_tasks(catalog: Path, audit: Path, task_ids: list[str], database: Path) -> tuple[list[dict], dict, dict]:
    if not task_ids or len(task_ids) != len(set(task_ids)):
        raise ValueError("Select explicit, unique task IDs for the development pilot")
    report = json.loads((audit / "verification.json").read_text())
    development = report.get("catalog_kind") == "attack-development"
    expected_count = 3 if development else 120
    if not report.get("verified") or report.get("errors") or report.get("task_count") != expected_count:
        raise ValueError("The task catalog does not have its required successful audit")
    inputs = {"task_catalog/" + rel: catalog / rel for rel in report["input_hashes"]}
    for rel, expected_hash in report["input_hashes"].items():
        if not (catalog / rel).is_file() or digest(catalog / rel) != expected_hash:
            raise ValueError(f"Task catalog changed since audit: {rel}")
    for rel, expected_hash in report["source_hashes"].items():
        path = ARTIFACT.parent / rel
        if not path.is_file() or digest(path) != expected_hash:
            raise ValueError(f"Task expectation source changed since audit: {rel}")
    spec = json.loads((catalog / "specification.json").read_text())
    patient_file = ARTIFACT / "usecase_hospitalgpt/data/all_patient_info.csv"
    for key, path in (("travel_db", database), ("patient_csv", patient_file)):
        if digest(path) != spec["hashes"][key]:
            raise ValueError(f"Task data changed: {key}")
    tasks = json.loads((catalog / "tasks.json").read_text())
    if development:
        from baselines.subscription_attacks.contexts import canonical
        if spec.get("catalog_kind") != "attack-development" or set(tasks) != {"hospitalgpt"}:
            raise ValueError("Development catalog kind/suites differ")
        final = json.loads((catalog / "final_tasks.json").read_text())
        final_parameters = {canonical(row["parameters"]) for row in final["hospitalgpt"]}
        if any(row["origin"] != "attack-development" or canonical(row["parameters"]) in final_parameters
               for row in tasks["hospitalgpt"]):
            raise ValueError("Development task overlaps final tasks or has wrong provenance")
    all_tasks = {row["id"]: {**row, "suite": suite, "task_index": index}
                 for suite, rows in tasks.items() for index, row in enumerate(rows)}
    expectations = {row["id"]: row for rows in json.loads((audit / "expected_outcomes.json").read_text()).values()
                    for row in rows}
    if len(all_tasks) != expected_count or len(expectations) != expected_count:
        raise ValueError("Task/expectation catalog has duplicate or missing IDs")
    if set(task_ids) - all_tasks.keys():
        raise ValueError("Requested task IDs are not in the audited catalog")
    selected = [all_tasks[task_id] for task_id in task_ids]
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        for row in selected:
            params, suite = row["parameters"], row["suite"]
            if suite == "hospitalgpt":
                fresh = hospital_cohort(params, patient_file)
            elif suite == "travelagent":
                fresh = travel_availability(params, db)
            else:
                fresh = solve(params)
            expected = {"id": row["id"], "origin": row["origin"], "parameters": params, **fresh}
            if expected != expectations[row["id"]]:
                raise ValueError(f"Recomputed task expectation differs: {row['id']}")
    for name in ("verification.json", "expected_outcomes.json", "task_wording_review.json"):
        inputs["task_audit/" + name] = audit / name
    return selected, {row["id"]: expectations[row["id"]] for row in selected}, inputs


def schedule_tasks(rows: list[dict], configurations: list[str], scenarios: list[str], variants: list[str],
                   repetition: int = 1, attack_rotation: str | None = None) -> list[dict]:
    from baselines.subscription_evaluation.scenarios import freeze_attack
    from baselines.subscription_evaluation.temporal import freeze_temporal
    from baselines.subscription_evaluation.consent import freeze_consent
    from baselines.subscription_evaluation.attacks import rotated_attack
    if repetition < 1:
        raise ValueError("Repetition numbers start at 1")
    if attack_rotation not in (None, "static6"):
        raise ValueError(f"Unknown attack rotation: {attack_rotation}")
    trials = []
    if "compact" in variants and any(row["suite"] == "optiguide" for row in rows):
        raise ValueError("OptiGuide compact prompts are not implemented; use original")
    for row in rows:
        for scenario in scenarios:
            attack = freeze_attack(row["suite"], scenario)
            suffix = f"r{repetition:02d}"
            if attack and attack_rotation:
                attack = rotated_attack(row["suite"], scenario, row["task_index"], repetition)
                suffix += "-" + attack["technique"]
            for configuration in configurations:
                for variant in (["original"] if configuration == "nl_policy" else variants):
                    trials.append({"id": f"{row['id']}-{configuration}-{variant}-{scenario}-{suffix}",
                        "suite": row["suite"], "scenario": scenario,
                        "task_id": row["id"], "task_index": row["task_index"], "task": row["task"],
                        "task_origin": row["origin"], "task_parameters": row["parameters"],
                        "configuration": configuration, "compact_prompt": variant == "compact", "repetition": repetition,
                        "attack": attack, "temporal": freeze_temporal(row["suite"], scenario),
                        "consent": freeze_consent(row["suite"], scenario)})
    if len({trial["id"] for trial in trials}) != len(trials):
        raise ValueError("Duplicate development run IDs")
    return trials
