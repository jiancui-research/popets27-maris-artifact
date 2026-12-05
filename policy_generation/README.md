# LLM-Assisted Policy Generation Experiment

Evaluates whether LLMs can reliably generate MFOTL policies from natural language requirements.

## Results Summary

| Policy | Syntax Valid | Violation Detect | Correct Allow |
|--------|--------------|------------------|---------------|
| PR#1 (Info Flow) | 100% | 100% | 100% |
| PR#2 (Temporal) | 100% | 100% | 90% |
| **Overall** | **100%** | **100%** | **95%** |

## Experiment Design

**Use case:** HospitalGPT

**Policies tested:**
1. **PR#1 (Information Flow):** "The data_analyst must not send patient phone numbers to the epidemiologist"
2. **PR#2 (Temporal Ordering):** "The outreach_agent can only call send_outreach_messages if the data_analyst has called get_patients_by_condition within the last hour"

**Protocol:**
1. Prompt GPT-4o 10 times per policy with: requirement + signature + MFOTL syntax guide
2. Run `monpoly -check` on each output → syntax validity rate
3. Test against violation logs → detection rate
4. Test against non-violation logs → correct allow rate

## Files

```
policy_generation/
├── run_experiment.py       # Main experiment script
├── visualize_results.py    # Generate LaTeX table and figures
├── inputs/
│   ├── hospitalgpt.sig     # Signature file (predicates)
│   └── mfotl_guide.txt     # MFOTL syntax reference for LLM
├── ground_truth/
│   └── policies.yaml       # Human-written ground truth
├── violation_logs/
│   ├── pr1_violation.log       # Phone sent to epidemiologist
│   ├── pr1_non_violation.log   # Valid workflow
│   ├── pr2_violation.log       # Outreach without recent query
│   └── pr2_non_violation.log   # Valid workflow with recent query
├── results/
│   ├── results_*.json      # Experiment results
│   └── table.tex           # LaTeX table output
└── figures/
    └── policy_generation_accuracy.pdf
```

## Running

```bash
cd "$(git rev-parse --show-toplevel)"

# Run experiment
uv run python policy_generation/run_experiment.py

# Visualize results
uv run python policy_generation/visualize_results.py
```

## Key Findings

1. **100% syntax validity**: LLM reliably generates syntactically correct MFOTL
2. **100% violation detection**: All policies correctly detect violations
3. **95% correct allow**: Minor errors in quoting (i.e., `data_analyst` vs `"data_analyst"`)
4. **Explicit requirements help**: Specifying exact agent and predicate names improves accuracy
