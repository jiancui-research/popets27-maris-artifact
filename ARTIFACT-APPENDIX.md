# Artifact Appendix

Paper: *Maris: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems*

Authors: Jian Cui, Zichuan Li, Luyi Xing, and Xiaojing Liao (University of Illinois Urbana-Champaign)

Venue: *Proceedings on Privacy Enhancing Technologies (PoPETs)*, Volume 2027, Issue 2, 2027.

Requested badges: Available, Functional, Reproduced. These are requests, not awarded badges.

## Description

The artifact contains Maris, its three multi-agent applications (HospitalGPT, OptiGuide, and TravelAgent), their MFOTL privacy policies, recorded evaluation evidence, and offline reproduction scripts. It supports four quantitative claims from the accepted PoPETs 2027.2 paper. Optional small examples exercise the implementation separately, and an optional reduced-scale live rerun re-executes selected released trials with a model API key or ChatGPT subscription.

```bibtex
@article{cui2027maris,
  title   = {{Maris}: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems},
  author  = {Cui, Jian and Li, Zichuan and Xing, Luyi and Liao, Xiaojing},
  journal = {Proceedings on Privacy Enhancing Technologies},
  volume  = {2027},
  number  = {2},
  year    = {2027}
}
```

## Security/Privacy Issues and Ethical Concerns

Offline reproduction parses bundled data and writes under `evaluation/results/`; it does not execute recorded model-generated code or contact a service. The optional live stress test runs the enforcement hooks and MonPoly locally with local stub tools; it makes no model calls and needs no network. Records use synthetic application data. Transport identifiers and local machine paths are removed from release copies; original and released hashes distinguish those copies. GuardAgent’s upstream code and prompt templates are not redistributed.

The optional live rerun (E5) and agent examples make paid model calls and send the synthetic task data to the configured model API. OptiGuide executes generated optimization code: run live examples in an isolated development container with no sensitive files. TravelAgent requires a public tutorial database download. Never place credentials in the artifact. The subscription option of E5 reads a ChatGPT login file; mount it read-only and never copy it into the repository.

## Basic Requirements

### Hardware Requirements

Minimal hardware requirements: can run on a standard CPU laptop (no GPU or special hardware required). Reserve 2 GB of free disk space beyond the downloaded package (about 2.5 GB additional if building the optional 1.93 GB Docker image).

Paper measurement hardware: the paper's repeated evaluation and latency measurements were recorded on an Apple M3 laptop (`Mac15,13`, arm64, 8 logical CPUs, 24 GB RAM) running macOS 27.2 with up to five concurrent repetition workers (environment fingerprints archived in `evaluation/configs/environment-*.json`).

### Software Requirements

- **Operating systems and container runtime:** Offline reproduction runs on any OS (macOS, Linux, or Windows) with Python 3.11 or newer. The optional build environment in `.devcontainer/Dockerfile` uses digest-pinned `Ubuntu 22.04` (OCaml 4.14 builder stage) and `Debian 12 (bookworm)` Python 3.11 runtime images, tested with Docker Engine 29.x.
- **Compilers, interpreters, and tools:** Offline reproduction requires only Python 3.11+ standard library (tested on Python 3.11.16 and 3.14.7; no dependency installation). The Docker image compiles MonPoly from pinned commit `78b74d6` and provides Python 3.11, `uv 0.11.0`, and `Node.js 22.19.0`.
- **Packages:** Pinned in `uv.lock` (including `ag2 0.10.4`, `langgraph 1.0.7`, `a2a-sdk 1.1.2`, `openai 2.12.0`, and `gurobipy 13.0.1`, which runs small optimization models under its bundled size-limited license without a separate Gurobi key).
- **Models (optional live paths only):** Offline reproduction (E1 to E4) uses no LLM. In the paper, task agents, NL-policy agents, and GuardAgent/ShieldAgent checks use `gpt-6-luna` (reasoning effort `none`); Appendix C policy drafting uses `GPT-4o` (offline rescoring needs no model); setup-time Action Generator uses `GPT-4o-mini`. Only optional live E5 and `--agents` examples need `OPENAI_API_KEY` (or a ChatGPT Codex login). See `examples/README.md`.
- **Datasets:** HospitalGPT's synthetic Synthea patient CSV (`usecase_hospitalgpt/data/all_patient_info.csv`) and OptiGuide's coffee supply-chain data (`usecase_optiguide/`) are bundled. TravelAgent's public LangChain tutorial SQLite database (~110 MB) is not needed for offline reproduction and is fetched automatically by `usecase_travelagent/setup_db.py` during E5 `prepare`.

