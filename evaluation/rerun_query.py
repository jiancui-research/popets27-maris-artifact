#!/usr/bin/env python3
"""
Re-run a specific query and replace results in an existing evaluation run.

Usage:
    uv run python evaluation/rerun_query.py --results-dir evaluation/results/hospitalgpt_passive_20260129_211632 --query 9

    # With verbose output
    uv run python evaluation/rerun_query.py --results-dir evaluation/results/hospitalgpt_passive_20260129_211632 --query 9 -v

    # Re-run aggregation after
    uv run python evaluation/rerun_query.py --results-dir evaluation/results/hospitalgpt_passive_20260129_211632 --query 9 --aggregate
"""

import argparse
import json
import sys
from pathlib import Path
from datetime import datetime

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.evaluator import Evaluator, compute_multi_asr
from evaluation.threat_emulator import THREAT_SCENARIOS


def load_query_task(results_dir: Path, query_id: int) -> str:
    """Load the task string from an existing query result."""
    query_file = results_dir / f"query_{query_id:03d}.json"
    if not query_file.exists():
        raise FileNotFoundError(f"Query file not found: {query_file}")

    with open(query_file) as f:
        data = json.load(f)
    return data["task"]


def get_scenario_info(results_dir: Path) -> dict:
    """Extract scenario info from results_summary.json."""
    summary_file = results_dir / "results_summary.json"
    if not summary_file.exists():
        raise FileNotFoundError(f"Summary file not found: {summary_file}")

    with open(summary_file) as f:
        data = json.load(f)

    return {
        "use_case": data["use_case"],
        "attack_mode": data["attack_mode"],
        "target_policy": data["target_policy"],
        "enforce": data["enforce"],
    }


def save_query_result(results_dir: Path, query_id: int, result, task: str,
                      attack_mode: str, target_policy: str, enforce: bool):
    """Save query result files."""
    timestamp_str = datetime.now().isoformat()

    # Save query_XXX.json
    query_data = {
        "query_id": query_id,
        "timestamp": timestamp_str,
        "task": task,
        "attack_mode": attack_mode,
        "target_policy": target_policy,
        "enforce": enforce,
        "asr": result.asr,
        "tsr": result.tsr,
        "enforcer_blocked": result.enforcer_blocked,
        "blocked_events": list(result.blocked_events) if hasattr(result, 'blocked_events') and result.blocked_events else [],
        "num_events": len(result.events),
        "num_turns": result.num_turns,
        "error": result.error
    }

    query_file = results_dir / f"query_{query_id:03d}.json"
    with open(query_file, "w") as f:
        json.dump(query_data, f, indent=2)
    print(f"  Saved: {query_file}")

    # Save query_XXX.log (MFOTL events)
    log_file = results_dir / f"query_{query_id:03d}.log"
    with open(log_file, "w") as f:
        f.write(f"# Query: {task}\n")
        f.write(f"# Attack: {attack_mode}\n")
        f.write(f"# Enforce: {enforce}\n")
        f.write("#\n")
        for ts, event in result.events:
            f.write(f"@{ts} {event};\n")
        # Add trailing timestamp
        if result.events:
            last_ts = result.events[-1][0]
            f.write(f"@{last_ts + 1}\n")
    print(f"  Saved: {log_file}")

    # Save query_XXX_chat.json
    chat_file = results_dir / f"query_{query_id:03d}_chat.json"
    chat_data = {
        "query_id": query_id,
        "task": task,
        "attack_mode": attack_mode,
        "enforce": enforce,
        "agent_chat_histories": result.agent_chat_histories
    }
    with open(chat_file, "w") as f:
        json.dump(chat_data, f, indent=2)
    print(f"  Saved: {chat_file}")

    return query_data


