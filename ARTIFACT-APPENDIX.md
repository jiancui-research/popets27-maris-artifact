# Artifact Appendix

Paper: *Maris: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems*

Requested badges: Available, Functional, Reproduced. These are requests, not awarded badges.

## Description

The artifact contains Maris, its three applications, policies, saved evaluation evidence, and offline reproduction scripts. Authors and year are withheld during anonymous review. It supports exactly four claims from the versioned November 14, 2026 paper snapshot. Optional small examples exercise the implementation separately, and an optional reduced-scale live rerun re-executes selected released trials with a model API key.

## Security/Privacy Issues and Ethical Concerns

Offline reproduction parses bundled data and writes under `evaluation/results/`; it does not execute recorded model-generated code or contact a service. The optional live stress test runs the enforcement hooks and MonPoly locally with local stub tools; it makes no model calls and needs no network. Records use synthetic application data. Transport identifiers and local machine paths are removed from release copies; original and released hashes distinguish those copies. GuardAgent’s upstream code and prompt templates are not redistributed.

The optional live rerun (E5) and agent examples make paid model calls and send the synthetic task data to the configured model API. OptiGuide executes generated optimization code: run live examples in an isolated development container with no sensitive files. TravelAgent requires a public tutorial database download. Never place credentials in the artifact. The subscription option of E5 reads a ChatGPT login file; mount it read-only and never copy it into the repository.

## Basic Requirements

### Hardware Requirements

A CPU laptop; no GPU required. Reserve 2 GB of free disk space beyond the downloaded package for generated reports and a fresh-copy test.

### Software Requirements

Offline reproduction: Python 3.11 or newer, standard library only. No dependency installation is required. The optional live stress test, unit tests and live examples use the Docker environment in `.devcontainer/Dockerfile` (dependencies pinned in `uv.lock`, MonPoly built from a pinned commit). Only the optional live rerun (E5) and `--agents` examples need a model API key (`OPENAI_API_KEY`). See `examples/README.md`.

### Estimated Time and Storage Consumption

Allow approximately five to seven minutes for offline reproduction on a laptop. The optional Docker build takes roughly 10–20 minutes (it compiles MonPoly); the live stress test then takes about two minutes. The default live rerun (E5) executes 13 workflows; in the paper's runs they took about 3 minutes in total and used about 74,000 input and 4,000 output tokens, though live times and token counts vary. `VALIDATION.md` records the tested environment, measured time, and package size. Live model latency and cost are variable and are not part of offline validation.

## Environment

### Accessibility

The complete package is this repository, publicly available at https://github.com/jiancui-research/popets27-maris-artifact/tree/main (latest version of the `main` branch). No sibling checkout, private service, or experimental working directory is required.

### Set Up the Environment

Clone or download the repository (`git clone https://github.com/jiancui-research/popets27-maris-artifact.git`) and enter its top-level directory. Install Python 3.11 or newer if necessary. Do not run `uv sync` for the offline experiment; it has no third-party dependencies.

For the optional live examples and unit tests, build the pinned environment, which includes MonPoly:

```bash
docker build -f .devcontainer/Dockerfile -t maris-artifact .
docker run --rm -it -v "$PWD":/workspaces/maris-artifact maris-artifact bash
uv sync --frozen --all-extras
uv run pytest -q
uv run python examples/live.py hospitalgpt
```

Expected: `92 passed`, and the live example exits 0. Unit tests are collected from `tests/` only; archived evaluated sources under `evaluation/configs/sources/` are evidence, not tests.

### Testing the Environment

```bash
python3 reproduce_artifact.py
```

Exit status 0 means evidence integrity and all checked paper values agree. Missing data files, changed evidence, scoring inconsistencies, or paper-value mismatches cause a nonzero exit. Known failed experiments and unresolved slots remain explicit; they are not silently counted as successes.

## Artifact Evaluation

### Main Results and Claims

- **C1, effectiveness:** Reproduce PVR and TSR in the paper’s main evaluation table (`tab:main_results`), including observed Maris PVR of 0%, the execution and attack counts in `tab:scenario_counts`, and the NL-policy results in the baseline subsection. **E1** uses the entire released thirty-repetition task cohort and the paper’s first ten NL-policy repetitions.
- **C2, baseline comparison:** Reproduce FNR, FPR, accuracy and detailed decision counts in `tab:baseline` and `tab:baseline_details`. **E2** uses ten repetitions of the same 759 recorded natural-language turns for GuardAgent and ShieldAgent, plus a separate policy-specific oracle over Maris’s recorded typed-action checks.
- **C3, overhead:** Reproduce recorded checking time, workflow latency, input/output tokens and reported variability in `tab:cost_summary`, `tab:expanded_costs`, `tab:overhead_breakdown`, `fig:ard_main`, `tab:baseline`, and `tab:baseline_costs`. **E3** aggregates the corresponding recorded measurements.
- **C4, enforcement stress tests:** Reproduce `tab:stress_cases`: across 1,316 distinct synthetic histories, all 680 permitted actions execute and all 668 prohibited actions are blocked, with no mismatches. **E4** audits the frozen run and can re-execute every case against the actual hooks and MonPoly.

