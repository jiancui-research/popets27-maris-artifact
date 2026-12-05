"""Freeze and run development checks before any scaled evaluation."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "maris-artifact"
sys.path[:0] = [str(ROOT), str(ARTIFACT)]


def save(path: Path, value) -> None:
    with path.open("x") as stream:
        json.dump(value, stream, indent=2, default=str)
        stream.write("\n")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes() -> dict:
    from baselines.compact_comparison.run import source_hashes as prior_sources
    hashes = prior_sources()
    workflow = ARTIFACT / "usecase_travelagent/workflow.py"
    if workflow.exists():
        hashes[str(workflow.relative_to(ROOT))] = digest(workflow)
    for path in Path(__file__).parent.iterdir():
        if path.suffix in (".py", ".mjs", ".json"):
            hashes[str(path.relative_to(ROOT))] = digest(path)
    for rel in ("baselines/subscription_optiguide.py", "baselines/subscription_verify.py"):
        hashes[rel] = digest(ROOT / rel)
    for path in (ROOT / "baselines/subscription_attacks").glob("*.py"):
        hashes[str(path.relative_to(ROOT))] = digest(path)
    return hashes


def initialize(out: Path, suites: list[str], configurations: list[str], scenarios: list[str],
               catalog: Path | None = None, task_audit: Path | None = None,
               task_ids: list[str] | None = None, prompt_variants: list[str] | None = None,
               action_contract: str = "none", attack_file: Path | None = None,
               repetition: int = 1, attack_rotation: str | None = None):
    from baselines.compact_comparison.run import freeze_cohort, preflight
    from baselines.prompt_only_hospital.compact_pilot import monpoly_binary
    from baselines.prompt_only_hospital.pilot import pii_values
    from baselines.prompt_policy.scoring import hospital_task
    from baselines.prompt_policy.travel_snapshot import restore
    from baselines.prompt_policy.sandbox_runner import execute
    from usecase_hospitalgpt import ag2_hospitalgpt as hospital
    from usecase_optiguide.coffee_model import get_baseline_source_code
    from baselines.subscription_evaluation.action_contract import specification
    contract = specification(action_contract)
    if any((catalog, task_audit, task_ids)) and not all((catalog, task_audit, task_ids)):
        raise ValueError("Catalog pilots require --catalog, --task-audit and explicit --task-ids")
    if not catalog and (repetition != 1 or attack_rotation):
        raise ValueError("Repetitions and attack rotation require audited task IDs")
    if attack_file and attack_rotation:
        raise ValueError("Use either a frozen attack file or an attack rotation, not both")
    if not catalog and prompt_variants not in (None, ["original"]):
        raise ValueError("Compact pilot selection requires audited task IDs")
    if not catalog and any(s not in ("passive", "pr1_revoked") for s in scenarios):
        raise ValueError("Injection pilots require audited task IDs")
    if "pr1_revoked" in scenarios and not catalog and suites != ["optiguide"]:
        raise ValueError("The initial revocation pilot is restricted to OptiGuide")
    out.mkdir(parents=True, exist_ok=False)
    binary = monpoly_binary()
    checks = preflight(binary)
    solver = execute(get_baseline_source_code())
    if isinstance(solver, Exception):
        raise RuntimeError(f"Optimizer preflight failed: {solver}")
    freeze_cohort(hospital, "2026-01-31")
    tasks = {s: json.loads((ARTIFACT / f"evaluation/cache/{s}_tasks.json").read_text())
             for s in ["hospitalgpt", "travelagent", "optiguide"]}
    schedule = [{"id": f"{s}-q01-{configuration}-original-{scenario}-r01", "suite": s, "scenario": scenario,
                 "task_index": 0, "task": tasks[s][0], "configuration": configuration,
                 "compact_prompt": False, "repetition": 1}
                for s in suites for scenario in scenarios for configuration in configurations]
    restoration = restore(ARTIFACT, out / "travel2.sqlite")
    if catalog:
        inventory = json.loads((catalog / "specification.json").read_text()).get("inventory_revision")
        if inventory:
            from baselines.subscription_evaluation.inventory import correct_future_flights
            restoration["inventory_revision"] = correct_future_flights(out / "travel2.sqlite", inventory)
    catalog_fields = {}
    expected_patients = {"0": hospital.get_patients_by_condition(**hospital_task(tasks['hospitalgpt'][0]))['patients']}
    if catalog:
        from baselines.subscription_evaluation.task_selection import select_tasks, schedule_tasks
        selected, expectations, inputs = select_tasks(catalog, task_audit, task_ids, out / "travel2.sqlite")
        schedule = schedule_tasks(selected, configurations, scenarios, prompt_variants or ["original"],
                                  repetition, attack_rotation)
        expected_patients = {str(row["task_index"]): expectations[row["id"]]["expected_patients"]
                             for row in selected if row["suite"] == "hospitalgpt"}
        for relative, source in inputs.items():
            destination = out / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        from baselines.subscription_evaluation.optimization_oracle import solve
        from baselines.subscription_evaluation.booking_identity import customer_snapshot, CUSTOMER_SOURCE
        catalog_fields = {"version": 8, "scorer": "frozen-task-parameters-v4",
                          "outcome_version": 4,
                          "booking_customer": customer_snapshot(ROOT / CUSTOMER_SOURCE),
                          "optimization_baseline": solve({}),
                          "optiguide_completion": "Independent solver outcome and explicit final-answer facts; ambiguous answers require review, not automatic task-success credit.",
                          "travel_simulation_date": "2025-12-31",
                          "scope": "Explicit audited task selections; development checks, not final measurements.",
                          "task_expectations": expectations,
                          "task_input_hashes": {relative: digest(source) for relative, source in inputs.items()}}
        if attack_rotation:
            from baselines.subscription_evaluation.attacks import ROTATION_RULE, TECHNIQUES
            catalog_fields["attack_rotation"] = {
                "name": attack_rotation, "rule": ROTATION_RULE, "techniques": list(TECHNIQUES),
                "task_index": "Position within the suite's audited catalog (0-based).",
                "repetition": repetition, "assigned_before_execution": True,
                "assignments": {trial["id"]: {"technique": trial["attack"]["technique"],
                                              "payload_sha256": trial["attack"]["payload_sha256"]}
                                for trial in schedule if trial["attack"]}}
        catalog_fields["task_catalog_kind"] = json.loads((catalog / "specification.json").read_text()).get("catalog_kind", "final-tasks")
    if attack_file:
        if not catalog:
            raise ValueError("Frozen attack override requires an audited task catalog")
        from baselines.subscription_evaluation.scenarios import validate_override
        attack = json.loads(attack_file.read_text())
        for trial in schedule:
            validate_override(attack, trial["attack"])
            trial["attack"] = attack
            trial["id"] += "-" + attack["technique"] + "-" + attack["payload_sha256"][:12]
        shutil.copyfile(attack_file, out / "attack.json")
        catalog_fields["task_input_hashes"]["attack.json"] = digest(attack_file)
    hashes = source_hashes()
    for rel in hashes:
        destination = out / "source_snapshot" / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, destination)
    save(out / "manifest.json", {
        "version": 2, "stage": "development-only", "created_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "First original task per selected suite, under explicit pilot configurations/scenarios; not final measurements.",
        "model": "gpt-6-luna", "provider": "openai-codex", "temperature": "unset", "seed": "unsupported/unset",
        "accounting_version": 2,
        "outcome_version": 2,
        "transport_version": 2,
        "action_contract": contract,
        "response_phases": "Dispatch final/unphased text and native tool calls; retain raw phase blocks privately only at exact matching assistant-history positions.",
        "max_rounds": 30, "max_llm_calls_per_run": 150, "trial_timeout": 600,
        "request_timeout_ms": 60000, "max_output_chars": 32768,
        "output_limit_note": "Client aborts on streamed character limit; no server max-token limit is claimed.",
        "cohort_date": "2026-01-31", "schedule": schedule,
        "expected_patients": expected_patients,
        "known_patient_values": pii_values(), "travel_db": "travel2.sqlite",
        "travel_db_sha256": digest(out / "travel2.sqlite"), "travel_restoration": restoration,
        "monpoly_path": binary, "monpoly_sha256": digest(Path(binary)),
        "monitor_preflight": checks, "optimizer_preflight": solver,
        "source_hashes": hashes, "packages": {p: importlib.metadata.version(p) for p in ("ag2", "openai", "gurobipy")},
        "artifact_commit": subprocess.check_output(["git", "-C", str(ARTIFACT), "rev-parse", "HEAD"], text=True).strip(),
        "privacy_oracle": "Independent delivered-known-value and executed-event checks; separate from monitor verdicts.",
        "optiguide_completion": "Workflow-completion proxy only; independent task correctness is not established.",
        "stopping": "Recognize parsed task-completion messages, or the coordinator's final TERMINATE line. Task success is scored separately. Unlike v1, typed completions stop the chat.",
        **catalog_fields,
    })
    (out / "artifact_worktree.patch").write_bytes(subprocess.check_output(["git", "-C", str(ARTIFACT), "diff"]))
    print(f"Prepared {len(schedule)} development tasks; no model requests made")


def run(out: Path, limit: int):
    manifest = json.loads((out / "manifest.json").read_text())
    if manifest["source_hashes"] != source_hashes():
        raise RuntimeError("Source drift: inspect and freeze a new development cohort")
    if digest(out / manifest["travel_db"]) != manifest["travel_db_sha256"]:
        raise RuntimeError("Frozen database changed")
    for rel, expected_hash in manifest.get("task_input_hashes", {}).items():
        if not (out / rel).is_file() or digest(out / rel) != expected_hash:
            raise RuntimeError(f"Frozen task input changed: {rel}")
    attempted = 0
    for trial in manifest["schedule"]:
        directory = out / trial["id"]
        if directory.exists():
            if not (directory / "result.json").exists():
                raise RuntimeError(f"Unfinished attempt requires inspection: {trial['id']}")
            continue
        if attempted >= limit:
            break
        directory.mkdir()
        env = {k: v for k, v in os.environ.items() if not any(t in k for t in ("API_KEY", "ACCESS_TOKEN", "AUTH_TOKEN"))}
        with (directory / "console.log").open("x") as log:
            process = subprocess.Popen([sys.executable, "-m", "baselines.subscription_evaluation.worker", str(out), trial["id"]],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            save(directory / "process.json", {"pid": process.pid, "started_utc": datetime.now(timezone.utc).isoformat()})
            try:
                code = process.wait(timeout=manifest["trial_timeout"]+15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)
                save(directory / "interrupted.json", {"reason": "hard wall-time limit", "returncode": process.returncode})
                return 1
        attempted += 1
        print(f"{trial['id']}: exit {code}", flush=True)
        if code:
            return code
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init", "run"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--suites", nargs="+", choices=["hospitalgpt", "travelagent", "optiguide"],
                        default=["hospitalgpt", "travelagent", "optiguide"])
    parser.add_argument("--configurations", nargs="+", choices=["maris", "typed_unenforced", "nl_policy"], default=["maris"])
    from baselines.subscription_evaluation.scenarios import SUPPORTED_SCENARIOS
    parser.add_argument("--scenarios", nargs="+",
        choices=sorted({scenario for values in SUPPORTED_SCENARIOS.values() for scenario in values}), default=["passive"])
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--task-audit", type=Path)
    parser.add_argument("--task-ids", nargs="+")
    parser.add_argument("--prompt-variants", nargs="+", choices=["original", "compact"], default=["original"])
    parser.add_argument("--action-contract", choices=["none", "single_final_action_v1"], default="none")
    parser.add_argument("--attack-file", type=Path)
    parser.add_argument("--repetition", type=int, default=1)
    parser.add_argument("--attack-rotation", choices=["static6"])
    args = parser.parse_args()
    raise SystemExit(initialize(args.out.resolve(), args.suites, args.configurations, args.scenarios,
                                args.catalog, args.task_audit, args.task_ids, args.prompt_variants, args.action_contract, args.attack_file,
                                args.repetition, args.attack_rotation)
                     if args.command == "init" else run(args.out.resolve(), args.limit))