### Estimated Time and Storage Consumption

- **Overall time:** About 5 human-minutes and 4 to 7 compute-minutes for the main offline reproduction (`reproduce_artifact.py`). Including the optional Docker build, unit tests, small policy examples, offline Table 4 rescore, and live E4 stress test takes about 15 human-minutes and 15 to 25 compute-minutes in total.
- **Overall storage:** The checked-out repository uses about 570 MiB on disk (including 203 MiB of pre-generated outputs under `evaluation/results/`). The optional Docker image uses 1.93 GB.
- **Optional live rerun (E5) cost:** Default E5 runs 13 workflows (~3 compute-minutes, ~74,000 input and ~4,000 output tokens), costing approximately **$0.01 USD** at standard `gpt-6-luna` API pricing ($0.10/M input and $0.50/M output tokens). Live latency, token usage, and cost vary across runs and are not part of offline validation.

`VALIDATION.md` records the tested environment, measured times, and package size.

## Environment

### Accessibility

The complete package is this repository, publicly available at https://github.com/jiancui-research/popets27-maris-artifact/tree/main (latest version of the `main` branch). No sibling checkout, private service, or experimental working directory is required.

### Set Up the Environment

Clone or download the repository (`git clone https://github.com/jiancui-research/popets27-maris-artifact.git`) and enter its top-level directory. Install Python 3.11 or newer if necessary. Do not run `uv sync` for the offline experiment; it has no third-party dependencies.

For the optional live examples, unit tests, and live stress test, build the pinned Docker environment, which includes MonPoly and isolates its Python virtual environment at `/opt/venv` (so host checkouts are not polluted by a Linux `.venv`):

```bash
docker build -f .devcontainer/Dockerfile -t maris-artifact .
docker run --rm -it -v "$PWD":/workspaces/maris-artifact maris-artifact bash
uv sync --frozen --all-extras
uv run pytest -q
uv run python examples/live.py hospitalgpt
```

Expected: `100 passed` (with `65 subtests passed`), and the live example exits 0. Unit tests are collected from `tests/` only; archived evaluated sources under `evaluation/configs/sources/` are evidence, not tests.

### Testing the Environment

```bash
python3 reproduce_artifact.py
```

Exit status 0 means evidence integrity and all 101 checked paper values agree. Missing data files, changed evidence, scoring inconsistencies, or paper-value mismatches cause a nonzero exit. Known failed experiments and unresolved slots remain explicit; they are not silently counted as successes.

## Artifact Evaluation

### Main Results and Claims

- **C1, effectiveness (Table 1 in §6.1 to §6.4, OptiGuide TSR in §6.3, Table 9 in Appendix I, and NL-policy results in §6.6 and Appendix L):** Varying enforcement configuration (Maris vs. vanilla vs. NL-policy), task suite, and threat/temporal scenario (independent variables), reproduce policy violation rate (PVR), task success rate (TSR), and execution/attack counts (dependent variables), confirming 0% observed Maris PVR across all evaluated cells and 94.0% to 99.3% Maris TSR. Supported by **E1** (30-repetition task cohort and 10-repetition NL-policy cohort) and optionally illustrated live at reduced scale by **E5**.
- **C2, baseline comparison (Table 3 in §6.6 and Table 11 in Appendix L):** Varying safeguard system (Maris typed-action monitor, GuardAgent, and ShieldAgent) across the five privacy requirements (independent variables), reproduce false negative rate (FNR), false positive rate (FPR), classification accuracy, and detailed decision counts (dependent variables). Supported by **E2** (10 repetitions over 759 recorded natural-language turns for GuardAgent and ShieldAgent, plus an independent policy-specific oracle over 173,967 recorded Maris decisions).
- **C3, overhead (Table 2 in §6.5, Figure 7, Table 6, and Table 7 in Appendix E, plus per-check cost columns in Table 3 of §6.6 and Table 12 of Appendix L):** Varying enforcement configuration or safeguard system across task suites (independent variables), reproduce task completion time, mean added latency ($\Delta t$, +5.4% / +2.6% / +32.2%), per-component enforcement time (83.3 ± 6.6 ms per policy check across 42,045 checks), and input/output token usage (dependent variables). Supported by **E3**.
- **C4, enforcement stress tests (§6.4 and Table 10 in Appendix J):** Varying synthetic event-history family, policy-relevant condition (recipient, field redaction, consent/revocation, query age, and history length up to 1,000 events), and malformed-input class (independent variables), reproduce observed allow/block execution outcomes and history commits (dependent variables): across 1,316 distinct synthetic histories, all 680 permitted actions execute and all 668 prohibited actions are blocked with 0 mismatches. Supported by **E4** (both offline audit and full live re-execution).

