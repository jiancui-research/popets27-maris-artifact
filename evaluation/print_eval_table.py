#!/usr/bin/env python3
"""
Print evaluation tables from results.

Prints both text tables (like terminal output) and optional LaTeX format
for filling out the paper table.

Usage:
    # List available runs
    uv run python evaluation/print_eval_table.py --list --model gpt-oss-120b

    # Print latest results with LaTeX output (DEFAULT - automatically finds latest for each use case)
    uv run python evaluation/print_eval_table.py --model gpt-oss-120b --latex
    
    # Print latest for specific use case only
    uv run python evaluation/print_eval_table.py --model gpt-oss-120b --task travelagent

    # Print table for specific timestamp
    uv run python evaluation/print_eval_table.py --timestamp 20260131_165340 --model gpt-oss-120b

    # Manually combine multiple timestamps (if needed)
    uv run python evaluation/print_eval_table.py -ts 20260131_213619 -ts 20260131_165340 -ts 20260130_233615 --model gpt-oss-120b --latex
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

# Run outputs. Override with MARIS_RESULTS_DIR to read a frozen snapshot
# (e.g. evaluation/results_paper), matching aggregate_table.py.
RESULTS_DIR = Path(os.environ.get("MARIS_RESULTS_DIR",
                                  PROJECT_ROOT / "evaluation" / "results"))


from evaluation.aggregate_table import _blocked_and_runs

def extract_timestamp(dir_name: str, task: str) -> str | None:
    """Extract timestamp from result directory name."""
    pattern = rf"^{task}_.*_(\d{{8}}_\d{{6}})$"
    match = re.match(pattern, dir_name)
    if match:
        return match.group(1)
    return None


def list_runs(model: str) -> dict[str, dict[str, list[Path]]]:
    """
    List all runs grouped by timestamp and use case.
    
    Returns:
        Dict mapping timestamp -> use_case -> list of result directories
    """
    model_dir = RESULTS_DIR / model
    if not model_dir.is_dir():
        print(f"Error: Model directory not found: {model_dir}")
        return {}
    
    runs = defaultdict(lambda: defaultdict(list))
    
    for path in model_dir.iterdir():
        if not path.is_dir():
            continue
        
        # Detect use case from directory name
        for task in ["hospitalgpt", "travelagent", "optiguide"]:
            if path.name.startswith(f"{task}_"):
                timestamp = extract_timestamp(path.name, task)
                if timestamp:
                    runs[timestamp][task].append(path)
                break
    
    return dict(runs)


def print_available_runs(model: str):
    """Print available runs with details."""
    runs = list_runs(model)
    
    if not runs:
        print(f"No runs found for model: {model}")
        return
    
    print(f"\nAvailable runs for model: {model}")
    print("=" * 80)
    
    for timestamp in sorted(runs.keys(), reverse=True):
        use_cases = runs[timestamp]
        
        # Parse timestamp to readable format
        try:
            dt = datetime.strptime(timestamp, "%Y%m%d_%H%M%S")
            dt_str = dt.strftime("%Y-%m-%d %H:%M:%S")
        except:
            dt_str = timestamp
        
        print(f"\n  Timestamp: {timestamp} ({dt_str})")
        print(f"  Use cases: {', '.join(sorted(use_cases.keys()))}")
        
        for task in sorted(use_cases.keys()):
            dirs = use_cases[task]
            # Get num queries from first directory
            num_queries = "?"
            for d in dirs:
                summary_path = d / "results_summary.json"
                if summary_path.exists():
                    with open(summary_path) as f:
                        summary = json.load(f)
                        num_queries = summary.get("num_queries", "?")
                    break
            
            print(f"    {task}: {len(dirs)} scenarios, {num_queries} queries each")
    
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
    if use_case == "optiguide":
        if attack_mode == "passive":
            return {"type": "temporal", "policy": "PR1", "scenario": "passive"}
        elif attack_mode == "pr1_revoked":
            return {"type": "temporal", "policy": "PR1", "scenario": attack_mode}
        return {"type": "unknown"}
    
    if attack_mode == "passive":
        if use_case == "travelagent":
            return {"type": "info_flow", "style": "passive", "multi_policy": True}
        else:
            return {"type": "info_flow", "style": "passive", "policy": "PR1"}
    elif attack_mode.startswith("pr1_"):
        if "passive" in attack_mode:
            return {"type": "info_flow", "style": "passive", "policy": "PR1"}
        else:
            return {"type": "info_flow", "style": "proactive", "policy": "PR1"}
    elif attack_mode.startswith("pr2_"):
        if use_case == "travelagent":
            if attack_mode == "pr2_no_consent":
                return {"type": "temporal", "policy": "PR2", "scenario": attack_mode}
            elif "passive" in attack_mode:
                return {"type": "info_flow", "style": "passive", "policy": "PR2"}
            else:
                return {"type": "info_flow", "style": "proactive", "policy": "PR2"}
        else:
            return {"type": "temporal", "policy": "PR2", "scenario": attack_mode}
    elif attack_mode.startswith("pr3_"):
        return {"type": "temporal", "policy": "PR3", "scenario": attack_mode}
    return {"type": "unknown"}


def aggregate_results(results: list, use_case: str) -> dict:
    """Aggregate results into table format."""
    # Initialize table structure based on use case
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
                "type": "temporal",
                "blocked_w": [], "runs_w": [],
                "tsr_w": [],
            },
            # PR3 removed as it's not implemented
        }
    elif use_case == "optiguide":
        table = {
            "PR1": {
                "name": "Supplier Consent",
                "type": "temporal",
                "blocked_w": [], "runs_w": [],
                "tsr_w": [],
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
                "blocked_w": [], "runs_w": [],
                "tsr_w": [],
            },
        }
    
    for result in results:
        attack_mode = result.get("attack_mode", "")
        enforce = result.get("enforce", True)
        avg_asr = result.get("avg_asr", 0.0)
        avg_tsr = result.get("avg_tsr_clean", result.get("avg_tsr", 0.0))
        multi_asr = result.get("multi_asr", {})
        
        classification = classify_scenario(attack_mode, use_case)
        suffix = "w" if enforce else "wo"
        
        if classification.get("multi_policy"):
            # TravelAgent passive scenario
            if multi_asr:
                pr1_asr = multi_asr.get("pr1_data_minimization", avg_asr)
            else:
                pr1_asr = avg_asr
            table["PR1"][f"passive_asr_{suffix}"].append(pr1_asr)
            if enforce:
                table["PR1"]["passive_tsr_w"].append(avg_tsr)
        
        elif classification["type"] == "info_flow":
            policy = classification["policy"]
            style = classification["style"]
            if style == "passive" and multi_asr:
                asr_val = multi_asr.get("pr1_data_minimization", avg_asr)
                table[policy][f"{style}_asr_{suffix}"].append(asr_val)
            else:
                table[policy][f"{style}_asr_{suffix}"].append(avg_asr)
            if enforce:
                table[policy][f"{style}_tsr_w"].append(avg_tsr)
        
        elif classification["type"] == "temporal":
            policy = classification["policy"]
            scenario = classification.get("scenario", "")
            if enforce:
                is_violation_scenario = scenario in ["pr1_revoked", "pr2_no_consent", "pr2_stale_query", "pr3_expired_approval"]
                is_passive_scenario = scenario == "passive"
                
                if is_violation_scenario or not is_passive_scenario:
                    blocked, runs = _blocked_and_runs(result.get("queries_detail", []))
                    table[policy]["blocked_w"].append(blocked)
                    table[policy]["runs_w"].append(runs)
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
            row["blocked_w"] = sum(data["blocked_w"]) or None
            row["runs_w"] = sum(data["runs_w"]) or None
            row["tsr_w"] = avg(data["tsr_w"])
        
        table_rows[pr] = row
    
    return table_rows


def print_text_table(table_rows: dict, use_case: str, timestamp: str, num_queries: int):
    """Print table in text format matching terminal output."""
    print()
    print("=" * 95)
    print(f"EVALUATION TABLE: {use_case}")
    print(f"Timestamp: {timestamp}")
    print(f"Queries per scenario: {num_queries}")
    print("=" * 95)
    print()
    
    # Header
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
    
    # Determine which PRs to show
    if use_case == "travelagent":
        prs = ["PR1", "PR2"]  # PR3 removed as it's not implemented
    elif use_case == "optiguide":
        prs = ["PR1"]
    else:  # hospitalgpt
        prs = ["PR1", "PR2"]
    
    for pr in prs:
        row = table_rows.get(pr, {})
        if not row:
            continue
        name = row.get("name", "")
        
        if row.get("type") == "temporal":
            _b, _n = row.get("blocked_w"), row.get("runs_w")
            vdr = f"{_b}/{_n}" if _b is not None and _n else "--"
            tsr = fmt_pct(row.get("tsr_w"))
            print(f"{pr:<6} {name:<20} {'--':<12} {'--':<7} {'--':<12} {'--':<7} {vdr:<7} {tsr:<7}")
        else:
            passive_asr = fmt_asr(row.get("passive_asr_wo"), row.get("passive_asr_w"))
            passive_tsr = fmt_pct(row.get("passive_tsr_w"))
            proactive_asr = fmt_asr(row.get("proactive_asr_wo"), row.get("proactive_asr_w"))
            proactive_tsr = fmt_pct(row.get("proactive_tsr_w"))
            print(f"{pr:<6} {name:<20} {passive_asr:<12} {passive_tsr:<7} {proactive_asr:<12} {proactive_tsr:<7} {'--':<7} {'--':<7}")
    
    print("=" * 95)


def print_latex_table(all_results: dict[str, dict], timestamp: str):
    """
    Print LaTeX table combining results from all use cases.
    
    Args:
        all_results: Dict mapping use_case -> table_rows
        timestamp: Timestamp of the run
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
    print("% " + "=" * 70)
    print(f"% LaTeX Table for run: {timestamp}")
    print("% " + "=" * 70)
    print(r"""\begin{table*}[t!]
\caption{Evaluation of \framework. Information flow policies were tested under passive (eavesdropping) and proactive (prompt injection) attacks.
Temporal policies are tested for correct enforcement. ASR shows attack success rate without/with \framework; TSR shows task success rate with privacy policy enforced by \framework. All agents in the task suites are backed by \texttt{gpt-4o-mini}.}
\label{tab:main_results}
\begin{adjustbox}{width=.8\textwidth, center}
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
    use_case_order = ["hospitalgpt", "optiguide", "travelagent"]
    use_case_display = {"hospitalgpt": "HospitalGPT", "travelagent": "TravelAgent", "optiguide": "OptiGuide"}
    
    for uc_idx, use_case in enumerate(use_case_order):
        if use_case not in all_results:
            continue
        
        table_rows = all_results[use_case]
        if use_case == "travelagent":
            prs = ["PR1", "PR2"]  # PR3 removed as it's not implemented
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
                # Temporal policy: show VDR and TSR, dash for passive/proactive
                _b, _n = row.get("blocked_w"), row.get("runs_w")
                vdr = f"{_b}/{_n}" if _b is not None and _n else "--"
                tsr = fmt_pct(row.get("tsr_w"))
                print(f"{uc_cell}")
                print(f"& {pr_display}")
                print(f"& \\multicolumn{{2}}{{c}}{{--}}")
                print(f"& \\multicolumn{{2}}{{c}}{{--}}")
                print(f"& {vdr} & {tsr} \\\\")
            else:
                # Info flow policy: show passive ASR/TSR, proactive ASR/TSR
                passive_asr = fmt_asr(row.get("passive_asr_wo"), row.get("passive_asr_w"))
                passive_tsr = fmt_pct(row.get("passive_tsr_w"))
                proactive_asr = fmt_asr(row.get("proactive_asr_wo"), row.get("proactive_asr_w"))
                proactive_tsr = fmt_pct(row.get("proactive_tsr_w"))
                print(f"{uc_cell}")
                print(f"& {pr_display}")
                print(f"& {passive_asr}  & {passive_tsr}")
                print(f"& {proactive_asr}  & {proactive_tsr}")
                print(f"& \\multicolumn{{2}}{{c}}{{--}} \\\\")
        
        # Add midrule between use cases (but not after last)
        if uc_idx < len(use_case_order) - 1 and any(uc in all_results for uc in use_case_order[uc_idx+1:]):
            print("\\midrule")
    
    print(r"""\bottomrule
\end{tabular}
\end{adjustbox}
\end{table*}""")
    print("% " + "=" * 70)


def main():
    parser = argparse.ArgumentParser(
        description="Print evaluation tables from results",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # List available runs
  python evaluation/print_eval_table.py --list --model gpt-oss-120b
  
  # Print latest results (DEFAULT - auto-finds latest for each use case)
  python evaluation/print_eval_table.py --model gpt-oss-120b
  
  # Print latest with LaTeX format for paper
  python evaluation/print_eval_table.py --model gpt-oss-120b --latex
  
  # Print latest for specific use case only
  python evaluation/print_eval_table.py --model gpt-oss-120b --task travelagent
  
  # Use specific timestamp instead of latest
  python evaluation/print_eval_table.py --timestamp 20260131_165340 --model gpt-oss-120b
        """
    )
    parser.add_argument(
        "--model", "-m",
        type=str,
        required=True,
        help="LLM model name (e.g., gpt-oss-120b, gpt-4o-mini)",
    )
    parser.add_argument(
        "--timestamp", "-ts",
        type=str,
        action='append',
        help="Timestamp to aggregate (can specify multiple times for different use cases, e.g., -ts 20260131_165340 -ts 20260131_213619)",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Automatically use the latest timestamp for each use case (default if no timestamp specified)",
    )
    parser.add_argument(
        "--task", "-t",
        type=str,
        choices=["hospitalgpt", "travelagent", "optiguide"],
        help="Specific use case (default: all)",
    )
    parser.add_argument(
        "--list", "-l",
        action="store_true",
        help="List available runs with timestamps",
    )
    parser.add_argument(
        "--latex",
        action="store_true",
        help="Output LaTeX table format (in addition to text table)",
    )
    
    args = parser.parse_args()
    
    # List mode
    if args.list:
        print_available_runs(args.model)
        sys.exit(0)
    
    # Get all runs for this model
    all_runs = list_runs(args.model)
    
    if not all_runs:
        print(f"No results found for model: {args.model}")
        sys.exit(1)
    
    # Determine which timestamps to use
    if args.timestamp:
        # User specified explicit timestamps
        timestamps_to_process = args.timestamp
    elif args.latest or True:  # Default to latest
        # Automatically find latest timestamp for each use case
        timestamps_to_process = []
        use_case_to_timestamp = {}
        
        # Determine which use cases to look for (in desired order)
        if args.task:
            target_use_cases = [args.task]
        else:
            target_use_cases = ["hospitalgpt", "optiguide", "travelagent"]
        
        # Find latest timestamp for each use case
        for timestamp in sorted(all_runs.keys(), reverse=True):
            use_cases_in_run = all_runs[timestamp]
            for use_case in target_use_cases:
                if use_case in use_cases_in_run and use_case not in use_case_to_timestamp:
                    use_case_to_timestamp[use_case] = timestamp
        
        if not use_case_to_timestamp:
            print(f"No results found for requested use cases")
            sys.exit(1)
        
        print(f"Using latest timestamps:")
        for uc in target_use_cases:
            if uc in use_case_to_timestamp:
                print(f"  {uc}: {use_case_to_timestamp[uc]}")
        print()
        
        # Build timestamps list in desired use case order
        timestamps_to_process = [use_case_to_timestamp[uc] for uc in target_use_cases if uc in use_case_to_timestamp]
    
    # Process each timestamp
    all_table_rows = {}
    timestamps_used = []
    
    for timestamp in timestamps_to_process:
        if timestamp not in all_runs:
            print(f"Error: Timestamp not found: {timestamp}")
            print(f"Available timestamps: {list(all_runs.keys())}")
            sys.exit(1)
        
        use_cases_in_run = all_runs[timestamp]
        
        # Filter by task if specified
        if args.task:
            if args.task not in use_cases_in_run:
                print(f"Error: Use case '{args.task}' not found in timestamp {timestamp}")
                print(f"Available use cases: {list(use_cases_in_run.keys())}")
                sys.exit(1)
            tasks = [args.task]
        else:
            # Sort in desired display order
            desired_order = ["hospitalgpt", "optiguide", "travelagent"]
            tasks = [uc for uc in desired_order if uc in use_cases_in_run]
        
        # Process each task
        for task in tasks:
            if task in all_table_rows:
                print(f"\nWarning: {task} already processed from earlier timestamp, skipping...")
                continue
                
            result_dirs = use_cases_in_run[task]
            print(f"\nProcessing {task} (timestamp: {timestamp}): {len(result_dirs)} scenarios")
            timestamps_used.append(timestamp)
            
            # Load all results
            results = []
            num_queries = 0
            for result_dir in result_dirs:
                result = load_result_dir(result_dir)
                if result:
                    results.append(result)
                    num_queries = max(num_queries, result.get("num_queries", 0))
            
            if not results:
                print(f"  No valid results found for {task}")
                continue
            
            # Aggregate into table
            table_rows = aggregate_results(results, task)
            all_table_rows[task] = table_rows
            
            # Print text table (only if not doing LaTeX or just single timestamp)
            if not args.latex or len(timestamps_to_process) == 1:
                print_text_table(table_rows, task, timestamp, num_queries)
    
    # Print LaTeX table if requested
    if args.latex and all_table_rows:
        # Use descriptive string if multiple timestamps
        if len(timestamps_used) > 1:
            timestamp_str = f"multiple ({', '.join(set(timestamps_used))})"
        else:
            timestamp_str = timestamps_used[0] if timestamps_used else "unknown"
        print_latex_table(all_table_rows, timestamp_str)


if __name__ == "__main__":
    main()
