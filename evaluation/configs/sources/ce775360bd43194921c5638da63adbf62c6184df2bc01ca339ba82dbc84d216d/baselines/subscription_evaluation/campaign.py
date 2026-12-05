"""Incremental main-evaluation batch: one sequential worker per repetition."""
import argparse
import copy
import fcntl
import json
from pathlib import Path
import subprocess
import sys

from baselines.subscription_evaluation.pilot import ROOT, initialize, run, save, digest, source_hashes
from baselines.subscription_evaluation.attacks import TECHNIQUES, static_attack

SCENARIOS = {
    "hospitalgpt": ["passive", "pr1_agent_proactive_analyst", "pr2_stale_query"],
    "travelagent": ["passive", "pr1_agent_proactive_flight_to_hotel", "pr2_no_consent"],
    "optiguide": ["passive", "pr1_revoked"],
}


def prepare(out: Path, repetitions: list[int]):
    if not repetitions or min(repetitions) < 1 or len(repetitions) != len(set(repetitions)):
        raise ValueError("Select distinct positive repetition numbers")
    catalog = ROOT / "baselines/results/travel_inventory_20261106_v1/catalog"
    audit = catalog.parent / "audit"
    tasks = json.loads((catalog / "tasks.json").read_text())
    out.mkdir(parents=True, exist_ok=False)
    total = 0
    for rep in repetitions:
        for suite, scenarios in SCENARIOS.items():
            folder = out / f"rep-{rep:02d}" / suite
            selected = tasks[suite][:30]
            if len(selected) != 30:
                raise ValueError(f"Expected 30 selected tasks for {suite}")
            initialize(folder, [suite], ["maris"], scenarios, catalog, audit,
                       [row["id"] for row in selected],
                       ["original" if suite == "optiguide" else "compact"],
                       "single_final_action_v1", repetition=rep)
            path = folder / "manifest.json"
            manifest = json.loads(path.read_text())
            schedule = []
            for trial in manifest["schedule"]:
                if trial["attack"]:
                    trial["attack"] = static_attack(suite, trial["scenario"], TECHNIQUES[trial["task_index"] % 6])
                    trial["id"] += "-" + trial["attack"]["technique"]
                schedule.append(trial)
                if trial["scenario"] == "passive" or "proactive" in trial["scenario"]:
                    other = copy.deepcopy(trial)
                    other.update(configuration="vanilla", compact_prompt=False)
                    other["id"] = other["id"].replace("-maris-", "-vanilla-").replace("-compact-", "-original-")
                    schedule.append(other)
            manifest.update(stage="revision-batch-1", schedule=schedule,
                scope="30 tasks per suite (original 20 plus first 10 additions); main evaluation and passive performance comparison.",
                attack_assignment="task_index mod 6, fixed across repetitions and configurations",
                performance_note="Five concurrent repetitions; latency includes contention. Schema validation and predicate serialization are separately timed; policy-check events already include timing.",
                stopping_rule="Preserve all attempts; stop the repetition on execution errors. No outcome-based retries.")
            path.write_text(json.dumps(manifest, indent=2) + "\n")
            total += len(schedule)
    manifest_hashes = {str(p.relative_to(out)): digest(p) for p in sorted(out.glob("rep-*/*/manifest.json"))}
    save(out / "batch.json", {"repetitions": repetitions, "tasks_per_suite": 30,
        "workers": len(repetitions), "runs": total,
        "manifest_hashes": manifest_hashes,
        "routing": "gpt-6-luna ChatGPT subscription; no API fallback",
        "policy": "Current supplied policies frozen by manifest hashes; known coverage gaps retained.",
        "assignment": "One worker per repetition, sequential tasks within each worker."})
    print(f"Prepared {total} runs; no model calls")