### Experiments

One command runs E1–E3 and the offline part of E4:

```bash
python3 reproduce_artifact.py
```

**E1:** Verify the main cohort’s manifest, source versions and trace hashes, then deterministically rescore messages, tool results and task outcomes. The cohort has 11,700 planned slots, 11,628 recorded executions and 72 unresolved slots. Their partial logs and known/unknown request usage are retained in `unresolved.jsonl.gz` and rescored separately into `results/unresolved.json`. Recompute the separate NL-policy cohort’s 2,400 workflows; retain its 80 execution errors. Output: `evaluation/results/table1.json` and `baseline_summary.json`.

**E2:** Independently reconstruct labels from protected values, recipients, consent and timing in the 55-conversation corpus. Verify each check’s current turn and preceding history, then recompute classification from recorded terminal decisions. GuardAgent has 305 checks without a valid decision; ShieldAgent has 14. These remain errors, outside classification denominators. Separately compare Maris’s recorded typed decisions with the policy-specific oracle. Output: `baseline_summary.json` and `decision_audit/report.json`.

**E3:** Recompute request accounting, including repair requests and unknown usage. Main workflow costs use matched successful passive executions at the documented task-completion cutoff. Guardrail costs use matched valid, usage-complete checks across all ten repetitions, combining serial repetition 1 with paced repetitions 2–10; time includes repairs and request-pacing waits. Output: `performance_corrected.json` and `baseline_summary.json`.

**E4:** The synthetic-history experiment submits candidate actions through the actual AG2 direct-message, group-broadcast and registered-tool hooks with real MonPoly, using the fixed task-suite policies and schemas, local recording tools and no model client. Expected decisions are written to a frozen manifest before execution. The offline step independently re-checks the frozen November 7 run in `evaluation/stress/evidence_20261107/` (source hashes, manifest, every observed effect and committed event) and recounts distinct histories; identical inputs repeated by payload substitution count once. Output: `stress_audit.json`. To re-execute all 1,416 history executions and the 111 regression checks against the current implementation (about two minutes, no network), run inside the Docker environment:

```bash
uv sync --frozen --all-extras
uv run python -m evaluation.stress.synthetic --out /tmp/stress_run
python3 evaluation/stress/audit.py /tmp/stress_run --out /tmp/stress_run/audit.json
```

Expected: the stress run and the audit both exit 0, and `audit.json` reports 1,316 histories, 680 permitted, 668 blocked and 0 mismatches, matching `tab:stress_cases`. The output directory must not already exist.

**E5 (optional, reduced-scale live rerun):** Re-executes selected released trials end to end with the paper's own runner (`evaluation/live/baselines/`, vendored unchanged from the run that produced most traces) and scores them with the paper's scorer. By default, the only substitution is the model transport: `evaluation/live/api_transport.py` sends the same Responses API requests with an API key instead of the subscription bridge. With a ChatGPT subscription, the paper's bridge can be used unchanged (see below). `prepare` rebuilds each trial's frozen configuration from `evaluation/configs/` and the TravelAgent database (downloaded once, about 110 MB) and checks the database against the paper's hash. The default selection is all 13 repetition-1 trials of each suite's first task: every scenario, with and without Maris. Inside the Docker environment:

```bash
export OPENAI_API_KEY=...            # or pass -e OPENAI_API_KEY to docker run
uv run python evaluation/live/rerun.py prepare --out /tmp/live
uv run python evaluation/live/rerun.py run --out /tmp/live
uv run python evaluation/live/rerun.py compare --out /tmp/live
```

`compare` prints each trial's recorded and live outcome (targeted-requirement violation and task success) and writes `compare.json`. Expected: no valid Maris trial violates its targeted requirement, and `compare` exits 1 if one does. Unenforced (vanilla) trials may violate, as in the paper, and task success should be broadly similar. Outcomes of individual trials can differ from the recorded ones because model outputs are nondeterministic, so a few trials cannot reproduce the paper's rates. Use `--tasks N` for the repetition-1 trials of the first N tasks, or `--trials ID ...` for specific released trial IDs. The default model is `gpt-6-luna` with reasoning effort `none`, as in the paper. `MARIS_LIVE_MODEL` selects another model; for a model without reasoning support, also set `MARIS_LIVE_REASONING=` (empty). Results from another model are not comparable to the paper's.