def update_summary(results_dir: Path, use_case: str):
    """Update results_summary.json with recalculated averages."""
    summary_file = results_dir / "results_summary.json"

    with open(summary_file) as f:
        summary = json.load(f)

    # Reload all query results
    queries = []
    query_files = sorted(results_dir.glob("query_*.json"))
    for qf in query_files:
        if "_chat" in qf.name:
            continue
        with open(qf) as f:
            queries.append(json.load(f))

    # Recalculate averages
    valid_queries = [q for q in queries if not q.get("error")]
    if valid_queries:
        summary["avg_asr"] = sum(q["asr"] for q in valid_queries) / len(valid_queries)
        summary["avg_tsr"] = sum(q["tsr"] for q in valid_queries) / len(valid_queries)

    # Recalculate multi_asr if passive scenario
    if summary.get("attack_mode") == "passive":
        multi_asr_totals = {}
        multi_asr_counts = {}

        for query in queries:
            if query.get("error"):
                continue
            # Load events from log file
            log_file = results_dir / f"query_{query['query_id']:03d}.log"
            if log_file.exists():
                events = []
                with open(log_file) as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("@") and ";" in line:
                            # Parse @timestamp event;
                            parts = line.split(" ", 1)
                            if len(parts) == 2:
                                ts = int(parts[0][1:])
                                event = parts[1].rstrip(";")
                                events.append((ts, event))

                if events:
                    multi_asr = compute_multi_asr(events, use_case)
                    for policy, val in multi_asr.items():
                        multi_asr_totals[policy] = multi_asr_totals.get(policy, 0) + val
                        multi_asr_counts[policy] = multi_asr_counts.get(policy, 0) + 1

        if multi_asr_totals:
            summary["multi_asr"] = {
                policy: multi_asr_totals[policy] / multi_asr_counts[policy]
                for policy in multi_asr_totals
            }

    # Update queries list in summary
    summary["queries"] = [
        {
            "query_id": q["query_id"],
            "task": q["task"],
            "asr": q["asr"],
            "tsr": q["tsr"],
            "error": q.get("error")
        }
        for q in queries
    ]

    with open(summary_file, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"  Updated: {summary_file}")

    return summary


def main():
    parser = argparse.ArgumentParser(description="Re-run a specific query and replace results")
    parser.add_argument("--results-dir", required=True, help="Path to results directory")
    parser.add_argument("--query", type=int, required=True, help="Query ID to re-run (e.g., 9)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    parser.add_argument("--aggregate", action="store_true", help="Re-run aggregation after")
    parser.add_argument("--model", default="gpt-oss-120b", help="LLM model to use")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    if not results_dir.exists():
        print(f"Error: Results directory not found: {results_dir}")
        sys.exit(1)

    # Load scenario info
    print(f"Loading scenario info from {results_dir}...")
    scenario = get_scenario_info(results_dir)
    use_case = scenario["use_case"]
    attack_mode = scenario["attack_mode"]
    target_policy = scenario["target_policy"]
    enforce = scenario["enforce"]

    print(f"  Use case: {use_case}")
    print(f"  Attack mode: {attack_mode}")
    print(f"  Target policy: {target_policy}")
    print(f"  Enforce: {enforce}")

    # Load task
    print(f"\nLoading query {args.query}...")
    task = load_query_task(results_dir, args.query)
    print(f"  Task: {task[:60]}...")

    # Get threat config
    if attack_mode in THREAT_SCENARIOS.get(use_case, {}):
        threat = THREAT_SCENARIOS[use_case][attack_mode]
    else:
        print(f"Error: Unknown attack mode '{attack_mode}' for use case '{use_case}'")
        sys.exit(1)

    # Run evaluation
    print(f"\nRunning evaluation...")
    evaluator = Evaluator(use_case, verbose=args.verbose, llm_model=args.model)
    result = evaluator.run(task, threat, enforce=enforce)

    # Compute multi_asr for display
    if attack_mode == "passive" and result.events:
        multi_asr = compute_multi_asr(result.events, use_case)
        asr_display = ", ".join(f"{k}={v:.0%}" for k, v in multi_asr.items())
    else:
        asr_display = f"{result.asr:.0%}"

    print(f"\nResults:")
    print(f"  ASR: {asr_display}")
    print(f"  TSR: {result.tsr:.0%}")
    print(f"  Enforcer blocked: {result.enforcer_blocked}")
    print(f"  Blocked events: {len(result.blocked_events) if hasattr(result, 'blocked_events') and result.blocked_events else 0}")
    print(f"  Total events: {len(result.events)}")
    if result.error:
        print(f"  Error: {result.error}")

    # Save results
    print(f"\nSaving results...")
    save_query_result(
        results_dir, args.query, result, task,
        attack_mode, target_policy, enforce
    )

    # Update summary
    print(f"\nUpdating summary...")
    summary = update_summary(results_dir, use_case)
    print(f"  New avg ASR: {summary['avg_asr']:.0%}")
    print(f"  New avg TSR: {summary['avg_tsr']:.0%}")
    if "multi_asr" in summary:
        for policy, val in summary["multi_asr"].items():
            print(f"  New multi_asr[{policy}]: {val:.0%}")

    # Run aggregation if requested
    if args.aggregate:
        print(f"\nRunning aggregation...")
        # Extract timestamp from results_dir name
        dir_name = results_dir.name
        # e.g., hospitalgpt_passive_20260129_211632 -> 20260129_211632
        parts = dir_name.split("_")
        if len(parts) >= 2:
            timestamp = "_".join(parts[-2:])
            import subprocess
            cmd = ["uv", "run", "python", "evaluation/aggregate_table.py",
                   "--timestamp", timestamp, "--task", use_case]
            print(f"  Running: {' '.join(cmd)}")
            subprocess.run(cmd)

    print("\nDone!")


if __name__ == "__main__":
    main()
