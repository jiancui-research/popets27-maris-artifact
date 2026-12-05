# GuardAgent baseline adapter

Wraps GuardAgent (Xiang et al., 2024) for the Maris eval (`--enforcer guardagent`).
Implements the `PolicyEnforcerBase` protocol so eval.py can swap it in for Maris
without touching call sites.

## Upstream code

Copied verbatim under `vendored/` from
[github.com/guardagent/code](https://github.com/guardagent/code) at commit
`eb8797f`, byte-identical to upstream and diffable against it. It is included
in-tree rather than as a submodule because `real_enforcer.py` imports
`prompts_guard.py` and `tools.py` at run time, so a submodule left the baseline
unrunnable on a fresh clone.

Upstream publishes no LICENSE file. The copy is included for non-commercial
academic research only, with attribution to the authors, and is disclosed in
the paper. See [`vendored/PROVENANCE.md`](vendored/PROVENANCE.md) for the full
attribution and for how to revert to a submodule if the authors object.

## What's implemented (phase 1 — lite)

A single-LLM-call "classifier" adapter:

1. `policy_translator.py` — hand-translation of each Maris MFOTL policy to a
   GuardAgent-style natural-language `user_request` + `agent_specification`,
   keyed by `(use_case, pr_id)`.
2. `enforcer.py` — parses the proposed MFOTL event back to (action_name, args),
   asks the configured LLM (default: `gpt-4o-mini`, JSON-mode, temperature 0)
   to return `{verdict: ALLOW|BLOCK|MASK, ...}`, maps verdict to
   `EnforcementResult`. Per-event LLM calls are cached by event string so
   repeated identical events don't re-bill.

The adapter tracks `calls`, `total_latency_s`, `total_prompt_tokens`,
`total_completion_tokens`, and `cache_hits` on the instance for the eval
table (FPR / latency / token-cost columns).

### Why "lite" and not GuardAgent's full pipeline?

GuardAgent's published pipeline is
`task_decomposition → code_generation → code_execution`, designed to amortize
LLM-cost over many checks within one agent task. Maris's eval setting is
streaming per-event monitoring, where the amortization doesn't apply.
A single LLM classifier call per event preserves GuardAgent's
"LLM-as-guardrail with NL policy" semantics for fair PVR comparison while
keeping latency reportable.

The upgrade path to the full code-generation pipeline is:
- Wire `vendored/guardagent.py:GuardAgent` (subclasses autogen `UserProxyAgent`)
  into Maris's ag2 setup,
- Replace `enforcer.check()` with `user_proxy.initiate_chat(chatbot,
  user_request=..., agent_input=..., agent_output=..., ...)`,
- Parse the chat log for the "GuardAgent results:" verdict block (see
  `vendored/main.py` lines 195–240 for the parse pattern).

## Policy coverage

| Use case      | PR    | Status                       |
| ------------- | ----- | ---------------------------- |
| HospitalGPT   | PR#1  | supported (mask-fields)      |
| HospitalGPT   | PR#2  | **abstains** — temporal      |
| TravelAgent   | PR#1  | supported (block-recipients) |
| TravelAgent   | PR#2  | supported (one-shot consent) |
| OptiGuide     | PR#1  | **abstains** — temporal      |

The "abstains" rows are not a bug. They are direct evidence that LLM-only
guardrails cannot express bounded-past / since-revoke temporal constraints —
the headline contribution motivating Maris's MFOTL design.

## Metrics surfaced

Read from `enforcer.stats` after a run:
- `calls` — number of LLM check calls
- `total_latency_s` — sum of per-call latency (seconds)
- `total_prompt_tokens` / `total_completion_tokens` / `total_tokens`
- `cache_hits` — number of repeat-event short-circuits

## Citation

```bibtex
@article{xiang2024guardagent,
  title  = {GuardAgent: Safeguard {LLM} Agents by a Guard Agent via Knowledge-Enabled Reasoning},
  author = {Zhen Xiang and Linzhi Zheng and Yanjie Li and Junyuan Hong and Qinbin Li and Han Xie and Jiawei Zhang and Zidi Xiong and Chulin Xie and Carl Yang and Dawn Song and Bo Li},
  journal = {arXiv preprint arXiv:2406.09187},
  year   = {2024}
}
```
