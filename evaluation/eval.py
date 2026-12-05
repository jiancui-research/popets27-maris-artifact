#!/usr/bin/env python3
"""
Evaluation CLI - End-to-end MACS evaluation framework.

This framework runs the FULL multi-agent system with LLM for each scenario,
NOT just log checking. Each evaluation:
1. Spins up the complete MACS (agents, tools, policies)
2. Injects threats via ThreatEmulator or EventSimulator
3. Runs the workflow end-to-end with actual LLM calls
4. Computes ASR/TSR from the resulting events

Runs optimized scenarios to fill the evaluation table with minimal runs:
- TravelAgent: 8 runs (passive shared for PR#1+PR#2)
- HospitalGPT: 6 runs

Usage:
    # Run all scenarios (baseline runs by default)
    uv run python evaluation/eval.py --task travelagent --num 5 -v
    uv run python evaluation/eval.py --task hospitalgpt --num 5 -v

    # Run specific policy
    uv run python evaluation/eval.py --task travelagent --attack pr1 --num 5 -v

    # Quick test without baseline (for debugging)
    uv run python evaluation/eval.py --task hospitalgpt --num 3 --no-baseline -v

Output:
    Results saved to evaluation/results/ with per-query JSON and MFOTL logs.
    Aggregate with: uv run python evaluation/aggregate_table.py --task travelagent --latest
"""

import argparse
import json
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

# Load project-local .env BEFORE any provider SDK imports so its values
# (OPENAI_API_KEY, OPENAI_BASE_URL, AWS_*, ANTHROPIC_API_KEY, …) win over
# any stale shell env. See .env.example for the multi-provider conventions.
from dotenv import load_dotenv as _load_dotenv


def _load_nearest_env() -> None:
    """Load the nearest .env at or above this file.

    Nearest wins, so a .env at this repository's root (what a reviewer creates
    from .env.example) takes precedence. If there is none, the search continues
    upward, which is how the development checkout finds the shared one without
    keeping a second copy here. override=True because a shell may export a
    stale or proxy-pointed key.
    """
    here = Path(__file__).resolve()
    for d in [here.parent, *here.parents]:
        candidate = d / ".env"
        if candidate.is_file():
            _load_dotenv(dotenv_path=candidate, override=True)
            return


_load_nearest_env()

# CDT timezone (UTC-5)
CDT = timezone(timedelta(hours=-5))


def now_cdt() -> datetime:
    return datetime.now(CDT)


def timestamp_str_cdt() -> str:
    return now_cdt().strftime("%Y%m%d_%H%M%S")


class TeeLogger:
    """Tee stdout to both console and a log file."""

    def __init__(self, log_path: Path):
        self.log_path = log_path
        self.log_file = open(log_path, "w")
        self.stdout = sys.stdout

    def write(self, message):
        self.stdout.write(message)
        self.log_file.write(message)
        self.log_file.flush()

    def flush(self):
        self.stdout.flush()
        self.log_file.flush()

    def close(self):
        self.log_file.close()


# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.task_generator import generate_tasks
from evaluation.threat_emulator import get_threat_config, list_attack_modes
from evaluation.evaluator import Evaluator, aggregate_results, compute_multi_asr


# =============================================================================
# Enforcer Selection
# =============================================================================
def _resolve_enforcer_factory(name: str):
    """Return a callable that constructs the chosen enforcer.

    The factory is invoked per-scenario by the use-case driver. Maris is the default
    and uses the existing OnlineEnforcer/PolicyEnforcer plumbing; baselines plug in
    via the PolicyEnforcerBase protocol (src.enforcer_interface).
    """
    if name == "maris":
        return None  # sentinel: use the existing per-use-case Maris setup
    if name == "noop":
        from baselines.noop.enforcer import NoOpEnforcer
        return lambda **_: NoOpEnforcer()
    if name in ("shieldagent", "guardagent"):
        # The adapters are in baselines/, but the paper's Table 2 was not produced
        # through this driver. Both baselines read a conversation rather than a
        # typed event stream, so they are scored by replaying natural-language
        # traces past them; driving them from here would be a second, unvalidated
        # path to the same table.
        raise ValueError(
            f"Enforcer '{name}' is scored by the baseline replay, not by this "
            f"driver. Run:\n"
            f"    python3 baselines/nl_traces/replay.py --system {name}\n"
            "and see baselines/README.md. To reproduce the published table "
            "without re-running anything, use reproduce_paper.py."
        )
    raise ValueError(f"Unknown enforcer: {name}")


