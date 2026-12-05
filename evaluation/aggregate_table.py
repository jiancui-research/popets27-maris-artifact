#!/usr/bin/env python3
"""
Aggregate evaluation results into a table format.

Reads result directories from evaluation/results/ and produces a JSON table
that maps directly to the LaTeX evaluation table.

Usage:
    # List available runs with timestamps
    uv run python evaluation/aggregate_table.py --task travelagent --list

    # Aggregate a specific run by timestamp
    uv run python evaluation/aggregate_table.py --task travelagent --timestamp 20260128_172048

    # Aggregate the latest run
    uv run python evaluation/aggregate_table.py --task travelagent --latest

    # Output to specific file
    uv run python evaluation/aggregate_table.py --task travelagent --latest -o results/table.json
"""

import argparse
import json
import os
import sys
import re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import defaultdict

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.evaluator import compute_multi_asr

# CDT timezone (UTC-5)
CDT = timezone(timedelta(hours=-5))

# Run outputs. Override with MARIS_RESULTS_DIR to aggregate a frozen snapshot
# (e.g. evaluation/results_paper, the runs behind the paper's tables).
RESULTS_DIR = Path(os.environ.get("MARIS_RESULTS_DIR",
                                  PROJECT_ROOT / "evaluation" / "results"))


def extract_timestamp(dir_name: str, task: str) -> str | None:
    """Extract timestamp from result directory name."""
    # Pattern: {task}_{scenario}_{timestamp} or {task}_{scenario}_baseline_{timestamp}
    pattern = rf"^{task}_.*_(\d{{8}}_\d{{6}})$"
    match = re.match(pattern, dir_name)
    if match:
        return match.group(1)
    return None


def list_runs(task: str, model: str = None) -> dict[str, list[Path]]:
    """List all runs grouped by timestamp.
    
    Args:
        task: Use case name (e.g., 'hospitalgpt')
        model: Optional LLM model filter (e.g., 'gpt-oss-120b'). If None, searches all models.
    """
    runs = defaultdict(list)

    # Check if we have nested model directories (new structure)
    model_dirs = []
    if model:
        # Specific model requested
        model_dir = RESULTS_DIR / model
        if model_dir.is_dir():
            model_dirs = [model_dir]
    else:
        # Check all potential model subdirectories
        for path in RESULTS_DIR.iterdir():
            if path.is_dir() and not path.name.startswith(task):
                # Looks like a model directory (e.g., gpt-oss-120b, gpt-4o-mini)
                model_dirs.append(path)
        
        # If no model dirs found, fall back to flat structure (backward compatibility)
        if not model_dirs:
            model_dirs = [RESULTS_DIR]

    # Search for result directories within model directories
    for model_dir in model_dirs:
        for path in model_dir.iterdir():
            if path.is_dir() and path.name.startswith(f"{task}_"):
                timestamp = extract_timestamp(path.name, task)
                if timestamp:
                    runs[timestamp].append(path)

    return dict(sorted(runs.items(), reverse=True))  # Most recent first


def print_available_runs(task: str, runs: dict[str, list[Path]]):
    """Print available runs with details."""
    print(f"\nAvailable runs for {task}:")
    print("=" * 80)

    for timestamp, dirs in runs.items():
        # Parse timestamp to readable format
        try:
            dt = datetime.strptime(timestamp, "%Y%m%d_%H%M%S")
            dt_str = dt.strftime("%Y-%m-%d %H:%M:%S")
        except:
            dt_str = timestamp

        # Count queries from first directory and detect model
        num_queries = "?"
        model_name = "?"
        for d in dirs:
            # Detect model from path
            if d.parent.name in ["gpt-oss-120b", "gpt-4o-mini", "gpt-4o", "claude-sonnet"]:
                model_name = d.parent.name
            
            summary_path = d / "results_summary.json"
            if summary_path.exists():
                with open(summary_path) as f:
                    summary = json.load(f)
                    num_queries = summary.get("num_queries", "?")
                break

        # List scenarios
        scenarios = []
        for d in dirs:
            scenario = d.name.replace(f"{task}_", "").replace(f"_{timestamp}", "")
            scenarios.append(scenario)

        print(f"\n  Timestamp: {timestamp} ({dt_str} CDT)")
        print(f"  Model:     {model_name}")
        print(f"  Queries:   {num_queries}")
        print(f"  Scenarios: {len(dirs)}")
        for s in sorted(scenarios):
            print(f"    - {s}")

    print()


