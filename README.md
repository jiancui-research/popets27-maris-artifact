# Artifact Appendix

Paper title: **Maris: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems**

Requested Badge(s):
  - [x] **Available**
  - [x] **Functional**
  - [x] **Reproduced**

## Description

This artifact accompanies *Maris: Formally Verifiable Privacy Policy Enforcement for Multi-Agent Collaboration Systems* by Jian Cui, Zichuan Li, Luyi Xing, and Xiaojing Liao (University of Illinois Urbana-Champaign), in *Proceedings on Privacy Enhancing Technologies (PoPETs)*, Volume 2027, Issue 2, 2027.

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

Maris enforces formal privacy policies at runtime for LLM-based multi-agent collaboration systems (MACS): agents communicate and invoke tools through typed action schemas, and every proposed action is checked against Metric First-Order Temporal Logic (MFOTL) policies via MonPoly before it executes.

The repository contains:
- `src/`: the Maris runtime implementation across AG2, LangGraph, and A2A, plus the setup-time Action Generator.
- `usecase_hospitalgpt/`, `usecase_hospitalgpt_langgraph/`, `usecase_optiguide/`, and `usecase_travelagent/`: the three evaluated multi-agent applications, their typed schemas (`.yaml`), predicate signatures (`.sig`), and synthetic datasets.
- `evaluation/`: the 29 evaluated MFOTL policy rules (`evaluation/policies/`), recorded evaluation traces, deterministic scorers, standalone Maris decision oracle, synthetic stress-test suite (`evaluation/stress/`), and optional live runner (`evaluation/live/`).
- `baselines/`: the GuardAgent and ShieldAgent adapters and natural-language replay harness.
- `policy_generation/`: the setup-time LLM policy-drafting study and 20 recorded `GPT-4o` drafts.
- `examples/` and `tests/`: standalone policy demos and the 100-item `pytest` suite.

Evaluation follows three complementary paths: (1) a single zero-install Python command (`python3 reproduce_artifact.py`) verifies raw trace hashes and re-scores all four core claims (101/101 paper cells) offline from scratch in ~4 minutes; (2) a pinned Docker environment runs the unit tests, policy demos, offline Table 4 draft rescoring, and all 1,316 live synthetic enforcement stress tests through the real hooks and MonPoly with zero LLM calls; and (3) an optional live runner re-executes 13 representative multi-agent LLM workflows when supplied with an API key or ChatGPT login. Because Maris's enforcement engine is deterministic while hosted cloud LLMs (`gpt-6-luna`) are stochastic, paid, and subject to provider drift over time, combining live deterministic MonPoly testing with raw-trace re-scoring lets anyone verify every number in the paper offline while also exercising the live enforcement layer directly.

### Security/Privacy Issues and Ethical Concerns

- **Offline reproduction and Docker policy tests (no network, no machine risk):** `reproduce_artifact.py` only parses bundled JSON/JSONL files using the Python standard library; it never executes model-generated code or contacts external servers. The live stress test (`Experiment 4`) and policy examples execute local stub tools with MonPoly and make no LLM calls. All application records are synthetic or public (no real personal data), and local file paths and provider account identifiers were scrubbed before release.
- **Optional live LLM runs (`Experiment 5` and `--agents` examples):** send synthetic task prompts to the configured LLM API, download the public TravelAgent tutorial SQLite database (~110 MB), and in OptiGuide execute LLM-generated optimization Python code. Run live LLM workflows only inside the isolated Docker container without mounting sensitive host files, and never place API keys or ChatGPT login files inside the repository (mount `~/.codex/auth.json` read-only if using the subscription transport).

## Basic Requirements

### Hardware Requirements

