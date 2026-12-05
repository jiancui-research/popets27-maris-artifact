#!/usr/bin/env python3
"""
Visualize Policy Generation Experiment Results

Generates:
- LaTeX table for paper
- Bar chart visualization
"""

import json
import glob
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np

# Paths
SCRIPT_DIR = Path(__file__).parent
RESULTS_DIR = SCRIPT_DIR / "results"
FIGURES_DIR = SCRIPT_DIR / "figures"

# Publication-quality settings
plt.rcParams['figure.dpi'] = 300
plt.rcParams['savefig.dpi'] = 300
plt.rcParams['font.size'] = 10
plt.rcParams['font.family'] = 'serif'


def load_latest_results() -> dict:
    """Load the most recent results file."""
    result_files = sorted(glob.glob(str(RESULTS_DIR / "results_*.json")), reverse=True)
    if not result_files:
        raise FileNotFoundError("No results found. Run run_experiment.py first.")

    with open(result_files[0]) as f:
        return json.load(f)


def print_latex_table(data: dict):
    """Print LaTeX table for paper."""
    print("\n" + "=" * 70)
    print("LATEX TABLE")
    print("=" * 70)

    latex = r"""\begin{table}[t]
\centering
\caption{LLM-assisted policy generation results using GPT-4o on HospitalGPT policies (10 trials each).}
\label{tab:policy_generation}
\resizebox{\columnwidth}{!}{%
\begin{tabular}{@{}lccc@{}}
\toprule
\textbf{Policy} & \textbf{Syntax Valid} & \textbf{Violation Detect} & \textbf{Correct Allow} \\
\midrule
"""

    total_syntax = 0
    total_detect = 0
    total_allow = 0
    total_trials = 0

    # Short names mapping
    short_names = {
        "pr1_info_flow": "PR\\#1",
        "pr2_temporal": "PR\\#2",
    }

    for policy_id, policy_data in data["policies"].items():
        name = short_names.get(policy_id, policy_id.replace("#", r"\#"))
        syntax_rate = policy_data["syntax_validity_rate"] * 100
        detect_rate = policy_data["violation_detection_rate"] * 100
        allow_rate = policy_data["correct_allow_rate"] * 100

        total_syntax += policy_data["syntax_valid_count"]
        total_detect += policy_data["violation_detected_count"]
        total_allow += policy_data["non_violation_allowed_count"]
        total_trials += len(policy_data["trials"])

        latex += f"{name} & {syntax_rate:.0f}\\% & {detect_rate:.0f}\\% & {allow_rate:.0f}\\% \\\\\n"

    # Add total/average row. Every rate is out of the drafts produced, which is
    # what the per-policy rows above use. Dividing the last two by the number of
    # syntactically valid drafts instead, as this did, reports a different
    # denominator in the same table and hides a draft MonPoly refused: it drops
    # out of the numerator and the denominator together.
    avg_syntax = (total_syntax / total_trials) * 100
    avg_detect = (total_detect / total_trials) * 100 if total_trials > 0 else 0
    avg_allow = (total_allow / total_trials) * 100 if total_trials > 0 else 0

    latex += r"""\midrule
\textbf{Overall} & \textbf{""" + f"{avg_syntax:.0f}" + r"""\%} & \textbf{""" + f"{avg_detect:.0f}" + r"""\%} & \textbf{""" + f"{avg_allow:.0f}" + r"""\%} \\
\bottomrule
\end{tabular}%
}
\end{table}
"""

    print(latex)
    return latex


def print_summary_table(data: dict):
    """Print human-readable summary table."""
    print("\n" + "=" * 70)
    print("SUMMARY TABLE")
    print("=" * 70)
    print(f"Model: {data['metadata']['model']}")
    print(f"Trials per policy: {data['metadata']['num_trials']}")
    print(f"Timestamp: {data['metadata']['timestamp']}")
    print()

    print(f"{'Policy':<35} {'Syntax':<12} {'Detect':<12} {'Allow':<12}")
    print("-" * 70)

    for policy_id, policy_data in data["policies"].items():
        name = policy_data["name"]
        syntax = f"{policy_data['syntax_valid_count']}/{len(policy_data['trials'])}"
        detect = f"{policy_data['violation_detected_count']}/{policy_data['syntax_valid_count']}"
        allow = f"{policy_data['non_violation_allowed_count']}/{policy_data['syntax_valid_count']}"

        print(f"{name:<35} {syntax:<12} {detect:<12} {allow:<12}")

    print("-" * 70)


def create_bar_chart(data: dict):
    """Create bar chart visualization."""
    FIGURES_DIR.mkdir(exist_ok=True)

    policies = []
    syntax_rates = []
    detect_rates = []
    allow_rates = []

    for policy_id, policy_data in data["policies"].items():
        # Shorten names for display
        name = policy_data["name"].replace("PR#1: ", "").replace("PR#2: ", "")
        name = name.replace("Information Flow (Simple)", "Info Flow")
        name = name.replace("Temporal Ordering", "Temporal")
        policies.append(name)

        syntax_rates.append(policy_data["syntax_validity_rate"] * 100)
        detect_rates.append(policy_data["violation_detection_rate"] * 100)
        allow_rates.append(policy_data["correct_allow_rate"] * 100)

    x = np.arange(len(policies))
    width = 0.25

    fig, ax = plt.subplots(figsize=(6, 4))

    bars1 = ax.bar(x - width, syntax_rates, width, label='Syntax Valid', color='#3498db')
    bars2 = ax.bar(x, detect_rates, width, label='Violation Detect', color='#2ecc71')
    bars3 = ax.bar(x + width, allow_rates, width, label='Correct Allow', color='#9b59b6')

    ax.set_ylabel('Success Rate (%)', fontweight='bold')
    ax.set_xlabel('Policy Type', fontweight='bold')
    ax.set_title('LLM Policy Generation Accuracy (GPT-4o)', fontweight='bold')
    ax.set_xticks(x)
    ax.set_xticklabels(policies)
    ax.legend(loc='lower right')
    ax.set_ylim(0, 110)
    ax.grid(axis='y', alpha=0.3, linestyle='--')

    # Add value labels on bars
    for bars in [bars1, bars2, bars3]:
        for bar in bars:
            height = bar.get_height()
            ax.annotate(f'{height:.0f}%',
                       xy=(bar.get_x() + bar.get_width() / 2, height),
                       xytext=(0, 3),
                       textcoords="offset points",
                       ha='center', va='bottom', fontsize=8)

    plt.tight_layout()

    output_path = FIGURES_DIR / "policy_generation_accuracy.pdf"
    plt.savefig(output_path, bbox_inches='tight')
    print(f"\nSaved figure: {output_path}")

    # Also save PNG for quick viewing
    plt.savefig(FIGURES_DIR / "policy_generation_accuracy.png", bbox_inches='tight')
    plt.close()


def main():
    print("=" * 70)
    print("Policy Generation Results Visualization")
    print("=" * 70)

    data = load_latest_results()

    print_summary_table(data)
    latex = print_latex_table(data)
    create_bar_chart(data)

    # Save LaTeX to file
    latex_path = RESULTS_DIR / "table.tex"
    with open(latex_path, 'w') as f:
        f.write(latex)
    print(f"\nSaved LaTeX table: {latex_path}")


if __name__ == "__main__":
    main()