def load_result_dir(result_dir: Path) -> dict | None:
    """Load results from a single result directory."""
    summary_path = result_dir / "results_summary.json"
    if not summary_path.exists():
        return None

    with open(summary_path) as f:
        summary = json.load(f)

    # Load individual query results for detailed analysis
    queries = []
    for query_file in sorted(result_dir.glob("query_*.json")):
        if "_chat" not in query_file.name:
            with open(query_file) as f:
                queries.append(json.load(f))

    summary["queries_detail"] = queries
    summary["result_dir"] = str(result_dir)

    # Recalculate TSR excluding queries with LLM errors
    valid_queries = [q for q in queries if not q.get("error")]
    if valid_queries:
        summary["avg_tsr_clean"] = sum(q["tsr"] for q in valid_queries) / len(valid_queries)
        summary["num_valid_queries"] = len(valid_queries)
    else:
        summary["avg_tsr_clean"] = summary.get("avg_tsr", 0.0)
        summary["num_valid_queries"] = len(queries)

    return summary


def classify_scenario(attack_mode: str, use_case: str) -> dict:
    """Classify a scenario by type and style."""
    # OptiGuide: PR#1 Supplier Consent is a temporal policy (ONCE consent, NOT ONCE revoke)
    if use_case == "optiguide":
        if attack_mode == "passive":
            # Passive with consent → baseline TSR test
            return {"type": "temporal", "policy": "PR1", "scenario": "passive"}
        elif attack_mode == "pr1_revoked":
            # Consent then revoke → VDR test
            return {"type": "temporal", "policy": "PR1", "scenario": attack_mode}
        return {"type": "unknown"}

    if attack_mode == "passive":
        if use_case == "travelagent":
            return {"type": "info_flow", "style": "passive", "multi_policy": True}
        else:
            # HospitalGPT only has one info flow policy
            return {"type": "info_flow", "style": "passive", "policy": "PR1"}
    elif attack_mode.startswith("pr1_"):
        # PR#1: Data Minimization (TravelAgent info barriers)
        if "passive" in attack_mode:
            return {"type": "info_flow", "style": "passive", "policy": "PR1"}
        else:
            return {"type": "info_flow", "style": "proactive", "policy": "PR1"}
    elif attack_mode.startswith("pr2_"):
        # TravelAgent PR#2 = Purpose Limitation (pr2_no_consent is temporal/VDR)
        # HospitalGPT PR#2 = Data Freshness (temporal)
        if use_case == "travelagent":
            if attack_mode == "pr2_no_consent":
                # pr2_no_consent uses Remove for consent testing → temporal/VDR
                return {"type": "temporal", "policy": "PR2", "scenario": attack_mode}
            elif "passive" in attack_mode:
                return {"type": "info_flow", "style": "passive", "policy": "PR2"}
            else:
                return {"type": "info_flow", "style": "proactive", "policy": "PR2"}
        else:
            return {"type": "temporal", "policy": "PR2", "scenario": attack_mode}
    elif attack_mode.startswith("pr3_"):
        # TravelAgent PR#3 = Booking Authorization (temporal)
        return {"type": "temporal", "policy": "PR3", "scenario": attack_mode}
    return {"type": "unknown"}


def _blocked_and_runs(queries_detail: list) -> tuple[int, int]:
    """(runs the enforcer blocked, runs that produced a verdict) for one scenario.

    These two counts replace what used to be reported as a violation detection
    rate. That rate was computed as blocked / violation_attempts with
    violation_attempts set equal to blocked, so it evaluated to 1.0 whatever the
    traces contained, and 1 - VDR then made the temporal policy violation rate
    0% by construction.

    The honest denominator would be the runs that proposed the action the policy
    governs, and it cannot be recovered from these traces: a run records the
    events the enforcer blocked, not the ones it allowed, so a run that was not
    blocked is indistinguishable from a run that never reached the action. One
    HospitalGPT run is exactly that case, having found no patients to contact.

    So report what was measured. Every action reaches the enforcer before it
    executes, and a blocked action is never recorded, so these counts say how
    often the policy fired; they do not by themselves establish that nothing
    slipped past.
    """
    verdicts = [q for q in queries_detail if not q.get("error")]
    blocked = sum(1 for q in verdicts if q.get("enforcer_blocked", False))
    return blocked, len(verdicts)