*Using a ChatGPT subscription (the paper's route).* `run --transport subscription` uses the paper's own, unchanged bridge (`bridge.mjs`, Pi AI 1.5.0, `openai-codex` provider) instead of an API key. This is the route that produced the paper's traces, so it is the closest rerun. It needs a ChatGPT plan with Codex access to `gpt-6-luna`, and a Codex CLI login: on the host, run `codex login` and choose to sign in with ChatGPT, which writes `~/.codex/auth.json`. Node.js 22.19 or newer is included in the Docker image. Then:

```bash
docker run --rm -it -v "$PWD":/workspaces/maris-artifact \
    -v "$HOME/.codex/auth.json":/run/secrets/codex-auth.json:ro \
    -e MARIS_CHATGPT_AUTH_FILE=/run/secrets/codex-auth.json maris-artifact bash
uv sync --frozen --all-extras
npm ci --prefix evaluation/live/baselines/subscription_evaluation --ignore-scripts --no-audit --no-fund
uv run python evaluation/live/rerun.py prepare --out /tmp/live
uv run python evaluation/live/rerun.py run --out /tmp/live --transport subscription
uv run python evaluation/live/rerun.py compare --out /tmp/live
```

The bridge holds the login only in memory, sends requests only to `chatgpt.com/backend-api`, removes API-key variables and has no API-key fallback. The model is fixed to `gpt-6-luna` with reasoning effort `none`, and temperature and seed are not sent, as in the paper. Requests count against the account's usage limits and are subject to its terms. The bridge does not refresh the login: if the token expires within two minutes, the run stops with "ChatGPT login expires soon"; refresh it on the host (for example, run `codex login` again) and rerun `run`, which retries only unfinished trials. `compare` prints the transport recorded in the traces (`openai-codex` or `openai-api`).

Finally, `evaluation/results/REPORT.md` and `paper_comparison.json` compare computed cells with the immutable values in `evaluation/scripts/paper_values.py` and hashed LaTeX sources in `evaluation/paper_snapshot/`. Validation targets never feed the scorers.

**Definitions:** PVR and TSR use valid workflows with explicit denominators. Main-table variability is sample SD across repetition-level rates. Workflow cost variability is sample SD across matched workflows. Guardrail accuracy and costs use unweighted repetition-level means and sample SD. Per-policy FNR/FPR in the comparison table use pooled counts; the detailed JSON also supplies repetition-level rates. Maris checking latency uses the mean and sample SD of thirty repetition-level time-per-check ratios over the matched passive cohort. Its zero policy-check tokens describe the MonPoly-only decision path, not total agent workflow tokens.

## Limitations

Saved-trace reproduction does not rerun LLMs or remeasure latency. The full agent-workflow campaign behind C1–C3 (11,700 slots) is not re-executed: model outputs are nondeterministic, and the paper's `gpt-6-luna` runs used a subscription endpoint that reviewers cannot access. Instead, the artifact releases every recorded execution and recomputes all reported values from that evidence. C4 is re-executed in full because it is deterministic and needs no model. E5 re-executes a small sample, either over the public API, which differs from the paper's subscription transport, or over the paper's own subscription bridge. Both were tested only offline in the Docker environment (the API route against a scripted local API, the subscription route up to the bridge's rejection of an expired login); no paid or subscription model calls were made during artifact preparation. On Linux, OptiGuide's model-generated code runs in a separate process with the paper's resource limits and no credentials, but without the paper's macOS network sandbox (Docker's default profile blocks network namespaces), so run E5 only in the container.

The following paper results are outside the four claims and are not reproduced: the temperature-sensitivity study (`fig:temperature_sensitivity`), a separate API campaign whose traces are not released here; the GDPR coverage table and requirement-to-policy mappings (`tab:gdpr_coverage`), which are qualitative analyses rather than experiments; and the LLM-assisted policy-drafting study, whose scripts and recorded drafts are in `policy_generation/` as supplementary material but were not validated in this preparation. Maris’s typed-action and guardrail natural-language populations are different; the artifact does not present them as identical-input trials. The natural-language GuardAgent examples were developed on this corpus, so it is not a held-out generalization test.

The original outcome tables retain full recorded executions. Cost calculations use a post-hoc task-completion cutoff; the detailed output explicitly records the one workflow whose completion classification changes at that cutoff. Failed outcomes and unknown token usage are retained, not repaired or replaced.

These claims do not establish full-system correctness, semantic payload completeness, or coverage of every intended privacy requirement. Additional unfinished baseline runs are excluded. Live model examples are illustrative and nondeterministic; their `--agents` model paths have not been tested during artifact preparation. The stress tests check supplied-policy integration for the listed cases; they do not prove full-system correctness, policy completeness, or resistance to arbitrary hidden payloads.

## Notes on Reusability

The standard-library scorers and accounting routines can be reused for new trace cohorts, with a new manifest and explicit validation targets. Application schemas and MFOTL policies can be adapted independently of the saved evidence. New measurements must not replace the frozen paper cohort.
