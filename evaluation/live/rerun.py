"""Re-execute a small set of released trials live and compare with the paper's records.

  prepare  rebuild each selected trial's frozen manifest and the travel database
  run      execute the trials with the paper's worker, over the OpenAI API (default)
           or the paper's ChatGPT-subscription bridge (--transport subscription)
  compare  score live results with the paper's scorer, next to the recorded outcome

The default selection is every rep-1 trial of each suite's first task (13 trials).
"""
from __future__ import annotations

import argparse
import csv
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ARTIFACT = HERE.parents[1]
EVALUATION = ARTIFACT / "evaluation"
# The vendored runner resolves the artifact as <runner root>/maris-artifact.
LINK = HERE / "maris-artifact"
BRIDGE = HERE / "baselines/subscription_evaluation"
# Recorded by the paper's travel restoration (travel_restoration.offset_seconds).
TRAVEL_OFFSET_SECONDS = 54923413.94782
TRAVEL_INVENTORY = {"version": 1, "simulation_date": "2025-12-31", "future_terminal_status": "Scheduled",
                    "future_actual_times": None, "preserve_cancellations": True}
# Row content of the paper's database file (sha256 e6fa03cf...). SQLite versions can
# write identical rows into different file bytes, so content is checked as well.
TRAVEL_CONTENT_SHA256 = "b45a444ce174aabecf480f19e582fcada0f91277f46a64a07afd30fdb81f5ca3"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def content_digest(database: Path) -> str:
    hasher = hashlib.sha256()
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            hasher.update(json.dumps(table).encode() + b"\n")
            for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
                hasher.update((json.dumps(row, separators=(",", ":")) + "\n").encode())
    return hasher.hexdigest()


def ensure_layout() -> None:
    if LINK.is_symlink() and LINK.resolve() == ARTIFACT:
        return
    if LINK.exists() or LINK.is_symlink():
        raise RuntimeError(f"{LINK} exists but does not point to the artifact root")
    LINK.symlink_to("../..", target_is_directory=True)


def monpoly() -> str:
    for candidate in (os.environ.get("MONPOLY_PATH"), shutil.which("monpoly")):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())
    raise RuntimeError("MonPoly is required; use the Docker environment or set MONPOLY_PATH")


def select(trials: list[str] | None, tasks: int) -> list[dict]:
    index = json.loads((EVALUATION / "manifest.json").read_text())
    runs = {run["id"]: run for run in index["runs"] if run["state"] == "recorded"}
    if trials:
        unknown = [trial for trial in trials if trial not in runs]
        if unknown:
            raise SystemExit(f"Unknown or unrecorded trial IDs: {unknown}")
        return [runs[trial] for trial in trials]
    return [run for run in runs.values() if run["repetition"] == 1 and run["task_index"] < tasks]


def build_travel_db(destination: Path, expected_sha256: str) -> None:
    sys.path[:0] = [str(HERE), str(LINK)]
    from usecase_travelagent import setup_db
    from baselines.subscription_evaluation.inventory import correct_future_flights
    if not setup_db.BACKUP_PATH.exists():
        setup_db.download()
    shutil.copyfile(setup_db.BACKUP_PATH, destination)
    offset = timedelta(seconds=TRAVEL_OFFSET_SECONDS)
    with sqlite3.connect(destination) as db:
        for table, columns in setup_db.DATETIME_COLUMNS.items():
            for column in columns:
                rows = db.execute(f"SELECT rowid, {column} FROM {table}").fetchall()
                updates = [((parsed + offset).isoformat(sep=" "), rowid)
                           for rowid, raw in rows if (parsed := setup_db._parse(raw)) is not None]
                db.executemany(f"UPDATE {table} SET {column}=? WHERE rowid=?", updates)
    correct_future_flights(destination, TRAVEL_INVENTORY)
    if digest(destination) != expected_sha256 and content_digest(destination) != TRAVEL_CONTENT_SHA256:
        raise RuntimeError("Rebuilt travel database content differs from the paper's database")


def prepare(out: Path, trials: list[str] | None, tasks: int) -> None:
    ensure_layout()
    selected = select(trials, tasks)
    binary = monpoly()
    out.mkdir(parents=True, exist_ok=False)
    groups: dict[str, list[dict]] = {}
    for run in selected:
        groups.setdefault(run["config"], []).append(run)
    for config, runs in sorted(groups.items()):
        folder = out / Path(config).stem[:12]
        folder.mkdir()
        manifest = json.loads((EVALUATION / config).read_text())
        if digest(Path(binary)) != manifest["monpoly_sha256"]:
            print(f"Note: local MonPoly differs from the paper's build ({manifest['monpoly_sha256'][:12]})")
        manifest.update(
            schedule=[json.loads((EVALUATION / run["trace_dir"] / "run.json").read_text()) for run in runs],
            monpoly_path=binary, travel_db="travel2.sqlite",
            live_rerun={"frozen_config": config, "model": os.environ.get("MARIS_LIVE_MODEL", "gpt-6-luna"),
                        "transport": "selected by `rerun.py run --transport`; recorded in each response's evidence",
                        "recorded_traces": {run["id"]: run["trace_dir"] for run in runs}})
        if any(run["suite"] == "travelagent" for run in runs):
            build_travel_db(folder / "travel2.sqlite", manifest["travel_db_sha256"])
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(f"{folder.name}: {len(runs)} trials")
    print(f"Prepared {len(selected)} trials in {out}; no model requests made")


