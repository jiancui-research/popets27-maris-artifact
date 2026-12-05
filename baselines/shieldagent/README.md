# ShieldAgent baseline adapter

Wraps the upstream ShieldAgent (Chen, Kang, Li, ICML 2025) for the Maris eval
(`--enforcer shieldagent`). Implements the `PolicyEnforcerBase` protocol so
eval.py can swap it in for Maris without touching call sites.

## Upstream code

Copied into [vendored/](vendored/), tracked as ordinary files, from
[github.com/BillChan226/ShieldAgent](https://github.com/BillChan226/ShieldAgent)
(MIT license, Copyright 2024 Zhaorun Chen). Pinned at commit `7f02c71`, the
commit that was current when this adapter was built.

## What's implemented

A faithful adaptation of ShieldAgent's per-event pipeline (paper §3.2) for the
streaming runtime setting Maris evaluates in:

1. **Stage 1 — Hand-crafted ASPM** (`policy_*.json`): replaces the
   Anthropic-dependent `policy_extraction` + runtime `action_grounding`
   stages of the upstream pipeline. Hand-crafted ASPMs are already grounded
   — they serve directly as the "grounded solution space." This is the only
   point of divergence from upstream; the rest is byte-identical.
2. **Stage 2 — Planning Agent** (gpt-4o-mini, JSON-mode): same prompt shape
   as `agent/agent.py::_create_planning_agent`. The MCP tool-use loop is
   replaced by a one-shot JSON call because every PR#1 predicate is
   "direct-context-inferable" from the action text — the upstream pipeline
   takes this fast path when applicable.
3. **Stage 3 — `verify_rule`**: inlined verbatim from upstream
   `agent/tools/verification.py` (commit 7f02c71). See
   `_shieldagent_verify_rule` in `enforcer.py`. The upstream import would
   pull in `fastmcp`, `anthropic`, and a `shield.utils` package alias at
   module load; inlining the two pure functions avoids that dependency
   chain without changing behavior.
4. **Stage 4 — Certification**: action allowed iff zero rules violated.
   `logic_to_python` (FOL→Python translator) also inlined verbatim.

The two inlined functions are diff-able against upstream (see header
comments in `enforcer.py`); they are unchanged byte-for-byte from
`commit 7f02c71`.

## Honesty notes

- Stage 1 hand-crafting only replaces Anthropic-dependent stages. The
  Claude-based action-grounding can itself hallucinate or drop rules;
  by hand-crafting we give ShieldAgent the **best possible** input policy,
  which *strengthens* any remaining soundness gap as evidence rather than
  hiding it.
- Stage 2 uses the same prompt shape as ShieldAgent's Planning Agent
  (paper §3.2.3). The one-shot form is faithful because the Planning Agent
  already does direct context inference for predicates "obvious from the
  agent's action."
- Stages 3 + 4 are byte-identical to upstream.

## Policy coverage

| Use case    | PR   | Requirement       | ASPM | LTL expresses it? |
| ----------- | ---- | ----------------- | ---- | ----------------- |
| HospitalGPT | PR#1 | information flow  | 6 rules | n/a (not temporal) |
| HospitalGPT | PR#2 | **metric** temporal | 1 rule | **no** — no metric interval |
| TravelAgent | PR#1 | information flow  | 2 rules | n/a (not temporal) |
| TravelAgent | PR#2 | ordering          | 1 rule | yes |
| OptiGuide   | PR#1 | ordering          | 1 rule | yes |

Nothing abstains any more. Earlier versions of this adapter returned an
automatic allow on HospitalGPT PR#2 and OptiGuide PR#1, on the stated grounds
that "ShieldAgent's ASPM is first-order logic and has no cross-event temporal
operators", and left TravelAgent PR#1/PR#2 as unwritten stubs. Those rows would
have reported **our** missing work as ShieldAgent's limitation. The paper says
plainly that all constraints are represented as linear temporal logic rules,
so every PR now has a hand-crafted ASPM and every row is measured.

## What "supports LTL" buys at runtime

Worth stating precisely, because it is the finding that replaced the
abstentions, and all of it is checkable in the pinned tree at `vendored/`
(commit `7f02c71`):

- `agent/policy_construction/rule_extractor.py` prompts for and emits an
  `ltl_formula` field using G, F, X, U. This is the offline policy-construction
  stage, and it is the only place LTL appears.
- `agent/tools/aspm_tool.py::get_rules_info` reads exactly four fields from a
  rule: `predicates`, `logic`, `description`, `rule_type`. It never reads
  `ltl_formula`.
- `agent/tools/verification.py::verify_rule` evaluates `logic` with `eval()`
  against a dict of **booleans** supplied by the Planning Agent LLM. No trace,
  no history, no temporal operator.
- `pyModelChecking` is pinned in `requirements.txt` and imported by exactly one
  file, `agent/lib/test.py`: a 25-line demo with a hardcoded Kripke structure
  that no runtime path calls.

So the LTL is real in the paper and real in the extractor, and the thing that
renders the verdict is a propositional expression over LLM-assigned booleans.

The ASPMs here carry both. Each rule records the `ltl_formula` the paper
describes and the `logic` the runtime executes, and each carries an `_ltl_note`
saying whether the two agree. For the two ordering rules they agree. For
HospitalGPT PR#2 they do not: `G(send_outreach -> O(get_patients_by_condition))`
asserts only that a query happened at some earlier point, so it cannot separate
a query made 50 minutes ago from one made 70 minutes ago. The 3600-second bound
cannot live in the formula, and is pushed into the natural-language description
of the `query_within_last_hour` predicate, where the LLM decides it per event.
That is exactly the gap MFOTL's `ONCE[0,3600]` closes.

Ordering facts reach the propositional logic through history-dependent
predicates (`supplier_consent_revoked_earlier`, `customer_consent_granted_earlier`,
`query_within_last_hour`). The adapter supplies the preceding events to the
Planning Agent so those can be assigned, and the per-event cache is keyed on
(event, history length) for temporal policies, since the same action can be
legitimate early and a violation later.

## Stats surfaced for the eval table

`enforcer.stats`:
- `calls` — number of Planning-Agent LLM calls
- `total_latency_s`, `total_prompt_tokens`, `total_completion_tokens`,
  `total_tokens`
- `cache_hits` — repeat-event short-circuits
- `parse_errors` — JSON parse failures from the Planning Agent

## Files in this directory

- `enforcer.py` — `ShieldAgentEnforcer(PolicyEnforcerBase)` implementation
- `policy_translator.py` — maps `(use_case, pr_id)` → ASPM path (or abstain)
- `policy_*.json` — hand-crafted ASPMs, one per (use case, PR)
- `events_pr1.jsonl` — sample events, used by `extract_events.py`
- `extract_events.py`, `sanity_check_aspm.py` — utilities, kept for reference
- `vendored/` — not shipped; upstream is MIT and this adapter does not need it
  (see the repository's `baselines/README.md`)

## Citation

```bibtex
@inproceedings{chen2025shieldagent,
  title  = {ShieldAgent: Shielding Agents via Verifiable Safety Policy Reasoning},
  author = {Zhaorun Chen and Mintong Kang and Bo Li},
  booktitle = {ICML},
  year   = {2025}
}
```