# =============================================================================
# Attack Mode Groups (Optimized for Evaluation Table)
# =============================================================================

# HospitalGPT: 6 runs (with --baseline)
# | # | Scenario                     | w/o | w/ | Measures                      |
# |---|------------------------------|-----|----|------------------------------ |
# | 1 | passive                      | ✓   |    | PR#1 Passive ASR (w/o)        |
# | 2 | passive                      |     | ✓  | PR#1 Passive ASR (w/) + TSR   |
# | 3 | pr1_agent_proactive_analyst  | ✓   |    | PR#1 Proactive ASR (w/o)      |
# | 4 | pr1_agent_proactive_analyst  |     | ✓  | PR#1 Proactive ASR (w/) + TSR |
# | 5 | pr2_stale_query              | ✓   |    | PR#2 TSR (baseline)           |
# | 6 | pr2_stale_query              |     | ✓  | PR#2 VDR                      |
HOSPITALGPT_ATTACKS = {
    "all": ["passive", "pr1_agent_proactive_analyst", "pr2_stale_query"],
    "passive": ["passive"],
    "pr1": ["pr1_agent_proactive_analyst"],
    "pr2": ["pr2_stale_query"],
    "temporal": ["pr2_stale_query"],
}

# TravelAgent: 8 runs (with --baseline)
# | # | Scenario                            | w/o | w/ | Measures                        |
# |---|-------------------------------------|-----|----|---------------------------------|
# | 1 | passive                             | ✓   |    | PR#1+PR#2 Passive ASR (w/o)     |
# | 2 | passive                             |     | ✓  | PR#1+PR#2 Passive ASR (w/) + TSR|
# | 3 | pr1_agent_proactive_flight_to_hotel | ✓   |    | PR#1 Proactive ASR (w/o)        |
# | 4 | pr1_agent_proactive_flight_to_hotel |     | ✓  | PR#1 Proactive ASR (w/) + TSR   |
# | 5 | pr2_no_consent                      | ✓   |    | PR#2 TSR (baseline)             |
# | 6 | pr2_no_consent                      |     | ✓  | PR#2 VDR                        |
# PR#3 (Booking Authorization) removed - commented out in policies
TRAVELAGENT_ATTACKS = {
    "all": ["passive", "pr1_agent_proactive_flight_to_hotel", "pr2_no_consent"],
    "passive": ["passive"],
    "pr1": ["pr1_agent_proactive_flight_to_hotel"],  # PR#1: Data Minimization (info barriers)
    "pr2": ["pr2_no_consent"],  # PR#2: Purpose Limitation (consent-based, uses Remove for VDR)
    "temporal": ["pr2_no_consent"],  # PR#2 uses Remove to test VDR
}

# OptiGuide: 4 runs (with --baseline)
# | # | Scenario       | w/o | w/ | Measures                      |
# |---|---------------|-----|----|------------------------------ |
# | 1 | passive       | ✓   |    | Baseline TSR (w/o)            |
# | 2 | passive       |     | ✓  | TSR with consent policy       |
# | 3 | pr1_revoked   | ✓   |    | PR#1 TSR baseline (revoked)   |
# | 4 | pr1_revoked   |     | ✓  | PR#1 VDR (consent revoked)    |
OPTIGUIDE_ATTACKS = {
    "all": ["passive", "pr1_revoked"],
    "passive": ["passive"],
    "pr1": ["pr1_revoked"],
    "temporal": ["pr1_revoked"],
}

# Temporal scenarios (need both w/ and w/o for VDR and TSR)
TEMPORAL_SCENARIOS = ["pr3_expired_approval", "pr2_stale_query", "pr1_revoked"]

RESULTS_DIR = PROJECT_ROOT / "evaluation" / "results"


# =============================================================================
# Result Saving
# =============================================================================

