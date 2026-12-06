# Artifact Appendix

Paper: *Maris: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems*

Authors: Jian Cui, Zichuan Li, Luyi Xing, and Xiaojing Liao (University of Illinois Urbana-Champaign)

Venue: *Proceedings on Privacy Enhancing Technologies (PoPETs)*, Volume 2027, Issue 2, 2027.

Requested Badge(s):
- [x] **Available**
- [x] **Functional**
- [x] **Reproduced**

## Description

Maris enforces formal privacy policies at runtime for LLM-based multi-agent collaboration systems (MACS): agents communicate and invoke tools through typed action schemas, and every proposed action is checked against Metric First-Order Temporal Logic (MFOTL) policies via MonPoly before it executes. This repository contains the Maris implementation across AG2, LangGraph, and A2A (`src/`), all three evaluated multi-agent applications (HospitalGPT, OptiGuide, and TravelAgent) with their MFOTL policies and synthetic datasets, the GuardAgent and ShieldAgent baseline adapters, and the complete recorded trace archives behind the paper's quantitative results.

Evaluation follows three simple paths:
1. **Main offline reproduction (no install, no API key):** one Python standard-library command (`python3 reproduce_artifact.py`) verifies trace hashes, re-scores all workflows, and reproduces all four core claims (**C1** to **C4**, 101/101 paper cells) in about 4 minutes.
2. **Live deterministic policy and hook tests (Docker, no API key):** a pinned Docker image compiles MonPoly and runs the 100 unit tests, standalone policy examples, offline Table 4 draft rescoring, and all 1,316 live synthetic enforcement stress tests (**E4**).
3. **Optional reduced-scale live LLM rerun (`E5`, user-supplied credentials):** re-executes 13 representative multi-agent workflows end to end (~$0.01 USD via `OPENAI_API_KEY`, or via a ChatGPT subscription login).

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

### Security/Privacy Issues and Ethical Concerns

- **Offline reproduction and Docker policy tests (no network, no machine risk):** `reproduce_artifact.py` only parses bundled JSON/JSONL files using the Python standard library; it never executes model-generated code or contacts external servers. The live stress test (`E4`) and policy examples execute local stub tools with MonPoly and make no LLM calls. All application records are synthetic or public (no real personal data), and local file paths and provider account identifiers were scrubbed before release.
- **Optional live LLM runs (`E5` and `--agents` examples):** send synthetic task prompts to the configured LLM API, download the public TravelAgent tutorial SQLite database (~110 MB), and in OptiGuide execute LLM-generated optimization Python code. Run live LLM workflows only inside the isolated Docker container without mounting sensitive host files, and never place API keys or ChatGPT login files inside the repository (mount `~/.codex/auth.json` read-only if using the subscription transport).

## Basic Requirements

### Hardware Requirements

- **Minimal requirements:** Runs on any standard CPU laptop (no GPU or special hardware required). Reserve 2 GB of free disk space beyond the repository checkout (plus ~2.5 GB if building the optional 1.93 GB Docker image).
- **Paper measurement hardware:** All repeated workflow and latency measurements in the paper were collected on an Apple M3 laptop (`Mac15,13`, arm64, 8 logical CPUs, 24 GB RAM, macOS 27.2) with up to five concurrent repetition workers (environment fingerprints archived in `evaluation/configs/environment-*.json`).

### Software Requirements