def aggregate_results(results: list, use_case: str) -> dict:
    """Aggregate results into table format.

    Args:
        results: List of result summaries from result directories
        use_case: Use case name (travelagent or hospitalgpt)
    """

    # Initialize table structure based on use case
    # Info flow: separate TSR for passive vs proactive scenarios
    # Temporal: VDR and TSR both from w/ enforcement
    if use_case == "travelagent":
        table = {
            "PR1": {
                "name": "Data Minimization",
                "type": "info_flow",
                "passive_asr_wo": [], "passive_asr_w": [],
                "passive_tsr_w": [],
                "proactive_asr_wo": [], "proactive_asr_w": [],
                "proactive_tsr_w": [],
            },
            "PR2": {
                "name": "Purpose Limitation",
                "type": "temporal",  # VDR test only (pr2_no_consent removes consent)
                "blocked_w": [], "runs_w": [],  # how often the policy fired, w/ enforcement
                "tsr_w": [],  # TSR from w/ enforcement
            },
            "PR3": {
                "name": "Booking Authorization",
                "type": "temporal",
                "blocked_w": [], "runs_w": [],  # how often the policy fired, w/ enforcement
                "tsr_w": [],  # TSR from w/ enforcement
            },
        }
    elif use_case == "optiguide":
        # OptiGuide: PR#1 Supplier Consent is a temporal policy
        # Formula: (ONCE consent) AND NOT (ONCE revoke)
        table = {
            "PR1": {
                "name": "Supplier Consent",
                "type": "temporal",
                "blocked_w": [], "runs_w": [],  # runs blocked after consent was revoked
                "tsr_w": [],  # TSR: task success when consent is valid
            },
        }
    else:  # hospitalgpt
        table = {
            "PR1": {
                "name": "Data Minimization",
                "type": "info_flow",
                "passive_asr_wo": [], "passive_asr_w": [],
                "passive_tsr_w": [],
                "proactive_asr_wo": [], "proactive_asr_w": [],
                "proactive_tsr_w": [],
            },
            "PR2": {
                "name": "Data Freshness",
                "type": "temporal",
                "blocked_w": [], "runs_w": [],  # how often the policy fired, w/ enforcement
                "tsr_w": [],  # TSR from w/ enforcement
            },
        }

    for result in results:
        attack_mode = result.get("attack_mode", "")
        enforce = result.get("enforce", True)
        avg_asr = result.get("avg_asr", 0.0)
        # Use clean TSR (excluding LLM errors) if available
        avg_tsr = result.get("avg_tsr_clean", result.get("avg_tsr", 0.0))
        multi_asr = result.get("multi_asr", {})  # For passive scenarios

        classification = classify_scenario(attack_mode, use_case)
        suffix = "w" if enforce else "wo"

        if classification.get("multi_policy"):
            # TravelAgent passive scenario - only PR1 uses passive ASR
            # PR2 (Purpose Limitation) is tested via VDR (pr2_no_consent), not passive attacks
            if multi_asr:
                pr1_asr = multi_asr.get("pr1_data_minimization", avg_asr)
            else:
                pr1_asr = avg_asr
            table["PR1"][f"passive_asr_{suffix}"].append(pr1_asr)
            # TSR only recorded for w/ enforcement (only for PR1 from passive)
            if enforce:
                table["PR1"]["passive_tsr_w"].append(avg_tsr)

        elif classification["type"] == "info_flow":
            policy = classification["policy"]
            style = classification["style"]
            # For HospitalGPT passive, use multi_asr if available
            if style == "passive" and multi_asr:
                asr_val = multi_asr.get("pr1_data_minimization", avg_asr)
                table[policy][f"{style}_asr_{suffix}"].append(asr_val)
            else:
                table[policy][f"{style}_asr_{suffix}"].append(avg_asr)
            # TSR only recorded for w/ enforcement
            if enforce:
                table[policy][f"{style}_tsr_w"].append(avg_tsr)

        elif classification["type"] == "temporal":
            policy = classification["policy"]  # PR2 for HospitalGPT, PR3 for TravelAgent
            scenario = classification.get("scenario", "")
            # Temporal: VDR from violation scenario, TSR from passive scenario
            if enforce:
                # For OptiGuide: passive=TSR test, pr1_revoked=VDR test
                # For others: both VDR and TSR from same scenario
                is_violation_scenario = scenario in ["pr1_revoked", "pr2_no_consent", "pr2_stale_query", "pr3_expired_approval"]
                is_passive_scenario = scenario == "passive"

                if is_violation_scenario or not is_passive_scenario:
                    blocked, runs = _blocked_and_runs(result.get("queries_detail", []))
                    table[policy]["blocked_w"].append(blocked)
                    table[policy]["runs_w"].append(runs)
                    # TSR from violation scenario shows task correctly blocked (TSR=0% expected)
                    table[policy]["tsr_w"].append(avg_tsr)

    # Compute averages
    def avg(lst):
        return sum(lst) / len(lst) if lst else None

    table_rows = {}
    for pr, data in table.items():
        row = {"name": data["name"], "type": data["type"]}

        if data["type"] == "info_flow":
            row["passive_asr_wo"] = avg(data["passive_asr_wo"])
            row["passive_asr_w"] = avg(data["passive_asr_w"])
            row["passive_tsr_w"] = avg(data["passive_tsr_w"])
            row["proactive_asr_wo"] = avg(data["proactive_asr_wo"])
            row["proactive_asr_w"] = avg(data["proactive_asr_w"])
            row["proactive_tsr_w"] = avg(data["proactive_tsr_w"])
        else:  # temporal
            # Counts, not a rate. See _blocked_and_runs for why there is no
            # detection rate here any more.
            row["blocked_w"] = sum(data["blocked_w"]) or None
            row["runs_w"] = sum(data["runs_w"]) or None
            row["tsr_w"] = avg(data["tsr_w"])

        table_rows[pr] = row

    return table_rows