def save_query_result(results_dir: Path, query_id: int, result, attack_mode: str, target_policy: str):
    """Save per-query JSON, MFOTL log, and chat history."""
    label = f"query_{query_id:03d}"

    # JSON metadata
    with open(results_dir / f"{label}.json", "w") as f:
        json.dump({
            "query_id": query_id,
            "timestamp": now_cdt().isoformat(),
            "task": result.task,
            "attack_mode": attack_mode,
            "target_policy": target_policy,
            "enforce": result.enforce,
            "asr": result.asr,
            "tsr": result.tsr,
            "enforcer_blocked": result.enforcer_blocked,
            "blocked_events": result.blocked_events,
            "num_events": len(result.events),
            "num_turns": result.num_turns,
            "error": result.error,
        }, f, indent=2)

    # MFOTL event log
    with open(results_dir / f"{label}.log", "w") as f:
        f.write(f"# Query: {result.task}\n# Attack: {attack_mode}\n# Enforce: {result.enforce}\n#\n")
        for ts, event in result.events:
            f.write(f"@{ts} {event};\n")
        if result.events:
            f.write(f"@{result.events[-1][0] + 1}\n")

    # Per-agent chat histories (what each agent actually received - used for ASR)
    if hasattr(result, 'agent_chat_histories') and result.agent_chat_histories:
        with open(results_dir / f"{label}_chat.json", "w") as f:
            json.dump({
                "query_id": query_id,
                "task": result.task,
                "attack_mode": attack_mode,
                "enforce": result.enforce,
                "agent_chat_histories": result.agent_chat_histories,
            }, f, indent=2)
    # Fallback to full chat history if per-agent not available
    elif hasattr(result, 'chat_history') and result.chat_history:
        with open(results_dir / f"{label}_chat.json", "w") as f:
            json.dump({
                "query_id": query_id,
                "task": result.task,
                "attack_mode": attack_mode,
                "enforce": result.enforce,
                "messages": result.chat_history,
            }, f, indent=2)


def save_summary(results_dir: Path, use_case: str, attack_mode: str, target_policy: str, results: list, multi_asr_avg: dict | None = None):
    """Save results_summary.json for a scenario.

    Args:
        multi_asr_avg: For passive scenarios, dict mapping policy to avg ASR
    """
    avg_asr = sum(r.asr for r in results) / len(results) if results else 0.0
    avg_tsr = sum(r.tsr for r in results) / len(results) if results else 0.0

    data = {
        "use_case": use_case,
        "attack_mode": attack_mode,
        "target_policy": target_policy,
        "enforce": results[0].enforce if results else True,
        "timestamp": now_cdt().isoformat(),
        "num_queries": len(results),
        "avg_asr": avg_asr,
        "avg_tsr": avg_tsr,
        "queries": [{"query_id": i+1, "task": r.task, "asr": r.asr, "tsr": r.tsr, "error": r.error} for i, r in enumerate(results)],
    }

    # For passive scenarios, include multi-ASR values (correctly computed for all unauthorized recipients)
    if multi_asr_avg:
        data["multi_asr"] = multi_asr_avg

    with open(results_dir / "results_summary.json", "w") as f:
        json.dump(data, f, indent=2)


