# Baseline comparison adapters

This directory contains the GuardAgent and ShieldAgent adapters and the natural-language replay harness used to produce the guardrail comparison in **Table 3** (§6.6) and **Tables 11 and 12** (Appendix L) of the paper.

## Reproducing the published baseline numbers (offline)

No API key, network access, or third-party packages are needed. The ten-repetition recorded guardrail checks (15,180 checks across 759 turns) and the ten-repetition NL-policy workflows (2,400 workflows) are bundled under `evaluation/baseline_10/`. Run from the repository root:

```bash
python3 evaluation/baseline_10/scripts/reproduce.py
```

Or run `python3 reproduce_artifact.py` at the repository root, which runs this step alongside all other paper-claim checks and compares the recomputed FNR, FPR, accuracy, detailed counts, and per-check costs in `evaluation/results/baseline_summary.json` against the published paper tables.

## What is here

| Path | Contents |
|---|---|
| `nl_traces/` | The natural-language evaluation harness: scenario definitions, trace generation, compliance oracle, and live replay driver (`replay.py`). |
| `guardagent/` | Our GuardAgent adapter (`real_enforcer.py`, `enforcer.py`). |
| `shieldagent/` | Our ShieldAgent adapter and ASPM rule specifications. |
| `noop/` | Pass-through enforcer used for unprotected baseline runs. |

Every file here is ours. Upstream GuardAgent is **not** redistributed because its repository carries no license; see below if you want to run new live GuardAgent checks.

## Running new live guardrail checks (optional, requires `OPENAI_API_KEY`)

Re-executing the LLM-based guardrails against natural-language conversations requires an API key (`OPENAI_API_KEY`) and the pinned Python environment (`uv sync --frozen --all-extras`):

```bash
uv run python baselines/nl_traces/replay.py --system shieldagent --seeds 1
uv run python baselines/nl_traces/replay.py --system guardagent --seeds 1   # requires upstream fetch below
```

- **ShieldAgent** runs as shipped. Its two verification functions are inlined in `shieldagent/enforcer.py` with attribution (MIT license, `BillChan226/ShieldAgent`, commit `7f02c71`).
- **GuardAgent** requires fetching its upstream repository into `baselines/guardagent/vendored/` at the pinned commit:

```bash
git clone https://github.com/guardagent/code baselines/guardagent/vendored
git -C baselines/guardagent/vendored checkout eb8797f
```

`guardagent/real_enforcer.py` imports upstream `prompts_guard` and `tools` directly so that GuardAgent's own prompt templates and `CheckAccess` routine execute unchanged.

## Metrics

In **Table 3** and **Table 11**, FNR is the fraction of violating recorded turns incorrectly allowed, FPR is the fraction of compliant recorded turns incorrectly blocked, and accuracy is the fraction of returned decisions matching the labels. Checks returning no valid decision (305 for GuardAgent, 14 for ShieldAgent across 10 repetitions) are retained and reported explicitly outside classification denominators.