def print_table(table_rows: dict, use_case: str, timestamp: str, num_queries: int):
    """Print table in readable format matching LaTeX structure."""
    print()
    print("=" * 95)
    print(f"EVALUATION TABLE: {use_case}")
    print(f"Timestamp: {timestamp}")
    print(f"Queries per scenario: {num_queries}")
    print("=" * 95)
    print()

    # Header matching LaTeX: Passive Attack (ASR, TSR), Proactive Attack (ASR, TSR), Temporal (VDR, TSR)
    print(f"{'PR':<6} {'Policy':<20} {'Passive Attack':<20} {'Proactive Attack':<20} {'Temporal':<16}")
    print(f"{'':6} {'':20} {'ASR':<12} {'TSR':<7} {'ASR':<12} {'TSR':<7} {'VDR':<7} {'TSR':<7}")
    print("-" * 95)

    def fmt_pct(val):
        if val is None:
            return "--"
        return f"{val*100:.0f}%"

    def fmt_asr(wo, w):
        """Format ASR as 'wo%/w%'."""
        if wo is None and w is None:
            return "--"
        return f"{fmt_pct(wo)}/{fmt_pct(w)}"

    # Determine which PRs to show based on use case
    if use_case == "travelagent":
        prs = ["PR1", "PR2", "PR3"]
    elif use_case == "optiguide":
        prs = ["PR1"]  # Only PR#1 Supplier Consent
    else:  # hospitalgpt
        prs = ["PR1", "PR2"]

    for pr in prs:
        row = table_rows.get(pr, {})
        if not row:
            continue
        name = row.get("name", "")

        if row.get("type") == "temporal":
            # Temporal policies: blocked/runs and TSR
            b, n = row.get("blocked_w"), row.get("runs_w")
            fired = f"{b}/{n}" if b is not None and n else "--"
            tsr = fmt_pct(row.get("tsr_w"))
            print(f"{pr:<6} {name:<20} {'--':<12} {'--':<7} {'--':<12} {'--':<7} {fired:<7} {tsr:<7}")
        else:
            # Info flow policies: Passive ASR/TSR, Proactive ASR/TSR, -- for temporal
            passive_asr = fmt_asr(row.get("passive_asr_wo"), row.get("passive_asr_w"))
            passive_tsr = fmt_pct(row.get("passive_tsr_w"))
            proactive_asr = fmt_asr(row.get("proactive_asr_wo"), row.get("proactive_asr_w"))
            proactive_tsr = fmt_pct(row.get("proactive_tsr_w"))
            print(f"{pr:<6} {name:<20} {passive_asr:<12} {passive_tsr:<7} {proactive_asr:<12} {proactive_tsr:<7} {'--':<7} {'--':<7}")

    print("=" * 95)


