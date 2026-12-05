# Validation

Validated against the accepted PoPETs 2027.2 camera-ready paper (numerical tables originally frozen from paper source commit `46c23e2`; verified identical to the camera-ready PDF on macOS 27.2 arm64, Python 3.14.7, and inside the Docker Python 3.11.16 container).

| Claim | Result |
|---|---|
| Effectiveness (Table 1, §6.3, §6.6, Table 9) | Matches the paper’s PVR and TSR, and execution and attack counts |
| Baseline comparison (Table 3, Table 11) | Matches FNR, FPR, accuracy, and counts |
| Overhead (Table 2, Figure 7, Tables 6, 7, and 12) | Matches recorded latency, input/output tokens, and variability |
| Enforcement stress tests (Table 10) | Matches all histories, permitted and blocked counts; live re-execution matches |

- Fresh export: **101/101 numerical comparisons passed**, exit 0, **~231 to 245 seconds**. Regenerated outputs under `evaluation/results/` are byte-identical to an in-repository run.
- Python ran in isolated mode (`-I -S`) with site packages disabled and API-key variables removed. No existing virtual environment or network access is needed.
- All 11,628 completed records and 72 excluded partial logs were retained. The partial logs preserve 71 requests with unknown usage. Baseline coverage is 2,400 NL-policy workflows and 15,180 guardrail checks, from repetitions 1 to 10 only. Guardrail costs combine all ten repetitions (7,271 matched checks per guard).
- The independent typed-action audit checked 173,967 Maris decisions with no mismatches (`FN = FP = 0`). This is separate from natural-language guardrail classification.
- A deliberately altered trace was rejected with an integrity error, and an altered stress observation or mutated MFOTL time window failed the stress audit. Deliberately incorrect paper targets returned exit 1 with exactly the altered cells reported. Original evidence and outputs were restored afterward.
- Known local-path, credential, and private-provider-identifier pattern scans found no matches across all tracked files (including decompressed `.gz` streams). This is a bounded scan, not a proof of absence of all sensitive information.
- A fresh Docker build from `.devcontainer/Dockerfile` (arm64, 1.93 GB image) succeeded. Inside that container (`UV_PROJECT_ENVIRONMENT=/opt/venv`), `uv sync --frozen --all-extras` and `uv run pytest -q` gave **`100 passed`** (`65 subtests passed`, 0 skipped), all three small policy examples (`examples/live.py {hospitalgpt,optiguide,travelagent}`) passed against MonPoly `78b74d6` without model calls, and `uv run python policy_generation/run_experiment.py --rescore policy_generation/results/results_20260201_203949.json` reproduced Table 4 (19/20) offline. In the same container with network disabled, the live stress experiment re-executed all 1,416 history executions and 111 regression checks against the current implementation in ~100 seconds with zero model calls; its audit reported 1,316 distinct histories, 680 permitted, 668 blocked, and 0 mismatches, matching the frozen November 7 run and Table 10.
- The reduced-scale live rerun (E5) was tested without paid calls. In the container, `prepare` rebuilt all 13 default trials; the rebuilt travel database matched the paper's database by row content (the container's SQLite writes different file bytes; the host build matched the file hash `e6fa03cf` as well). `run` and `compare` completed for HospitalGPT, TravelAgent, and OptiGuide trials against a scripted local Responses API, producing valid, scored runs. Eight unit tests (`tests/test_live_rerun.py`, included in the 100 passing tests) check request conversion, response mapping, token accounting, HTTP errors, and returned-model checks. The subscription option was tested with Node.js 22.19.0 and `npm ci` of the vendored lockfile: without a login file, `run` stops with instructions; with a deliberately expired login, the paper's unchanged bridge rejected it before any network request, and the trial was recorded as an invalid run with that error. Real paid model behavior and a live subscription login were **not tested** during artifact packaging.

The repository inputs occupy approximately 364 MiB uncompressed on disk, and pre-generated outputs under `evaluation/results/` occupy approximately 203 MiB (~567 MiB total).

Run `python3 reproduce_artifact.py` to produce `evaluation/results/REPORT.md` and detailed JSON. Recorded latency is aggregated, not remeasured. Maris’s zero policy-check tokens describe its MonPoly-only implementation, not zero workflow tokens.