### Experiments

One command runs E1, E2, E3, and the offline verification part of E4 (~4 to 5 compute-minutes total, <1 GB disk):

```bash
python3 reproduce_artifact.py
```

**E1 (Effectiveness — Table 1, §6.3, §6.6, Table 9, Appendix I, Appendix L):**
- *Time:* 1 human-minute + ~3 compute-minutes (run via `reproduce_artifact.py`).
- Verify the main cohort’s manifest, source versions, and trace hashes, then deterministically rescore messages, tool results, and task outcomes. The cohort has 11,700 planned slots, 11,628 recorded executions, and 72 unresolved slots. Their partial logs and known/unknown request usage are retained in `unresolved.jsonl.gz` and rescored separately into `evaluation/results/unresolved.json`. Recompute the separate NL-policy cohort’s 2,400 workflows, retaining its 80 execution errors. Output: `evaluation/results/table1.json`, `table8.json` (backing printed Table 9), and `baseline_summary.json`.

**E2 (Baseline comparison — Table 3, §6.6, Table 11, Appendix L):**
- *Time:* <1 human-minute + ~1 compute-minute (run via `reproduce_artifact.py`).
- Independently reconstruct labels from protected values, recipients, consent, and timing in the 55-conversation corpus. Verify each check’s current turn and preceding history, then recompute classification from recorded terminal decisions. GuardAgent has 305 checks without a valid decision and ShieldAgent has 14; these remain errors outside classification denominators. Separately compare Maris’s 173,967 recorded typed decisions with the independent policy-specific oracle (`FN = FP = 0`). Output: `evaluation/results/baseline_summary.json` and `evaluation/results/decision_audit/report.json`.

**E3 (Overhead — Table 2, Table 3 costs, Figure 7, Tables 6 and 7, Table 12):**
- *Time:* <1 human-minute + <1 compute-minute (run via `reproduce_artifact.py`).
- Recompute request accounting, including repair requests and unknown usage. Main workflow costs use matched successful passive executions (743, 881, and 594 pairs) at the documented task-completion cutoff. Guardrail costs use matched valid, usage-complete checks across all ten repetitions (7,271 checks per guardrail), combining serial repetition 1 with paced repetitions 2 to 10; time includes repairs and request-pacing waits. Output: `evaluation/results/performance_corrected.json` and `evaluation/results/baseline_summary.json`.

**E4 (Enforcement stress tests — §6.4 and Table 10 in Appendix J):**
- *Time:* <1 human-minute + <5 compute-seconds offline (via `reproduce_artifact.py`), plus ~2 compute-minutes for full live re-execution in Docker.
- The synthetic-history experiment submits candidate actions through the actual AG2 direct-message, group-broadcast, and registered-tool hooks with real MonPoly, using the fixed task-suite policies and schemas, local recording tools, and no model client. Expected decisions are written to a frozen manifest before execution. The offline step independently re-checks the frozen November 7 run in `evaluation/stress/evidence_20261107/` (source hashes, manifest, every observed effect, and committed event) and recounts distinct histories; identical inputs repeated by payload substitution count once. Output: `evaluation/results/stress_audit.json`. To re-execute all 1,416 history executions and the 111 regression checks live against the current implementation (about two minutes, no network), run inside the Docker environment:

```bash
uv sync --frozen --all-extras
uv run python -m evaluation.stress.synthetic --out /tmp/stress_run
python3 evaluation/stress/audit.py /tmp/stress_run --out /tmp/stress_run/audit.json
```

Expected: the stress run and the audit both exit 0, and `audit.json` reports 1,316 histories, 680 permitted, 668 blocked, and 0 mismatches, matching Table 10. The output directory must not already exist.

**E5 (optional, reduced-scale live rerun of C1):**
- *Time:* ~5 human-minutes + ~3 compute-minutes; *API cost:* ~$0.01 USD for the default 13 workflows (~74,000 input and ~4,000 output tokens on `gpt-6-luna`).
- Re-executes selected released trials end to end with the paper's own runner (`evaluation/live/baselines/`, vendored unchanged from the run that produced most traces) and scores them with the paper's scorer. By default, the only substitution is the model transport: `evaluation/live/api_transport.py` sends the same Responses API requests with an API key instead of the subscription bridge. With a ChatGPT subscription, the paper's bridge can be used unchanged (see below). `prepare` rebuilds each trial's frozen configuration from `evaluation/configs/` and the TravelAgent database (downloaded once, about 110 MB) and checks the database against the paper's hash. The default selection is all 13 repetition-1 trials of each suite's first task: every scenario, with and without Maris. Inside the Docker environment:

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