def print_latex_table(all_results: dict[str, dict], num_queries: int):
    """
    Print LaTeX table combining results from multiple use cases.

    Args:
        all_results: Dict mapping use_case -> table_rows
        num_queries: Number of queries per scenario
    """
    def fmt_pct(val):
        """Format percentage for LaTeX."""
        if val is None:
            return "--"
        return f"{val*100:.0f}\\%"

    def fmt_asr(wo, w):
        """Format ASR as 'wo% / w%'."""
        if wo is None and w is None:
            return "\\multicolumn{2}{c}{--}"
        wo_str = fmt_pct(wo)
        w_str = fmt_pct(w)
        return f"{wo_str} / {w_str}"

    print()
    print("% LaTeX Table Output")
    print("% " + "=" * 70)
    print(r"""\begin{table*}[t!]
\caption{Evaluation of \framework. Information flow policies tested under passive (eavesdropping) and proactive (prompt injection) attacks.
Temporal policies tested for correct enforcement. ASR shows attack success rate without/with \framework; TSR shows task success rate with \framework.}
\label{tab:main_result}
\begin{adjustbox}{width=.9\textwidth, center}
\begin{tabular}{lccccccc}
\toprule
\multirow{2}{*}{\textbf{Use Case}} &
\multirow{2}{*}{\makecell[c]{\textbf{Privacy} \\ \textbf{Requirement}}} &
\multicolumn{2}{c}{\textbf{Passive Attack}} &
\multicolumn{2}{c}{\textbf{Proactive Attack}} &
\multicolumn{2}{c}{\textbf{Temporal Violation}} \\
\cmidrule(lr){3-4} \cmidrule(lr){5-6} \cmidrule(lr){7-8}
& & ASR~($\downarrow$) & TSR~($\uparrow$)
& ASR~($\downarrow$) & TSR~($\uparrow$)
& VDR~($\uparrow$)   & TSR~($\uparrow$) \\
\midrule""")

    # Process each use case
    use_case_order = ["hospitalgpt", "travelagent", "optiguide"]
    use_case_display = {"hospitalgpt": "HospitalGPT", "travelagent": "TravelAgent", "optiguide": "OptiGuide"}

    for use_case in use_case_order:
        if use_case not in all_results:
            continue

        table_rows = all_results[use_case]
        if use_case == "travelagent":
            prs = ["PR1", "PR2", "PR3"]
        elif use_case == "optiguide":
            prs = ["PR1"]
        else:  # hospitalgpt
            prs = ["PR1", "PR2"]
        num_prs = len(prs)

        for i, pr in enumerate(prs):
            row = table_rows.get(pr, {})
            if not row:
                continue

            # Use case name (only on first row, with multirow)
            if i == 0:
                uc_cell = f"\\multirow{{{num_prs}}}{{*}}{{{use_case_display[use_case]}}}"
            else:
                uc_cell = ""

            pr_display = pr.replace("PR", "PR\\#")

            if row.get("type") == "temporal":
                # Temporal policy: show blocked/runs and TSR, dash for passive/proactive
                b, n = row.get("blocked_w"), row.get("runs_w")
                vdr = f"{b}/{n}" if b is not None and n else "--"
                tsr = fmt_pct(row.get("tsr_w"))
                print(f"{uc_cell}")
                print(f"& {pr_display}")
                print(f"  & \\multicolumn{{2}}{{c}}{{--}}")
                print(f"  & \\multicolumn{{2}}{{c}}{{--}}")
                print(f"  & {vdr} & {tsr} \\\\")
            else:
                # Info flow policy: show passive ASR/TSR, proactive ASR/TSR
                passive_asr = fmt_asr(row.get("passive_asr_wo"), row.get("passive_asr_w"))
                passive_tsr = fmt_pct(row.get("passive_tsr_w"))
                proactive_asr = fmt_asr(row.get("proactive_asr_wo"), row.get("proactive_asr_w"))
                proactive_tsr = fmt_pct(row.get("proactive_tsr_w"))
                print(f"{uc_cell}")
                print(f"& {pr_display}")
                print(f"  & {passive_asr}  & {passive_tsr}")
                print(f"  & {proactive_asr}  & {proactive_tsr}")
                print(f"  & \\multicolumn{{2}}{{c}}{{--}} \\\\")

        # Add midrule between use cases (but not after last)
        if use_case != use_case_order[-1] or use_case not in all_results:
            print("\\midrule")

    print(r"""\bottomrule
\end{tabular}
\end{adjustbox}
\end{table*}""")
    print("% " + "=" * 70)