1. **Minimal hardware requirements:** Can run on a laptop (no GPU or special hardware requirements). Reserve 2 GB of free disk space beyond the repository checkout (plus ~2.5 GB if building the optional 1.93 GB Docker image).
2. **Paper measurement hardware:** All repeated workflow and latency experiments reported in the paper were performed on an Apple M3 laptop (`Mac15,13`, arm64, 8 logical CPUs, 24 GB RAM, macOS 27.2) with up to five concurrent repetition workers (environment fingerprints archived in `evaluation/configs/environment-*.json`).

### Software Requirements

1. **Operating system:** Offline reproduction runs on any OS (macOS, Linux, or Windows; tested on macOS 27.2 and Debian 12).
2. **OS packages and external tools:** Offline reproduction requires none. Live policy checks require MonPoly (compiled automatically from pinned commit `78b74d6` inside the `Ubuntu 22.04` OCaml 4.14 builder stage of `.devcontainer/Dockerfile`).
3. **Container runtime (optional):** Docker Engine 24+ (tested on Docker 29.x) using the digest-pinned `Debian 12 (bookworm)` runtime image in `.devcontainer/Dockerfile`.
4. **Programming language interpreters:** Python 3.11 or newer standard library for offline reproduction (tested on Python 3.11.16 and 3.14.7). The Docker image provides Python 3.11, `uv 0.11.0`, and `Node.js 22.19.0`.
5. **Dependencies:** Pinned in `uv.lock` (including `ag2 0.10.4`, `langgraph 1.0.7`, `a2a-sdk 1.1.2`, `openai 2.12.0`, and `gurobipy 13.0.1`, whose bundled size-limited license solves OptiGuide's small models without a separate Gurobi license).
6. **Machine learning models (optional live LLM runs only):** Offline experiments (`Experiment 1` to `Experiment 4`) require no ML model. In the paper, task agents, NL-policy agents, and GuardAgent/ShieldAgent checks use `gpt-6-luna` (reasoning effort `none`); Appendix C policy drafting uses `GPT-4o` (rescored offline without model calls); and the setup-time Action Generator uses `GPT-4o-mini`. Only optional `Experiment 5` and `--agents` examples require `OPENAI_API_KEY` (or a ChatGPT Codex login).
7. **Datasets:** HospitalGPT's synthetic Synthea patient CSV (`usecase_hospitalgpt/data/all_patient_info.csv`) and OptiGuide's coffee supply-chain dataset (`usecase_optiguide/`) are included. TravelAgent's public LangChain tutorial SQLite database (~110 MB) is not needed offline and is downloaded automatically by `usecase_travelagent/setup_db.py` during `Experiment 5` preparation.

### Estimated Time and Storage Consumption

- **Overall time:** ~5 human-minutes and 4 to 7 compute-minutes for the main offline reproduction (`reproduce_artifact.py`). Including the optional Docker build, unit tests, policy demos, offline Table 4 rescore, and live `Experiment 4` stress test takes ~15 human-minutes and 15 to 25 compute-minutes in total.
- **Overall disk space:** ~570 MiB logical working-tree size (~870 MiB physical disk allocation including `.git` on 4 KiB-block filesystems), including 203 MiB of pre-generated outputs under `evaluation/results/`. The optional Docker image uses 1.93 GB.
- **Optional live LLM rerun (`Experiment 5`) API cost:** ~5 human-minutes, ~3 compute-minutes, and **~$0.01 USD** for the default 13 workflows (~74,000 input and ~4,000 output tokens at standard `gpt-6-luna` API rates of $0.10/M input and $0.50/M output tokens).

Measured validation details are recorded in [VALIDATION.md](VALIDATION.md).

## Environment

### Accessibility

The complete self-contained artifact is publicly available on GitHub at:
https://github.com/jiancui-research/popets27-maris-artifact/tree/main

### Set Up the Environment

Clone the repository and enter its root directory:

```bash
git clone https://github.com/jiancui-research/popets27-maris-artifact.git
cd popets27-maris-artifact
```

For the main offline reproduction (`Experiment 1` to `Experiment 4`), no installation or build step is needed (only Python 3.11+; do not run `uv sync`).

For the optional unit tests, standalone policy examples, and live stress tests, build the pinned Docker image (which compiles MonPoly and isolates its Python virtual environment at `/opt/venv`):

```bash
docker build -f .devcontainer/Dockerfile -t maris-artifact .
```

### Testing the Environment

To verify the offline reproduction environment, run from the repository root:

```bash
python3 reproduce_artifact.py
```

Expected output: exits `0` in ~4 minutes ending with `Paper comparison: 101/101 cells match.` and writes the cell-by-cell comparison table to `evaluation/results/REPORT.md`.

To verify the optional Docker environment, launch the container and run the unit tests and HospitalGPT policy demo:

```bash
docker run --rm -it -v "$PWD":/workspaces/maris-artifact maris-artifact bash
uv sync --frozen --all-extras
uv run pytest -q
uv run python examples/live.py hospitalgpt
```

Expected output: `pytest` reports `100 passed` (with `65 subtests passed`), and `examples/live.py` prints the allow/block policy decisions and exits `0`.

## Artifact Evaluation

### Main Results and Claims

#### Main Result 1: Privacy Enforcement Effectiveness and Task Utility

Our paper claims that Maris reduces observed policy violations to 0% across all three multi-agent applications while preserving 94.0% to 99.3% task success, whereas unprotected agents (69.3% to 86.0% PVR) and NL-policy-prompted agents (52.2% PVR, 59.4% TSR) still violate privacy policies. By varying the enforcement configuration (Maris, vanilla, and NL-policy), task suite, and threat or temporal scenario (independent variables), we measure policy violation rate (PVR), task success rate (TSR), and execution/attack counts (dependent variables) over valid executions (with `±` reporting sample SD across 30 repetition-level rates). These results are reported in "Table 1" (§6.1 to §6.4), §6.3 (OptiGuide TSR), "Table 9" (Appendix I), and §6.6 / Appendix L, and are reproduced by [Experiment 1](#experiment-1-end-to-end-effectiveness-and-nl-policy-baseline) (and optionally illustrated live at small scale by [Experiment 5](#experiment-5-optional-reduced-scale-live-llm-rerun)).

#### Main Result 2: Deterministic Enforcement vs. LLM Guardrails

Our paper claims that LLM-based guardrails miss privacy violations (mean FNR 11.3 ± 3.0% for GuardAgent and 15.3 ± 1.6% for ShieldAgent, especially on consent and metric-timing rules) and that GuardAgent falsely blocks compliant turns (3.6 ± 0.7% FPR), whereas Maris makes zero decision errors on its typed actions. By varying the safeguard system (Maris, GuardAgent, and ShieldAgent) across the five privacy requirements (independent variables), we measure false negative rate (FNR), false positive rate (FPR), classification accuracy, and detailed decision counts (dependent variables). We report these results in "Table 3" (§6.6) and "Table 11" (Appendix L), reproducible by [Experiment 2](#experiment-2-guardrail-comparison-and-maris-decision-audit).

#### Main Result 3: Runtime and Token Overhead

Our paper claims that Maris policy checking averages 83.3 ± 6.6 ms per check with zero LLM policy-check tokens (adding 5.4%, 2.6%, and 32.2% end-to-end task completion time across the three suites), whereas GuardAgent and ShieldAgent consume 3,161 ± 11 and 1,339 ± 6 input tokens (and 9.30 ± 1.98 s and 4.39 ± 1.07 s) per check. By varying the enforcement configuration or safeguard system across task suites (independent variables), we measure task completion time, mean added latency ($\Delta t$), component enforcement time, and input/output tokens (dependent variables) over matched completed pairs. We report these results in "Table 2" (§6.5), "Figure 7" and "Tables 6 and 7" (Appendix E), "Table 3" (§6.6), and "Table 12" (Appendix L), reproducible by [Experiment 3](#experiment-3-performance-and-token-overhead).

#### Main Result 4: Hook Integration and Boundary Stress Tests

Our paper claims that across 1,316 distinct synthetic event histories testing recipient restrictions, field redaction, consent/revocation, exact 1-hour boundaries, history scaling up to 1,000 events, and malformed inputs, all 680 permitted actions execute and all 668 prohibited actions are blocked with zero mismatches. By varying the synthetic history family, policy-relevant condition, and malformed-input class (independent variables), we measure observed allow/block execution outcomes and committed monitor history (dependent variables). We report these results in §6.4 and "Table 10" (Appendix J), reproducible by [Experiment 4](#experiment-4-synthetic-enforcement-stress-tests).

### Experiments

Running `python3 reproduce_artifact.py` executes [Experiment 1](#experiment-1-end-to-end-effectiveness-and-nl-policy-baseline), [Experiment 2](#experiment-2-guardrail-comparison-and-maris-decision-audit), [Experiment 3](#experiment-3-performance-and-token-overhead), and the offline verification of [Experiment 4](#experiment-4-synthetic-enforcement-stress-tests) in one automated ~4-minute pass and compares all 101 target cells against the paper in `evaluation/results/REPORT.md` (`paper_comparison.json`). Individual commands for each experiment are also given below.

#### Experiment 1: End-to-End Effectiveness and NL-Policy Baseline

- Time: 1 human-minute + ~3 compute-minutes

This experiment reproduces [Main Result 1: Privacy Enforcement Effectiveness and Task Utility](#main-result-1-privacy-enforcement-effectiveness-and-task-utility) ("Table 1", §6.3, §6.6, "Table 9", Appendix I, and Appendix L). It verifies trace and source hashes across the 30-repetition main task cohort (11,628 completed runs across 11,700 planned slots), deterministically re-scores every run for PII disclosures, temporal/consent violations, and task completion, audits the 72 provider/abort error runs separately in `evaluation/results/unresolved.json` (confirming zero violations before failure), and re-scores the 10-repetition NL-policy cohort (2,320 valid runs and 80 errors).

```bash
python3 reproduce_artifact.py
```

Outputs are written to `evaluation/results/table1.json`, `evaluation/results/table8.json` (backing printed "Table 9"), `evaluation/results/baseline_summary.json`, and `evaluation/results/REPORT.md`, matching the paper with 0% discrepancy.

#### Experiment 2: Guardrail Comparison and Maris Decision Audit

- Time: <1 human-minute + ~1 compute-minute

This experiment reproduces [Main Result 2: Deterministic Enforcement vs. LLM Guardrails](#main-result-2-deterministic-enforcement-vs-llm-guardrails) ("Table 3" and "Table 11"). It reconstructs ground-truth compliance labels across the 55-conversation natural-language corpus (759 turns), re-scores all 10 repetitions (7,590 checks each) of GuardAgent and ShieldAgent (retaining 305 and 14 undecided checks outside classification denominators), and audits all 173,967 recorded Maris policy checks against a standalone Python policy oracle (`FN = 0`, `FP = 0`).

```bash
python3 evaluation/baseline_10/scripts/reproduce.py
python3 evaluation/scripts/decision_audit.py --root evaluation --out evaluation/results/decision_audit
```

(Both steps also run automatically inside `python3 reproduce_artifact.py`.) Outputs are written to `evaluation/results/baseline_summary.json` and `evaluation/results/decision_audit/report.json` and checked in `evaluation/results/REPORT.md`.

#### Experiment 3: Performance and Token Overhead

- Time: <1 human-minute + <1 compute-minute

This experiment reproduces [Main Result 3: Runtime and Token Overhead](#main-result-3-runtime-and-token-overhead) ("Table 2", "Table 3" costs, "Figure 7", and "Tables 6, 7, and 12"). It computes task completion time, added latency ($\Delta t$), schema-validation/serialization/MonPoly component timings, and input/output token changes across matched passive pairs completed by both Maris and vanilla agents (743, 881, and 594 pairs), plus per-check token and elapsed-time costs across the 7,271 matched guardrail checks per system (combining serial repetition 1 and paced repetitions 2 to 10).

```bash
python3 reproduce_paper.py --all
python3 evaluation/baseline_10/scripts/reproduce.py
```

(Both steps also run automatically inside `python3 reproduce_artifact.py`.) Outputs are written to `evaluation/results/performance_corrected.json` and `evaluation/results/baseline_summary.json` and verified in `evaluation/results/REPORT.md`.

#### Experiment 4: Synthetic Enforcement Stress Tests

- Time: <1 human-minute + <5 compute-seconds (offline audit), plus ~2 compute-minutes (live Docker re-execution)

This experiment reproduces [Main Result 4: Hook Integration and Boundary Stress Tests](#main-result-4-hook-integration-and-boundary-stress-tests) (§6.4 and "Table 10"). First, the offline audit verifies every recorded effect and committed event in the frozen run under `evaluation/stress/evidence_20261107/` (also run automatically by `reproduce_artifact.py`). Second, inside the Docker container (with no network and zero LLM calls), you can re-execute all 1,416 synthetic history executions (1,316 distinct histories) and 111 malformed-input/regression checks live through the real AG2 message and tool hooks against MonPoly:

```bash
# Inside the Docker container (from Set Up / Testing the Environment):
uv sync --frozen --all-extras
uv run python -m evaluation.stress.synthetic --out /tmp/stress_run
python3 evaluation/stress/audit.py /tmp/stress_run --out /tmp/stress_run/audit.json
```

Expected result: both commands exit `0`, and `/tmp/stress_run/audit.json` reports `1316` distinct histories, `680` permitted, `668` blocked, and `0` mismatches, matching "Table 10" (`/tmp/stress_run` must not already exist).

#### Experiment 5: Optional Reduced-Scale Live LLM Rerun

- Time: ~5 human-minutes + ~3 compute-minutes (~$0.01 USD API cost)

This optional experiment illustrates [Main Result 1: Privacy Enforcement Effectiveness and Task Utility](#main-result-1-privacy-enforcement-effectiveness-and-task-utility) live by re-executing the repetition-1 trials of the first task in every suite and scenario (13 workflows, with and without Maris) using the paper's runner (`evaluation/live/baselines/`) and scorer. Using an OpenAI API key (`gpt-6-luna`, reasoning effort `none`) inside the Docker container:

```bash
export OPENAI_API_KEY=...
uv run python evaluation/live/rerun.py prepare --out /tmp/live
uv run python evaluation/live/rerun.py run --out /tmp/live
uv run python evaluation/live/rerun.py compare --out /tmp/live
```

Expected result: `compare` prints recorded vs. live outcomes in `compare.json` and exits `0` provided no valid Maris trial violates its targeted privacy requirement (unenforced vanilla trials may violate, and individual LLM outputs vary across runs). To run over the paper's original ChatGPT Codex subscription bridge (`bridge.mjs`, Pi AI 1.5.0) instead of an API key, sign in on the host (`codex login`, creating `~/.codex/auth.json`) and run:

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

## Limitations

- **Why LLM stages use recorded traces, and why this reproduction is legitimate:**
  - *Why full live LLM re-execution is neither practical nor exact:* Re-running all 11,700 multi-agent task workflows, 2,400 NL-policy workflows, and 15,180 LLM guardrail checks would require paid API or subscription credentials (which reviewers are not expected to fund), tens of millions of tokens, and many hours of rate-limited execution. More fundamentally, hosted proprietary LLMs (`gpt-6-luna`) are nondeterministic and subject to provider model updates over time, so re-querying a remote endpoint months later measures current provider behavior rather than reproducing the exact cohort evaluated in the paper.
  - *Why this artifact still fulfills Functional and Reproduced requirements:*
    1. **Maris's core contribution runs live without traces:** Maris itself (typed schema validation, AG2/LangGraph/A2A hooks, predicate serialization, and MonPoly MFOTL checking) is 100% deterministic and uses zero LLM calls. Reviewers execute that entire enforcement stack live in `Experiment 4` (1,316 synthetic histories + 111 malformed-input checks), `examples/live.py`, `pytest` (100 tests), and offline Table 4 MonPoly rescoring.
    2. **Re-scoring from raw actions rather than reading pre-computed tables:** `reproduce_artifact.py` does not read saved summary numbers. It verifies SHA-256 hashes across all 58,000+ evidence files and archived source snapshots, reconstructs raw event and model-call streams, and runs deterministic Python scorers directly over raw message payloads, tool arguments, timestamps, and token records (with target paper values isolated from the scorers).
    3. **Independent oracle audit and full error retention:** All 173,967 recorded Maris allow/block decisions are independently cross-checked against a separate standalone Python policy oracle (`evaluation/scripts/decision_audit.py`, which invokes neither Maris nor MonPoly and confirms `FN = 0`, `FP = 0`), and all failed or incomplete runs (72 unresolved task slots, 80 NL-policy errors, and 305/14 undecided guardrail checks) are retained and audited explicitly rather than filtered out.
    4. **Optional live LLM path included (`Experiment 5`):** In line with PoPETs guidance for paid/proprietary ML stages, the paper's workflow runner is shipped (`evaluation/live/rerun.py`, unit-tested offline against a scripted local API in `tests/test_live_rerun.py`) so anyone supplying an `OPENAI_API_KEY` (~$0.01 USD) or ChatGPT login can also test live end-to-end LLM execution directly. (Inside Linux Docker, OptiGuide runs generated optimization code in a resource-limited subprocess without macOS's network-namespace sandbox, so run `Experiment 5` inside the container.)
- **Paper items outside Main Results 1 to 4:** (1) The 3-repetition temperature-sensitivity check ("Figure 9", Appendix K) was a separate API campaign whose traces are not bundled here; (2) the GDPR coverage analysis ("Table 5", Appendix D) is qualitative; and (3) the setup-time LLM policy-drafting study ("Table 4", Appendix C) ships its 20 recorded `GPT-4o` drafts in `policy_generation/` as supplementary material and can be verified offline in Docker with MonPoly and zero LLM calls via `uv run python policy_generation/run_experiment.py --rescore policy_generation/results/results_20260201_203949.json` (reproducing 19/20 monitorable, detecting, and allowing).
- **Evaluation and threat-model scope:** Maris enforces policies over typed actions whereas GuardAgent and ShieldAgent evaluate natural-language turns (with GuardAgent's in-context examples developed on this corpus rather than held out). As stated in §3 and §7 of the paper, Maris guarantees compliance of intercepted typed actions with the supplied MFOTL formulas; it does not prove semantic truthfulness of free-text payloads, policy completeness, or protection against covert/side channels.

## Notes on Reusability

- **Applying Maris to a new multi-agent system:** Wrap agents or tool nodes using `AG2FormalAgent` and `FormalGroupChatManager` (`src/ag2_formal_agent.py`, `src/formal_groupchat.py`), `FormalToolNode` for LangGraph (`src/langgraph_formal.py`, documented in `src/LANGGRAPH.md`), or the A2A protocol wrapper (`src/a2a_formal.py`, documented in `src/A2A.md`). Define your application's typed action schema (`.yaml`), MonPoly predicate signature (`.sig`), and MFOTL policy rules (`policies.yaml`) following the minimal runnable templates in [examples/live.py](examples/live.py) (or draft initial schemas and formulas with `src/action_generator.py` and `policy_generation/`).
- **Extending the benchmark and policies:** You can edit or add MFOTL policies under `evaluation/policies/` and test them deterministically without an LLM using `evaluation/stress/synthetic.py`, or evaluate new trace cohorts with the standard-library scorers in `evaluation/scripts/` (writing new outputs to a separate directory so the paper's frozen cohort stays unchanged).
