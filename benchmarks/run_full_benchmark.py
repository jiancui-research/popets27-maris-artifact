#!/usr/bin/env python3
"""
Full Benchmark Suite Runner

Runs overhead benchmarks for all use cases with multiple LLMs and generates
a summary report.

Usage:
    uv run python benchmarks/run_full_benchmark.py
    uv run python benchmarks/run_full_benchmark.py --runs 5
    uv run python benchmarks/run_full_benchmark.py --llms gpt-4o-mini
    uv run python benchmarks/run_full_benchmark.py --use-cases hospitalgpt
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
RESULTS_DIR = PROJECT_ROOT / "benchmarks" / "results"


def run_benchmark(use_case: str, llm: str, runs: int, output_path: str) -> dict | None:
    """Run a single benchmark configuration."""
    cmd = [
        "uv", "run", "python", "benchmarks/bench_overhead.py",
        "--use-case", use_case,
        "--llm", llm,
        "--runs", str(runs),
        "--mode", "both",
        "--output", output_path,
    ]

    print(f"\n{'='*70}")
    print(f"Running: {use_case} with {llm} ({runs} runs)")
    print(f"Output: {output_path}")
    print(f"{'='*70}\n")

    try:
        result = subprocess.run(
            cmd,
            cwd=PROJECT_ROOT,
            timeout=600 * runs,  # 10 min per run max
        )

        if result.returncode != 0:
            print(f"WARNING: Benchmark exited with code {result.returncode}")
            return None

        # Load and return results
        if os.path.exists(output_path):
            with open(output_path) as f:
                return json.load(f)
        return None

    except subprocess.TimeoutExpired:
        print(f"ERROR: Benchmark timed out")
        return None
    except Exception as e:
        print(f"ERROR: {e}")
        return None


def generate_report(all_results: dict, output_path: str):
    """Generate a summary report from all benchmark results."""

    report_lines = []
    report_lines.append("=" * 80)
    report_lines.append("FULL BENCHMARK REPORT")
    report_lines.append(f"Generated: {datetime.now().isoformat()}")
    report_lines.append("=" * 80)

    # Summary table header
    report_lines.append("\n## SUMMARY TABLE\n")
    report_lines.append(f"{'Use Case':<15} {'LLM':<15} {'Runs':<6} {'Formal (s)':<20} {'Vanilla (s)':<20} {'Overhead':<12} {'Turns':<10}")
    report_lines.append("-" * 100)

    summary_data = []

    for key, result in all_results.items():
        if result is None:
            continue

        use_case, llm = key.split("_", 1)
        metadata = result.get("metadata", {})
        formal_summary = result.get("formal_summary", {})
        vanilla_summary = result.get("vanilla_summary", {})
        comparison = result.get("comparison", {})

        num_runs = metadata.get("num_formal_successful", 0)

        # Formal stats
        formal_mean = formal_summary.get("avg_total_time_s", 0)
        formal_std = formal_summary.get("std_total_time_s", 0)
        formal_turns = formal_summary.get("avg_turns", 0)

        # Vanilla stats
        vanilla_mean = vanilla_summary.get("avg_total_time_s", 0)
        vanilla_std = vanilla_summary.get("std_total_time_s", 0)
        vanilla_turns = vanilla_summary.get("avg_turns", 0)

        # Overhead
        overhead_pct = comparison.get("overhead_vs_vanilla_pct", 0)
        enforcement_pct = formal_summary.get("avg_overhead_pct", 0)

        formal_str = f"{formal_mean:.1f} ± {formal_std:.1f}"
        vanilla_str = f"{vanilla_mean:.1f} ± {vanilla_std:.1f}"
        overhead_str = f"{overhead_pct:+.1f}%"
        turns_str = f"{formal_turns:.0f} / {vanilla_turns:.0f}"

        report_lines.append(f"{use_case:<15} {llm:<15} {num_runs:<6} {formal_str:<20} {vanilla_str:<20} {overhead_str:<12} {turns_str:<10}")

        summary_data.append({
            "use_case": use_case,
            "llm": llm,
            "num_runs": num_runs,
            "formal_mean": formal_mean,
            "formal_std": formal_std,
            "vanilla_mean": vanilla_mean,
            "vanilla_std": vanilla_std,
            "overhead_pct": overhead_pct,
            "enforcement_pct": enforcement_pct,
            "formal_turns": formal_turns,
            "vanilla_turns": vanilla_turns,
        })

    report_lines.append("-" * 100)

    # Detailed breakdown per config
    report_lines.append("\n\n## DETAILED BREAKDOWN\n")

    for key, result in all_results.items():
        if result is None:
            continue

        use_case, llm = key.split("_", 1)
        metadata = result.get("metadata", {})
        formal_summary = result.get("formal_summary", {})
        comparison = result.get("comparison", {})

        report_lines.append(f"\n### {use_case.upper()} + {llm}")
        report_lines.append("-" * 40)

        report_lines.append(f"  Runs: {metadata.get('num_formal_successful', 0)}/{metadata.get('num_formal_runs', 0)} successful")
        report_lines.append(f"  Formal time:      {formal_summary.get('avg_total_time_s', 0):.2f}s (std: {formal_summary.get('std_total_time_s', 0):.2f})")
        report_lines.append(f"  Vanilla time:     {result.get('vanilla_summary', {}).get('avg_total_time_s', 0):.2f}s")
        report_lines.append(f"  Overhead vs vanilla: {comparison.get('overhead_vs_vanilla_pct', 0):+.1f}%")
        report_lines.append(f"  Enforcement overhead: {formal_summary.get('avg_overhead_pct', 0):.1f}% of formal time")
        report_lines.append(f"  Avg turns (formal/vanilla): {formal_summary.get('avg_turns', 0):.0f} / {result.get('vanilla_summary', {}).get('avg_turns', 0):.0f}")
        report_lines.append(f"  Avg LLM calls: {formal_summary.get('avg_llm_calls', 0):.1f}")
        report_lines.append(f"  Avg retries: {formal_summary.get('avg_retry_calls', 0):.1f}")
        report_lines.append(f"  Avg enforcer checks: {formal_summary.get('avg_enforcer_checks', 0):.0f}")
        report_lines.append(f"  Avg subprocess calls: {formal_summary.get('avg_subprocess_calls', 0):.0f}")
        report_lines.append(f"  Avg subprocess time: {formal_summary.get('avg_subprocess_ms', 0):.1f}ms")

    # Key findings
    report_lines.append("\n\n## KEY FINDINGS\n")

    if summary_data:
        # Find best/worst overhead
        sorted_by_overhead = sorted(summary_data, key=lambda x: x["overhead_pct"])
        best = sorted_by_overhead[0]
        worst = sorted_by_overhead[-1]

        report_lines.append(f"- Lowest overhead:  {best['use_case']} + {best['llm']} ({best['overhead_pct']:+.1f}%)")
        report_lines.append(f"- Highest overhead: {worst['use_case']} + {worst['llm']} ({worst['overhead_pct']:+.1f}%)")

        # Average enforcement overhead
        avg_enforcement = sum(d["enforcement_pct"] for d in summary_data) / len(summary_data)
        report_lines.append(f"- Average enforcement overhead: {avg_enforcement:.1f}% of formal time")

    report_lines.append("\n" + "=" * 80)

    # Write report
    report_text = "\n".join(report_lines)
    print(report_text)

    with open(output_path, "w") as f:
        f.write(report_text)

    print(f"\nReport saved to: {output_path}")

    # Also save as JSON
    json_path = output_path.replace(".txt", ".json")
    with open(json_path, "w") as f:
        json.dump({
            "generated": datetime.now().isoformat(),
            "summary": summary_data,
            "raw_results": {k: v for k, v in all_results.items() if v is not None},
        }, f, indent=2)
    print(f"JSON saved to: {json_path}")


def main():
    parser = argparse.ArgumentParser(description="Run full benchmark suite")
    parser.add_argument(
        "--runs",
        type=int,
        default=10,
        help="Number of runs per configuration (default: 10)",
    )
    parser.add_argument(
        "--llms",
        nargs="+",
        default=["gpt-4o-mini", "gpt-oss-120b"],
        help="LLMs to benchmark (default: gpt-4o-mini gpt-oss-120b)",
    )
    parser.add_argument(
        "--use-cases",
        nargs="+",
        default=["hospitalgpt", "travelagent"],
        help="Use cases to benchmark (default: hospitalgpt travelagent)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Output directory (default: benchmarks/results/<timestamp>)",
    )
    args = parser.parse_args()

    # Create output directory
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if args.output_dir:
        output_dir = Path(args.output_dir)
    else:
        output_dir = RESULTS_DIR / f"full_benchmark_{timestamp}"
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Output directory: {output_dir}")
    print(f"LLMs: {args.llms}")
    print(f"Use cases: {args.use_cases}")
    print(f"Runs per config: {args.runs}")
    print(f"Total benchmark runs: {len(args.llms) * len(args.use_cases) * args.runs * 2}")  # *2 for formal+vanilla

    all_results = {}

    for use_case in args.use_cases:
        for llm in args.llms:
            key = f"{use_case}_{llm}"
            output_path = str(output_dir / f"{key}.json")

            result = run_benchmark(use_case, llm, args.runs, output_path)
            all_results[key] = result

    # Generate report
    report_path = str(output_dir / "report.txt")
    generate_report(all_results, report_path)

    print("\n" + "=" * 70)
    print("BENCHMARK COMPLETE")
    print(f"Results: {output_dir}")
    print("=" * 70)


if __name__ == "__main__":
    main()