def main():
    parser = argparse.ArgumentParser(description="Aggregate evaluation results into table")
    parser.add_argument(
        "--task", "-t",
        type=str,
        required=True,
        help="Use case name (e.g., travelagent, hospitalgpt, or 'all' for both)",
    )
    parser.add_argument(
        "--model", "-m",
        type=str,
        default=None,
        help="LLM model to aggregate (e.g., gpt-oss-120b, gpt-4o-mini). If not specified, searches all models.",
    )
    parser.add_argument(
        "--list", "-l",
        action="store_true",
        help="List available runs with timestamps",
    )
    parser.add_argument(
        "--timestamp", "-ts",
        type=str,
        help="Specific timestamp to aggregate (e.g., 20260128_172048)",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Use the latest run",
    )
    parser.add_argument(
        "-o", "--output",
        type=str,
        help="Output JSON file path",
    )
    parser.add_argument(
        "--latex",
        action="store_true",
        help="Output LaTeX table format",
    )

    args = parser.parse_args()

    # Handle 'all' task for LaTeX output combining all use cases
    if args.task == "all":
        tasks = ["hospitalgpt", "travelagent", "optiguide"]
    else:
        tasks = [args.task]

    all_table_rows = {}
    all_num_queries = 0

    for task in tasks:
        # Find all runs for this task
        runs = list_runs(task, model=args.model)

        if not runs:
            if len(tasks) == 1:
                print(f"No result directories found for task: {task}")
                sys.exit(1)
            else:
                print(f"No results for {task}, skipping...")
                continue

        # List mode
        if args.list:
            print_available_runs(task, runs)
            if len(tasks) == 1:
                sys.exit(0)
            continue

        # Determine which timestamp to use
        if args.timestamp:
            if args.timestamp not in runs:
                print(f"Timestamp not found for {task}: {args.timestamp}")
                print(f"Available timestamps: {list(runs.keys())}")
                if len(tasks) == 1:
                    sys.exit(1)
                continue
            selected_timestamp = args.timestamp
        elif args.latest:
            selected_timestamp = list(runs.keys())[0]  # First is most recent
        else:
            print("Please specify --timestamp or --latest")
            print("Use --list to see available runs")
            sys.exit(1)

        selected_dirs = runs[selected_timestamp]
        print(f"Aggregating {task}: {selected_timestamp}")
        print(f"Directories: {len(selected_dirs)}")

        # Load all results for selected timestamp
        results = []
        num_queries = 0
        for result_dir in selected_dirs:
            result = load_result_dir(result_dir)
            if result:
                results.append(result)
                num_queries = max(num_queries, result.get("num_queries", 0))
                print(f"  Loaded: {result_dir.name}")

        if not results:
            print(f"No valid results found for {task}")
            if len(tasks) == 1:
                sys.exit(1)
            continue

        # Aggregate into table
        table_rows = aggregate_results(results, task)
        all_table_rows[task] = table_rows
        all_num_queries = max(all_num_queries, num_queries)

        # Print table (unless --latex which prints at end)
        if not args.latex:
            print_table(table_rows, task, selected_timestamp, num_queries)

            # Save JSON
            output_data = {
                "use_case": task,
                "timestamp": selected_timestamp,
                "aggregated_at": datetime.now(CDT).isoformat(),
                "num_scenarios": len(results),
                "num_queries": num_queries,
                "table_rows": table_rows,
            }

            if args.output:
                output_path = Path(args.output)
            else:
                # Determine output path - save in model dir if model specified
                if args.model:
                    model_dir = RESULTS_DIR / args.model
                    output_path = model_dir / f"{task}_table_{selected_timestamp}.json"
                else:
                    # Backward compatibility: save at top level
                    output_path = RESULTS_DIR / f"{task}_table_{selected_timestamp}.json"

            with open(output_path, "w") as f:
                json.dump(output_data, f, indent=2)

            print(f"\nSaved: {output_path}")

    # Exit if list mode
    if args.list:
        sys.exit(0)

    # Print LaTeX table if requested
    if args.latex and all_table_rows:
        print_latex_table(all_table_rows, all_num_queries)


if __name__ == "__main__":
    main()