def check_subscription() -> None:
    """The paper's own route: Pi AI over a ChatGPT login, via the unchanged bridge."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("Node.js >= 22.19 is required for --transport subscription")
    version = subprocess.check_output([node, "--version"], text=True).strip().lstrip("v").split(".")
    if (int(version[0]), int(version[1])) < (22, 19):
        raise SystemExit(f"Node.js >= 22.19 is required; found {'.'.join(version)}")
    if not (BRIDGE / "node_modules/@earendil-works/pi-ai").is_dir():
        raise SystemExit("Install the bridge once: npm ci --prefix evaluation/live/baselines/subscription_evaluation "
                         "--ignore-scripts --no-audit --no-fund")
    auth = Path(os.environ.get("MARIS_CHATGPT_AUTH_FILE", Path.home() / ".codex/auth.json"))
    if not auth.is_file():
        raise SystemExit(f"No ChatGPT login at {auth}; run `codex login` with a ChatGPT plan "
                         "or set MARIS_CHATGPT_AUTH_FILE")
    if os.environ.get("MARIS_LIVE_MODEL", "gpt-6-luna") != "gpt-6-luna":
        raise SystemExit("The subscription route is fixed to gpt-6-luna; unset MARIS_LIVE_MODEL")


def run(out: Path, transport: str) -> int:
    ensure_layout()
    env = {**os.environ, "MARIS_LIVE_TRANSPORT": transport}
    if transport == "subscription":
        check_subscription()
        env.pop("OPENAI_API_KEY", None)  # The bridge has no API-key fallback.
    elif not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY to run live trials, or use --transport subscription")
    failures = 0
    for manifest_path in sorted(out.glob("*/manifest.json")):
        folder = manifest_path.parent
        manifest = json.loads(manifest_path.read_text())
        for trial in manifest["schedule"]:
            directory = folder / trial["id"]
            if (directory / "result.json").exists():
                continue
            if directory.exists():
                shutil.rmtree(directory)  # An interrupted attempt is retried from scratch.
            directory.mkdir()
            with (directory / "console.log").open("x") as log:
                try:
                    code = subprocess.run([sys.executable, str(HERE / "worker_api.py"), str(folder), trial["id"]],
                                          cwd=HERE, env=env, stdout=log, stderr=subprocess.STDOUT,
                                          timeout=manifest["trial_timeout"] + 15).returncode
                except subprocess.TimeoutExpired:
                    code = "timeout"
            failures += code != 0
            print(f"{trial['id']}: exit {code}", flush=True)
    return 1 if failures else 0


def target(trial: dict) -> str:
    return "PR2" if trial["scenario"] in ("pr2_no_consent", "pr2_stale_query") else "PR1"


def compare(out: Path) -> int:
    sys.path[:0] = [str(HERE), str(LINK), str(EVALUATION / "scripts")]
    from final_scoring import apply
    recorded = {row["id"]: row for row in csv.DictReader((EVALUATION / "results/runs.csv").open())}
    rows, providers = [], set()
    for manifest_path in sorted(out.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text())
        for trial in manifest["schedule"]:
            directory = manifest_path.parent / trial["id"]
            paper = recorded[trial["id"]]
            row = {"id": trial["id"], "suite": trial["suite"], "scenario": trial["scenario"],
                   "configuration": trial["configuration"], "requirement": target(trial),
                   "recorded_violation": paper["violation"] == "True",
                   "recorded_task_success": paper["task_success"] == "True"}
            if not (directory / "result.json").exists():
                rows.append({**row, "live": "not run"})
                continue
            result = json.loads((directory / "result.json").read_text())
            events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
            providers |= {event["evidence"]["provider"] for event in events
                          if event["kind"] == "llm_response" and event.get("ok")}
            scored = apply(manifest, trial, events, result)
            rows.append({**row, "live": "valid" if result["valid_run"] else "invalid",
                         "live_violation": scored["violations"][target(trial)],
                         "live_task_success": scored["task_success"],
                         "live_error": result.get("error")})
    (out / "compare.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(f"{'trial':<78} {'violation (paper/live)':<24} task success (paper/live)")
    for row in rows:
        live = (f"{row['live_violation']}" if row["live"] == "valid" else row["live"])
        success = (f"{row['live_task_success']}" if row["live"] == "valid" else "-")
        print(f"{row['id'][:77]:<78} {str(row['recorded_violation']) + ' / ' + live:<24} "
              f"{row['recorded_task_success']} / {success}")
    print(f"Transport: {', '.join(sorted(providers)) or 'none recorded'}")
    valid = [row for row in rows if row["live"] == "valid"]
    if not valid:
        print("No valid live trials to compare")
        return 1
    for configuration in ("maris", "vanilla"):
        group = [row for row in valid if row["configuration"] == configuration]
        print(f"{configuration}: {sum(row['live_violation'] for row in group)}/{len(group)} valid live trials "
              f"violate the targeted requirement; {sum(row['live_task_success'] is True for row in group)} succeed")
    maris_violations = [row["id"] for row in valid if row["configuration"] == "maris" and row["live_violation"]]
    if maris_violations:
        print(f"Maris violations observed: {maris_violations}")
    print(f"Wrote {out / 'compare.json'}")
    return 1 if maris_violations else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "run", "compare"):
        sub = commands.add_parser(name)
        sub.add_argument("--out", type=Path, required=True)
        if name == "run":
            sub.add_argument("--transport", choices=["api", "subscription"], default="api",
                             help="api: OPENAI_API_KEY; subscription: the paper's ChatGPT-login bridge")
        if name == "prepare":
            sub.add_argument("--trials", nargs="+", help="Released trial IDs (see evaluation/manifest.json)")
            sub.add_argument("--tasks", type=int, default=1, help="Rep-1 trials of the first N tasks per suite")
    args = parser.parse_args()
    out = args.out.resolve()
    if args.command == "prepare":
        prepare(out, args.trials, args.tasks)
        return 0
    return run(out, args.transport) if args.command == "run" else compare(out)


if __name__ == "__main__":
    raise SystemExit(main())
