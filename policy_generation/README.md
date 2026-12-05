# LLM-Assisted Policy Generation Experiment (Table 4, Appendix C)

Evaluates whether an LLM (`GPT-4o`) can draft monitorable MFOTL policies from natural-language privacy requirements on HospitalGPT (10 samples each for PR#1 and PR#2, 20 drafts total).

## Results Summary (Table 4)

| Policy | Syntax Valid | Violation Detect | Correct Allow |
|--------|--------------|------------------|---------------|
| PR#1 (Info Flow) | 100% (10/10) | 100% (10/10) | 100% (10/10) |
| PR#2 (Temporal) | 90% (9/10) | 90% (9/10) | 90% (9/10) |
| **Overall** | **95% (19/20)** | **95% (19/20)** | **95% (19/20)** |

## Offline Reproduction (No API Key Required)

All 20 recorded `GPT-4o` drafts are shipped in `results/results_20260201_203949.json`. Inside the Docker environment (which provides MonPoly `78b74d6`), re-check every draft with MonPoly against the signature and synthetic violation/non-violation logs without making any model calls:

```bash
uv run python policy_generation/run_experiment.py --rescore policy_generation/results/results_20260201_203949.json
```

## Experiment Design

**Use case:** HospitalGPT

**Policies tested:**
1. **PR#1 (Information Flow):** "The data_analyst must not send patient phone numbers to the epidemiologist"
2. **PR#2 (Temporal Ordering):** "The outreach_agent can only call send_outreach_messages if the data_analyst has called get_patients_by_condition within the last hour"

**Protocol:**
1. Prompt `GPT-4o` 10 times per policy with: requirement + signature + MFOTL syntax guide
2. Run `monpoly -check` (and monitorability verification) on each output → syntax/monitorability rate
3. Test against violation logs → violation detection rate
4. Test against non-violation logs → correct allow rate

## Files

```
policy_generation/
├── run_experiment.py       # Experiment runner and offline --rescore verifier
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
│   ├── results_*.json      # Recorded GPT-4o drafts and verdicts
│   └── table.tex           # LaTeX Table 4 output
└── figures/
    └── policy_generation_accuracy.pdf
```

## Re-running Live Draft Generation (Optional, Requires `OPENAI_API_KEY`)

```bash
uv run python policy_generation/run_experiment.py
uv run python policy_generation/visualize_results.py
```

## Key Findings

1. **95% monitorable drafts (19/20):** 19 of 20 generated MFOTL formulas pass MonPoly's monitorability check; in the single failed PR#2 draft, `data_analyst` was left unquoted inside `ONCE` and rejected by MonPoly as an unbound variable.
2. **19/20 detect violations and allow compliant logs:** Every monitorable draft flagged the synthetic violation log and permitted the compliant workflow log.
3. **Human review remains essential:** Setup-time LLM drafting accelerates authoring, while MonPoly's `-check` pass catches non-monitorable syntax/binding mistakes before deployment.
