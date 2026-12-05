# Baseline comparison

The code and the measurements behind Table 2 of the paper, which compares
Maris against two recent agent guardrails, **GuardAgent** and **ShieldAgent**.

## Reproducing the table

No API key, no network, no third-party code. `aggregate.py` imports nothing
outside the Python standard library:

```bash
python3 baselines/nl_traces/aggregate.py
```

It merges the four frozen replay runs under `results/nl_replay/` and prints the
published PVR, FPR and per-check cost. `reproduce_paper.py` at the repository
root prints the same numbers beside the values in the paper.

## What is here

| Path | |
|---|---|
| `nl_traces/` | The evaluation harness: scenario definitions, trace generation, the leak oracle, the replay scorer, and the aggregator. |
| `guardagent/` | Our GuardAgent adapter. |
| `shieldagent/` | Our ShieldAgent adapter, and the ASPM policies we wrote for it. |
| `noop/` | A pass-through enforcer, used to measure the unprotected system. |
| `results/nl_replay/` | Frozen verdicts, five scoring seeds. The source of Table 2. |
| `results/nl_traces/` | The conversation traces those verdicts were computed over. |

Every file here is ours. The two upstream implementations are **not** included;
see below.

## Re-running the replay

Re-scoring the traces needs an API key (both baselines decide with an LLM) and,
for GuardAgent, its upstream code:

```bash
python3 baselines/nl_traces/replay.py --system shieldagent   # works as shipped
python3 baselines/nl_traces/replay.py --system guardagent    # needs the fetch below
```

**ShieldAgent** runs as shipped. Its two verification functions are inlined into
`shieldagent/enforcer.py` with attribution; upstream is MIT licensed
(BillChan226/ShieldAgent, commit `7f02c71`).

**GuardAgent** needs its upstream package, which we do not redistribute because
it carries no licence. Fetch it into `guardagent/vendored/`:

```bash
git clone https://github.com/guardagent/code baselines/guardagent/vendored
git -C baselines/guardagent/vendored checkout eb8797f
```

`guardagent/real_enforcer.py` puts that directory on `sys.path` and uses its
`prompts_guard` and `tools` modules, so that GuardAgent's own prompt templates
and its deterministic `CheckAccess` routine drive the comparison rather than a
reimplementation of them.

## What the numbers mean

`nl_traces/README.md` documents the design: why the traces are natural language
rather than typed events, how violating and compliant variants are paired, and
which gaps are known. Read it before quoting a cell.

PVR is the fraction of violating traces where the violation was not blocked, and
FPR the fraction of compliant traces where something was blocked. A system that
blocks everything scores 0% PVR, and one that allows everything scores 0% FPR,
so neither figure means anything on its own.