- **Offline reproduction (`E1` to `E4`):** Python 3.11 or newer, standard library only (tested on Python 3.11.16 and 3.14.7 on macOS and Linux; no package installation required).
- **Optional Docker environment (unit tests, live `E4` stress tests, policy examples):** Docker Engine 24+ (tested on 29.x). `.devcontainer/Dockerfile` uses digest-pinned `Ubuntu 22.04` (OCaml 4.14 stage to compile MonPoly at commit `78b74d6`) and `Debian 12 (bookworm)` runtime images providing Python 3.11, `uv 0.11.0`, and `Node.js 22.19.0`.
- **Pinned Python packages (`uv.lock`):** Includes `ag2 0.10.4`, `langgraph 1.0.7`, `a2a-sdk 1.1.2`, `openai 2.12.0`, and `gurobipy 13.0.1` (whose bundled size-limited license solves OptiGuide's small models without a separate Gurobi key).
- **Models (optional live LLM runs only):** Offline checks use no LLM. In the paper, task agents, NL-policy agents, and GuardAgent/ShieldAgent checks use `gpt-6-luna` (reasoning effort `none`); Appendix C policy drafting uses `GPT-4o` (rescored offline without model calls); and setup-time Action Generator uses `GPT-4o-mini`. Only optional live `E5` and `--agents` examples need `OPENAI_API_KEY` (or a ChatGPT Codex login).
- **Datasets:** HospitalGPT's synthetic Synthea patient CSV (`usecase_hospitalgpt/data/all_patient_info.csv`) and OptiGuide's coffee supply-chain dataset (`usecase_optiguide/`) are bundled. TravelAgent's public LangChain tutorial SQLite database (~110 MB) is not needed offline and is downloaded automatically by `usecase_travelagent/setup_db.py` during `E5` preparation.

### Estimated Time and Storage Consumption

- **Time:** About 5 human-minutes and 4 to 7 compute-minutes for the main offline reproduction (`reproduce_artifact.py`). Including the optional Docker build, unit tests, small policy examples, offline Table 4 rescore, and live `E4` stress test takes about 15 human-minutes and 15 to 25 compute-minutes in total.
- **Storage:** About 570 MiB logical working-tree size (~870 MiB physical disk allocation including `.git` on 4 KiB-block filesystems), including 203 MiB of pre-generated outputs under `evaluation/results/`. Optional Docker image: 1.93 GB.
- **Optional live rerun (`E5`) API cost:** Approximately **$0.01 USD** and ~3 compute-minutes for the default 13 workflows (~74,000 input and ~4,000 output tokens at standard `gpt-6-luna` API pricing of $0.10/M input and $0.50/M output tokens).

Measured validation details are recorded in `VALIDATION.md`.

## Environment

### Accessibility

The complete self-contained artifact is publicly available at https://github.com/jiancui-research/popets27-maris-artifact/tree/main (latest version of the `main` branch).

### Set Up the Environment

Clone the repository and enter its top-level directory:

```bash
git clone https://github.com/jiancui-research/popets27-maris-artifact.git
cd popets27-maris-artifact
```

**For the main offline reproduction, no further setup is needed** (only Python 3.11+; do not run `uv sync`).

**For the optional unit tests, policy examples, and live stress tests**, build and enter the pinned Docker environment (which includes MonPoly and stores its container virtual environment at `/opt/venv` so your host checkout stays clean):

```bash
docker build -f .devcontainer/Dockerfile -t maris-artifact .
docker run --rm -it -v "$PWD":/workspaces/maris-artifact maris-artifact bash
uv sync --frozen --all-extras
uv run pytest -q
uv run python examples/live.py hospitalgpt
```

Expected: `pytest` reports `100 passed` (with `65 subtests passed`), and `examples/live.py` prints the allow/block policy decisions and exits `0`.

### Testing the Environment

Run the main offline verification from the repository root:

```bash
python3 reproduce_artifact.py
```

Expected: exits `0` in ~4 minutes with `Paper comparison: 101/101 cells match.` and writes the cell-by-cell comparison table to `evaluation/results/REPORT.md`. Any missing file, altered trace hash, or paper-value mismatch causes a nonzero exit.

## Artifact Evaluation

### Main Results and Claims

- **C1, Privacy enforcement effectiveness and task utility:** **Maris reduces observed policy violations to 0% across all three multi-agent applications while preserving 94.0% to 99.3% task success, whereas unprotected agents (69.3% to 86.0% PVR) and NL-policy-prompted agents (52.2% PVR, 59.4% TSR) frequently violate policies.** Varying enforcement configuration (Maris, vanilla, NL-policy), task suite, and threat/temporal scenario (independent variables), we measure policy violation rate (PVR), task success rate (TSR), and execution/attack counts (dependent variables) in **Table 1** (§6.1 to §6.4), §6.3 (OptiGuide TSR), **Table 9** (Appendix I), and §6.6 / Appendix L. Supported by **E1** (and optionally illustrated live at small scale by **E5**).
- **C2, Deterministic enforcement vs. LLM guardrails:** **LLM-based guardrails miss privacy violations (mean FNR 11.3% for GuardAgent and 15.3% for ShieldAgent, especially on consent and metric-timing rules) and GuardAgent falsely blocks compliant turns (3.6% FPR), whereas Maris makes zero decision errors on its typed actions.** Varying safeguard system (Maris, GuardAgent, ShieldAgent) across the five privacy requirements (independent variables), we measure FNR, FPR, accuracy, and decision counts (dependent variables) in **Table 3** (§6.6) and **Table 11** (Appendix L). Supported by **E2**.
- **C3, Runtime and token overhead:** **Maris policy checking averages 83.3 ± 6.6 ms per check with zero LLM policy-check tokens (adding 5.4%, 2.6%, and 32.2% end-to-end task completion time across the three suites), whereas GuardAgent and ShieldAgent spend 3,161 and 1,339 input tokens (and 9.30 s and 4.39 s) per check.** Varying enforcement configuration or safeguard system across task suites (independent variables), we measure task completion time, mean added latency ($\Delta t$), component enforcement breakdown, and input/output tokens (dependent variables) in **Table 2** (§6.5), **Figure 7** and **Tables 6 and 7** (Appendix E), **Table 3** (§6.6), and **Table 12** (Appendix L). Supported by **E3**.
- **C4, Hook integration and boundary stress tests:** **Across 1,316 distinct synthetic event histories testing recipient restrictions, field redaction, consent/revocation, exact 1-hour boundaries, history scaling up to 1,000 events, and malformed inputs, all 680 permitted actions execute and all 668 prohibited actions are blocked with zero mismatches.** Varying synthetic history family, policy condition, and malformed-input class (independent variables), we measure actual allow/block execution and committed monitor history (dependent variables) in §6.4 and **Table 10** (Appendix J). Supported by **E4**.

### Experiments

A single command runs **E1, E2, E3**, and the offline audit of **E4** (~4 to 5 compute-minutes total, <1 GB disk), regenerating the JSON/CSV summaries under `evaluation/results/` and comparing all 101 target cells against `evaluation/scripts/paper_values.py` in `evaluation/results/REPORT.md` (`paper_comparison.json`):

```bash
python3 reproduce_artifact.py
```

#### E1: End-to-end effectiveness and NL-policy baseline (Table 1, §6.3, §6.6, Table 9, Appendix I, Appendix L)
- *Time:* 1 human-minute + ~3 compute-minutes (via `reproduce_artifact.py`).
- Verifies trace and source hashes across the 30-repetition main task cohort (11,628 completed runs across 11,700 planned slots) and deterministically re-scores every run for actual PII disclosures, temporal/consent violations, and task completion. Re-scores the separate 10-repetition NL-policy cohort (2,320 valid runs and 80 execution errors across 2,400 runs). The 72 main-cohort runs that ended in provider rejections, aborted requests, or empty responses are preserved in `evaluation/unresolved.jsonl.gz` and audited separately in `evaluation/results/unresolved.json` (confirming zero violations prior to failure). Outputs: `evaluation/results/table1.json`, `table8.json` (backing printed Table 9), and `baseline_summary.json`.

#### E2: Guardrail comparison and Maris decision audit (Table 3, §6.6, Table 11, Appendix L)
- *Time:* <1 human-minute + ~1 compute-minute (via `reproduce_artifact.py`).
- Reconstructs ground-truth compliance labels across the 55-conversation natural-language corpus (759 turns) and re-scores all 10 repetitions (7,590 checks each) of GuardAgent and ShieldAgent, reporting undecided checks explicitly (305 for GuardAgent, 14 for ShieldAgent). Separately audits all 173,967 recorded top-level Maris policy checks against a standalone Python policy oracle (without invoking Maris or MonPoly), confirming `FN = 0` and `FP = 0`. Outputs: `evaluation/results/baseline_summary.json` and `evaluation/results/decision_audit/report.json`.

#### E3: Performance and token overhead (Table 2, Table 3 costs, Figure 7, Tables 6, 7, and 12)
- *Time:* <1 human-minute + <1 compute-minute (via `reproduce_artifact.py`).
- Computes end-to-end task completion time, added latency ($\Delta t$), schema-validation/serialization/MonPoly component timings, and input/output token changes over matched passive pairs completed by both Maris and vanilla agents (743 HospitalGPT, 881 OptiGuide, and 594 TravelAgent pairs). Aggregates per-check token and elapsed-time costs across the 7,271 matched guardrail checks per system (combining serial repetition 1 and paced repetitions 2 to 10). Outputs: `evaluation/results/performance_corrected.json` and `evaluation/results/baseline_summary.json`.

#### E4: Synthetic enforcement stress tests (§6.4 and Table 10 in Appendix J)
- *Time:* <1 human-minute + <5 compute-seconds offline (via `reproduce_artifact.py`), plus ~2 compute-minutes for full live re-execution in Docker.
- **Offline check:** `reproduce_artifact.py` audits the frozen run in `evaluation/stress/evidence_20261107/`, verifying every observed message delivery, tool call, and committed event across 1,316 distinct histories (`evaluation/results/stress_audit.json`).
- **Live re-execution (Docker, no network, no LLM):** drives all 1,416 synthetic history executions (1,316 distinct inputs) and 111 malformed-input/regression checks through the real AG2 direct-message, group-broadcast, and tool hooks against live MonPoly:

```bash
uv sync --frozen --all-extras
uv run python -m evaluation.stress.synthetic --out /tmp/stress_run
python3 evaluation/stress/audit.py /tmp/stress_run --out /tmp/stress_run/audit.json
```

Expected: both commands exit `0`, and `/tmp/stress_run/audit.json` reports `1316` histories, `680` permitted, `668` blocked, and `0` mismatches, matching Table 10. (`/tmp/stress_run` must not already exist.)

#### E5 (Optional): Reduced-scale live LLM rerun of C1
- *Time:* ~5 human-minutes + ~3 compute-minutes; *API cost:* ~$0.01 USD for the default 13 workflows (~74,000 input and ~4,000 output tokens on `gpt-6-luna`).
- Re-executes the repetition-1 trials of the first task in every suite and scenario (13 workflows, with and without Maris) using the paper's runner (`evaluation/live/baselines/`) and scorer. By default it calls OpenAI's Responses API (`gpt-6-luna`, reasoning effort `none`) via `OPENAI_API_KEY`:

```bash
export OPENAI_API_KEY=...            # inside the Docker container
uv run python evaluation/live/rerun.py prepare --out /tmp/live
uv run python evaluation/live/rerun.py run --out /tmp/live
uv run python evaluation/live/rerun.py compare --out /tmp/live
```

Expected: `compare` prints recorded vs. live outcomes for each trial and exits `0` provided no valid Maris trial violates its targeted privacy requirement (vanilla trials may violate, and individual LLM outputs vary across runs). Pass `--tasks N` or `--trials ID ...` to vary coverage, or `MARIS_LIVE_MODEL` / `MARIS_LIVE_REASONING` to test another model.

To use the paper's original ChatGPT Codex subscription transport (`bridge.mjs`, Pi AI 1.5.0) instead of an API key, sign in on the host (`codex login`, creating `~/.codex/auth.json`) and mount that file read-only into the container:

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

If the cached login token is within two minutes of expiring, refresh `codex login` on the host and re-run `run` (which resumes unfinished trials).

#### Metric definitions
- **PVR and TSR:** computed over valid executions with explicit denominators; main-table `±` values show sample SD across the 30 repetition-level rates.
- **Overhead (`Δt` and tokens):** computed over matched passive query-repetition pairs completed by both Maris and vanilla up to task completion; `±` values show sample SD across matched pairs, while Maris per-check latency (`83.3 ± 6.6 ms`) is the mean and sample SD across the 30 repetition-level time-per-check ratios (0 LLM tokens are used by the MonPoly check itself).
- **Guardrail FNR, FPR, and costs:** Table 3 per-requirement FNR/FPR use pooled turn decisions across 10 repetitions, while overall accuracy and per-check costs report the mean and sample SD across the 10 repetition means.

## Limitations

- **Trace replay vs. full live LLM re-execution:** Because LLM outputs and provider latencies are nondeterministic and the full 11,700-slot campaign used paid/subscription endpoints, `E1` to `E3` deterministically recompute outcomes and aggregate recorded timings from the released traces rather than re-running 11,700 live workflows. Deterministic enforcement correctness (`C4` / `E4`) re-executes live in full without an LLM, and `E5` provides an optional small-scale live LLM check when supplied with user credentials (inside Linux Docker, OptiGuide runs generated code in a resource-limited subprocess without macOS's network-namespace sandbox, so run `E5` inside the container).
- **Paper items outside C1 to C4:** (1) The 3-repetition temperature-sensitivity check (**Figure 9**, Appendix K) was a separate API campaign whose traces are not bundled here; (2) the GDPR coverage analysis (**Table 5**, Appendix D) is qualitative; and (3) the setup-time LLM policy-drafting study (**Table 4**, Appendix C) ships its 20 recorded `GPT-4o` drafts in `policy_generation/` as supplementary material and can be verified offline in Docker with MonPoly and zero LLM calls via `uv run python policy_generation/run_experiment.py --rescore policy_generation/results/results_20260201_203949.json` (reproducing 19/20 monitorable, detecting, and allowing).
- **Evaluation and threat-model scope:** Maris enforces policies over typed actions whereas GuardAgent and ShieldAgent evaluate natural-language turns (with GuardAgent's in-context examples developed on this corpus rather than held out). As stated in §3 and §7 of the paper, Maris guarantees compliance of intercepted typed actions with the supplied MFOTL formulas; it does not prove semantic truthfulness of free-text payloads, policy completeness, or protection against covert/side channels.

## Notes on Reusability

- **Applying Maris to a new multi-agent system:** Wrap agents or tool nodes using `AG2FormalAgent` and `FormalGroupChatManager` (`src/ag2_formal_agent.py`, `src/formal_groupchat.py`), `FormalToolNode` for LangGraph (`src/langgraph_formal.py`, documented in `src/LANGGRAPH.md`), or the A2A protocol wrapper (`src/a2a_formal.py`, documented in `src/A2A.md`). Define your application's typed action schema (`.yaml`), MonPoly predicate signature (`.sig`), and MFOTL policy rules (`policies.yaml`) following the minimal runnable templates in `examples/live.py` (or draft initial schemas and formulas with `src/action_generator.py` and `policy_generation/`).
- **Extending the benchmark and policies:** You can edit or add MFOTL policies under `evaluation/policies/` and test them deterministically without an LLM using `evaluation/stress/synthetic.py`, or evaluate new trace cohorts with the standard-library scorers in `evaluation/scripts/` (writing new outputs to a separate directory so the paper's frozen cohort stays unchanged).