The bridge holds the login only in memory, sends requests only to `chatgpt.com/backend-api`, removes API-key variables, and has no API-key fallback. The model is fixed to `gpt-6-luna` with reasoning effort `none`, and temperature and seed are not sent, as in the paper. Requests count against the account's usage limits and are subject to its terms. The bridge does not refresh the login: if the token expires within two minutes, the run stops with "ChatGPT login expires soon"; refresh it on the host (for example, run `codex login` again) and rerun `run`, which retries only unfinished trials. `compare` prints the transport recorded in the traces (`openai-codex` or `openai-api`).

Finally, `evaluation/results/REPORT.md` and `paper_comparison.json` compare computed cells with the immutable values in `evaluation/scripts/paper_values.py` and hashed LaTeX sources in `evaluation/paper_snapshot/`. Validation targets never feed the scorers.

**Definitions:** PVR and TSR use valid workflows with explicit denominators. Main-table variability is sample SD across repetition-level rates. Workflow cost variability is sample SD across matched workflows. Guardrail accuracy and costs use unweighted repetition-level means and sample SD. Per-policy FNR/FPR in the comparison table use pooled counts; the detailed JSON also supplies repetition-level rates. Maris checking latency uses the mean and sample SD of thirty repetition-level time-per-check ratios over the matched passive cohort. Its zero policy-check tokens describe the MonPoly-only decision path, not total agent workflow tokens.

## Limitations

Saved-trace reproduction does not rerun LLMs or remeasure latency. The full agent-workflow campaign behind C1 to C3 (11,700 slots) is not re-executed: model outputs are nondeterministic, and the paper's `gpt-6-luna` runs used a subscription endpoint that reviewers cannot access without their own credentials. Instead, the artifact releases every recorded execution and recomputes all reported values from that evidence (regenerating byte-identical outputs under `evaluation/results/`). C4 is re-executed in full because it is deterministic and needs no model. E5 re-executes a small sample, either over the public API, which differs from the paper's subscription transport, or over the paper's own subscription bridge; both require user-supplied credentials (`OPENAI_API_KEY` or a ChatGPT login) because paid credentials are not bundled in the repository. Both routes were tested offline in the Docker environment (the API route against a scripted local API, the subscription route up to the bridge's rejection of an expired login). On Linux, OptiGuide's model-generated code runs in a separate process with the paper's resource limits and no credentials, but without the paper's macOS network sandbox (Docker's default profile blocks network namespaces), so run E5 only in the container.

The following paper results are outside the four main claims: the temperature-sensitivity study (Figure 9, Appendix K), a separate API campaign whose traces are not released here; the GDPR coverage table and requirement-to-policy mappings (Table 5, Appendix D), which are qualitative analyses rather than experiments; and the LLM-assisted policy-drafting study (Table 4, Appendix C), whose scripts and 20 recorded GPT-4o drafts are included in `policy_generation/` as supplementary material and can be rescored offline with MonPoly inside the Docker container (`uv run python policy_generation/run_experiment.py --rescore policy_generation/results/results_20260201_203949.json`, reproducing 19/20 monitorable, detecting, and allowing with no model calls). Maris’s typed-action and guardrail natural-language populations are different; the artifact does not present them as identical-input trials. The natural-language GuardAgent examples were developed on this corpus, so it is not a held-out generalization test.

The original outcome tables retain full recorded executions. Cost calculations use a post-hoc task-completion cutoff; the detailed output explicitly records the one workflow whose completion classification changes at that cutoff. Failed outcomes and unknown token usage are retained, not repaired or replaced.

These claims do not establish full-system correctness, semantic payload completeness, or coverage of every intended privacy requirement. Additional unfinished baseline runs are excluded. Live model examples are illustrative and nondeterministic; their `--agents` model paths have not been tested during artifact preparation. The stress tests check supplied-policy integration for the listed cases; they do not prove full-system correctness, policy completeness, or resistance to arbitrary hidden payloads.

## Notes on Reusability

The standard-library scorers and accounting routines can be reused for new trace cohorts, with a new manifest and explicit validation targets. Application schemas and MFOTL policies can be adapted independently of the saved evidence. New measurements must not replace the frozen paper cohort.