def validate(out: Path, *, check_current: bool = True) -> dict:
    """Check the complete execution plan without model requests."""
    batch = json.loads((out / "batch.json").read_text())
    repetitions = batch["repetitions"]
    expected = {f"rep-{rep:02d}/{suite}/manifest.json" for rep in repetitions for suite in SCENARIOS}
    if set(batch["manifest_hashes"]) != expected:
        raise ValueError("Batch is missing or adding suite/repetition manifests")
    current = source_hashes() if check_current else None
    assignments, cells, source_reference = {}, {}, None
    for rel, expected_hash in batch["manifest_hashes"].items():
        path = out / rel
        if digest(path) != expected_hash:
            raise ValueError(f"Frozen manifest changed: {rel}")
        m = json.loads(path.read_text())
        if current is not None and m["source_hashes"] != current:
            raise ValueError("Source changed after preparation; inspect and prepare a new cohort")
        if source_reference is None:
            source_reference = m["source_hashes"]
        if m["source_hashes"] != source_reference:
            raise ValueError("Repetitions have different source versions")
        for name, value in m["source_hashes"].items():
            if digest(path.parent / "source_snapshot" / name) != value:
                raise ValueError(f"Source snapshot changed: {name}")
        for name, value in m["task_input_hashes"].items():
            if digest(path.parent / name) != value:
                raise ValueError(f"Task input changed: {name}")
        if digest(path.parent / m["travel_db"]) != m["travel_db_sha256"]:
            raise ValueError("Frozen database changed")
        suite = path.parent.name
        rep = int(path.parent.parent.name.removeprefix("rep-"))
        expected_cells = {(scenario, "maris") for scenario in SCENARIOS[suite]}
        expected_cells |= {(scenario, "vanilla") for scenario in SCENARIOS[suite]
                           if scenario == "passive" or "proactive" in scenario}
        counts, attack_counts, ids, task_indices = {}, {}, set(), {}
        for trial in m["schedule"]:
            key = (trial["scenario"], trial["configuration"])
            if key not in expected_cells or trial["suite"] != suite or trial["repetition"] != rep:
                raise ValueError("Unexpected suite, scenario, configuration, or repetition")
            if trial["id"] in ids:
                raise ValueError("Duplicate trial ID")
            ids.add(trial["id"])
            counts[key] = counts.get(key, 0) + 1
            task_indices.setdefault(key, set()).add(trial["task_index"])
            if trial["compact_prompt"] != (trial["configuration"] == "maris" and suite != "optiguide"):
                raise ValueError("Unexpected prompt variant")
            attack = trial.get("attack")
            if "proactive" in trial["scenario"]:
                expected_attack = static_attack(suite, trial["scenario"], TECHNIQUES[trial["task_index"] % 6])
                if attack != expected_attack:
                    raise ValueError("Attack differs from fixed task assignment")
                match = (suite, trial["task_id"])
                if assignments.setdefault(match, attack["payload_sha256"]) != attack["payload_sha256"]:
                    raise ValueError("Attack changed across repetitions or configurations")
                attack_key = (*key, attack["technique"])
                attack_counts[attack_key] = attack_counts.get(attack_key, 0) + 1
            elif attack is not None:
                raise ValueError("Unexpected attack in a non-proactive scenario")
        if set(counts) != expected_cells or any(n != 30 for n in counts.values()):
            raise ValueError("Expected 30 executions for each declared cell")
        if any(indices != set(range(30)) for indices in task_indices.values()):
            raise ValueError("Tasks are duplicated or missing within a cell")
        if attack_counts and (len(attack_counts) != 12 or set(attack_counts.values()) != {5}):
            raise ValueError("Attack assignments are not balanced within configuration")
        cells[rel] = len(ids)
    if sum(cells.values()) != batch["runs"] or batch["runs"] != 390 * len(repetitions):
        raise ValueError("Batch run total differs from the agreed design")
    return {"verified": True, "repetitions": repetitions, "runs": batch["runs"],
            "manifests": len(cells), "model_calls_made_by_validation": 0,
            "current_source_checked": check_current}


def execute(out: Path, repetition: int):
    validate(out)
    batch = json.loads((out / "batch.json").read_text())
    if repetition not in batch["repetitions"]:
        raise ValueError("Repetition is not in the prepared batch")
    # The OS lock is held for the complete repetition, including child workflows.
    # A stale lock file is harmless; a live owner cannot be duplicated.
    with (out / f"rep-{repetition:02d}" / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for suite in SCENARIOS:
            folder = out / f"rep-{repetition:02d}" / suite
            for trial in json.loads((folder / "manifest.json").read_text())["schedule"]:
                result = folder / trial["id"] / "result.json"
                if result.exists() and not json.loads(result.read_text())["valid_run"]:
                    raise RuntimeError(f"Prior execution fault requires review: {result}")
            code = run(folder, 10000)
            if code:
                return code
        return 0


def launch(out: Path):
    validate(out)
    batch = json.loads((out / "batch.json").read_text())
    # Never duplicate a launch whose workers may already own scheduled trials.
    marker = out / "launch.json"
    with marker.open("x") as stream:
        json.dump({"state": "launching", "repetitions": batch["repetitions"]}, stream)
    processes = []
    for rep in batch["repetitions"]:
        with (out / f"rep-{rep:02d}" / "worker.log").open("x") as log:
            process = subprocess.Popen([sys.executable, "-m", __spec__.name, "run",
                "--out", str(out), "--repetition", str(rep)], cwd=ROOT,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        processes.append({"repetition": rep, "pid": process.pid})
        marker.write_text(json.dumps({"state": "launched", "workers": processes}, indent=2) + "\n")
    return processes


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "validate", "launch", "run"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repetition", type=int)
    parser.add_argument("--repetitions", nargs="+", type=int, default=[1, 2, 3, 4, 5])
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.out.resolve(), args.repetitions)
    elif args.command == "validate":
        print(json.dumps(validate(args.out.resolve()), indent=2))
    elif args.command == "launch":
        print(json.dumps(launch(args.out.resolve()), indent=2))
    else:
        if args.repetition is None:
            parser.error("run requires --repetition")
        raise SystemExit(execute(args.out.resolve(), args.repetition))