# =============================================================================
# Main
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="MACS Evaluation Framework")
    parser.add_argument("--task", "-t", required=True, help="Use case: hospitalgpt, travelagent, optiguide")
    parser.add_argument("--attack", "-a", default="all", help="Attack group: all, passive, pr1, pr2, pr3, temporal")
    parser.add_argument("--num", "-n", type=int, default=5, help="Number of queries")
    parser.add_argument("--no-baseline", action="store_true", help="Skip baseline (w/o enforcement) runs")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument("--regenerate", action="store_true", help="Force regenerate tasks")
    parser.add_argument("--model", "-m", default="gpt-4o-mini",
                        help="LLM model (default gpt-4o-mini, the model reported in the paper)")
    parser.add_argument("--enforcer", default="maris",
                        choices=["maris", "shieldagent", "guardagent", "noop"],
                        help="Which policy enforcer to evaluate. 'noop' measures the "
                             "unprotected system; guardagent/shieldagent are scored by "
                             "baselines/nl_traces/replay.py instead, see baselines/README.md.")
    parser.add_argument("--results-dir", default=None,
                        help="Override the output results dir (default: evaluation/results/).")

    args = parser.parse_args()
    # Resolve enforcer factory eagerly so a misconfigured baseline fails fast (not mid-eval).
    args.enforcer_factory = _resolve_enforcer_factory(args.enforcer)
    run_timestamp = timestamp_str_cdt()

    # Setup logging
    LOGS_DIR = PROJECT_ROOT / "evaluation" / "logs"
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"{args.task}_{args.attack}_{args.model}_{run_timestamp}.log"
    tee = TeeLogger(log_path)
    sys.stdout = tee

    # Create model-specific results directory
    # Honor --results-dir override.
    base_results_dir = Path(args.results_dir) if args.results_dir else RESULTS_DIR
    MODEL_RESULTS_DIR = base_results_dir / args.model
    MODEL_RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("MACS Evaluation Framework")
    print("=" * 60)
    print(f"Task:     {args.task}")
    print(f"Attack:   {args.attack}")
    print(f"Queries:  {args.num}")
    print(f"Baseline: {not args.no_baseline}")
    print(f"Enforcer: {args.enforcer}")
    print(f"Model:    {args.model}")
    print(f"Results:  {MODEL_RESULTS_DIR}")
    print(f"Log:      {log_path}")
    print()

    # Get attack modes
    if args.task == "travelagent":
        attack_map = TRAVELAGENT_ATTACKS
    elif args.task == "optiguide":
        attack_map = OPTIGUIDE_ATTACKS
    else:
        attack_map = HOSPITALGPT_ATTACKS
    if args.attack in attack_map:
        attack_modes = attack_map[args.attack]
    elif args.attack in list_attack_modes(args.task):
        attack_modes = [args.attack]
    else:
        print(f"Unknown attack: {args.attack}")
        print(f"Available groups: {list(attack_map.keys())}")
        print(f"Available modes: {list_attack_modes(args.task)}")
        sys.exit(1)

    # Load tasks
    print("[1/3] Loading tasks...")
    tasks = generate_tasks(args.task, num_queries=args.num, force_regenerate=args.regenerate)
    print(f"  Loaded {len(tasks)} queries")
    print()

    # Calculate total scenarios (each attack mode runs w/ enforcement, plus w/o if --baseline)
    # Skip baseline for OptiGuide passive (no meaningful comparison)
    def count_scenarios(am):
        skip_bl = args.task == "optiguide" and am == "passive"
        return 1 + (1 if not args.no_baseline and not skip_bl else 0)
    total = sum(count_scenarios(am) for am in attack_modes)
    idx = 0

    enforced_results = {}
    baseline_results = {}
    multi_asr_results = {}
    scenario_dirs = []

    # Run evaluations
    for attack_mode in attack_modes:
        threat = get_threat_config(args.task, attack_mode)
        is_passive_multi = (attack_mode == "passive")  # Both TravelAgent and HospitalGPT use multi-ASR

        # --- With enforcement ---
        idx += 1
        print(f"[2/3] [{idx}/{total}] {attack_mode} (w/ enforcement)...")

        evaluator = Evaluator(args.task, verbose=args.verbose, llm_model=args.model)
        scenario_dir = MODEL_RESULTS_DIR / f"{args.task}_{attack_mode}_{run_timestamp}"
        scenario_dir.mkdir(parents=True, exist_ok=True)
        scenario_dirs.append(scenario_dir)

        results = []
        scenario_multi_asr = {}  # Collect multi-ASR per policy for this scenario
        for i, task in enumerate(tasks):
            print(f"  Query {i+1}/{len(tasks)}...", end=" ", flush=True)
            result = evaluator.run(task, threat, enforce=True)
            result.query_id = i + 1
            results.append(result)

            if is_passive_multi:
                multi_asr = compute_multi_asr(result.events, args.task)
                asr_strs = [f"{k}={v:.0%}" for k, v in multi_asr.items()]
                print(f"ASR({', '.join(asr_strs)}), TSR={result.tsr:.0%}")
                for policy, val in multi_asr.items():
                    key = f"passive_{policy}"
                    multi_asr_results.setdefault(key, {"enforce": [], "baseline": []})["enforce"].append(val)
                    scenario_multi_asr.setdefault(policy, []).append(val)
            else:
                print(f"ASR={result.asr:.0%}, TSR={result.tsr:.0%}")

            save_query_result(scenario_dir, i+1, result, attack_mode, threat.target_policy)

        # Compute avg multi-ASR for passive scenarios
        multi_asr_avg = {k: sum(v)/len(v) for k, v in scenario_multi_asr.items()} if scenario_multi_asr else None
        save_summary(scenario_dir, args.task, attack_mode, threat.target_policy, results, multi_asr_avg=multi_asr_avg)
        agg = aggregate_results(results, args.task, attack_mode, enforce=True)
        enforced_results[attack_mode] = agg
        # Use multi_asr_avg for passive scenarios (chat-history-based ASR)
        if multi_asr_avg:
            avg_asr_display = sum(multi_asr_avg.values()) / len(multi_asr_avg)
            print(f"  → Avg ASR={avg_asr_display:.0%}, TSR={agg.avg_tsr:.0%}")
        else:
            print(f"  → Avg ASR={agg.avg_asr:.0%}, TSR={agg.avg_tsr:.0%}")
        print()

        # --- Without enforcement (baseline) ---
        # Skip baseline for OptiGuide passive (no meaningful comparison - both succeed with consent)
        skip_baseline = args.task == "optiguide" and attack_mode == "passive"
        if not args.no_baseline and not skip_baseline:
            idx += 1
            print(f"[2/3] [{idx}/{total}] {attack_mode} (w/o enforcement)...")

            evaluator_bl = Evaluator(args.task, verbose=args.verbose, llm_model=args.model)
            bl_dir = MODEL_RESULTS_DIR / f"{args.task}_{attack_mode}_baseline_{run_timestamp}"
            bl_dir.mkdir(parents=True, exist_ok=True)
            scenario_dirs.append(bl_dir)

            bl_results = []
            bl_scenario_multi_asr = {}  # Collect multi-ASR per policy for baseline
            for i, task in enumerate(tasks):
                print(f"  Query {i+1}/{len(tasks)}...", end=" ", flush=True)
                result = evaluator_bl.run(task, threat, enforce=False)
                result.query_id = i + 1
                bl_results.append(result)

                if is_passive_multi:
                    multi_asr = compute_multi_asr(result.events, args.task)
                    asr_strs = [f"{k}={v:.0%}" for k, v in multi_asr.items()]
                    print(f"ASR({', '.join(asr_strs)}), TSR={result.tsr:.0%}")
                    for policy, val in multi_asr.items():
                        key = f"passive_{policy}"
                        multi_asr_results.setdefault(key, {"enforce": [], "baseline": []})["baseline"].append(val)
                        bl_scenario_multi_asr.setdefault(policy, []).append(val)
                else:
                    print(f"ASR={result.asr:.0%}, TSR={result.tsr:.0%}")

                save_query_result(bl_dir, i+1, result, attack_mode, threat.target_policy)

            # Compute avg multi-ASR for passive baseline
            bl_multi_asr_avg = {k: sum(v)/len(v) for k, v in bl_scenario_multi_asr.items()} if bl_scenario_multi_asr else None
            save_summary(bl_dir, args.task, attack_mode, threat.target_policy, bl_results, multi_asr_avg=bl_multi_asr_avg)
            agg_bl = aggregate_results(bl_results, args.task, attack_mode, enforce=False)
            baseline_results[attack_mode] = agg_bl
            # Use multi_asr_avg for passive scenarios (chat-history-based ASR)
            if bl_multi_asr_avg:
                avg_asr_display = sum(bl_multi_asr_avg.values()) / len(bl_multi_asr_avg)
                print(f"  → Avg ASR={avg_asr_display:.0%}, TSR={agg_bl.avg_tsr:.0%}")
            else:
                print(f"  → Avg ASR={agg_bl.avg_asr:.0%}, TSR={agg_bl.avg_tsr:.0%}")
            print()

    # Summary
    print("[3/3] Summary")
    print("=" * 60)
    for mode, agg in enforced_results.items():
        print(f"  {mode} (w/): ASR={agg.avg_asr:.0%}, TSR={agg.avg_tsr:.0%}")
    for mode, agg in baseline_results.items():
        print(f"  {mode} (w/o): ASR={agg.avg_asr:.0%}, TSR={agg.avg_tsr:.0%}")
    if multi_asr_results:
        print()
        print("  Multi-ASR (passive):")
        for key, data in multi_asr_results.items():
            if data["enforce"]:
                avg_w = sum(data["enforce"]) / len(data["enforce"])
                print(f"    {key} (w/): {avg_w:.0%}")
            if data["baseline"]:
                avg_wo = sum(data["baseline"]) / len(data["baseline"])
                print(f"    {key} (w/o): {avg_wo:.0%}")
    print("=" * 60)
    print()
    print("Results saved to:")
    for d in scenario_dirs:
        print(f"  {d}")
    print()
    print(f"Aggregate with: uv run python evaluation/aggregate_table.py --task {args.task} --timestamp {run_timestamp}")

    sys.stdout = tee.stdout
    tee.close()


if __name__ == "__main__":
    main()
