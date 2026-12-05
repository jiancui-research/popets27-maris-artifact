# Validation

Validated November 14, 2026, on macOS 27.2 (arm64), Python 3.14.7, against paper source commit `46c23e2`.

| Claim | Result |
|---|---|
| Effectiveness | Matches the paper’s PVR and TSR, and execution and attack counts |
| Baseline comparison | Matches FNR, FPR, accuracy and counts |
| Overhead | Matches recorded latency, input/output tokens and variability |
| Enforcement stress tests | Matches all histories, permitted and blocked counts; live re-execution matches |

- Fresh export: **101/101 numerical comparisons passed**, exit 0, **234.5 seconds**. Its outputs are byte-identical to an in-repository run.
- Python ran in isolated mode with site packages disabled and API-key variables removed. No existing virtual environment was used. The November 11 validation additionally denied network access and sibling-repository reads with an OS sandbox; the November 14 run did not repeat that sandbox.
- All 11,628 completed records and 72 excluded partial logs were retained. The partial logs preserve 71 requests with unknown usage. Baseline coverage is 2,400 NL-policy workflows and 15,180 guardrail checks, from repetitions 1–10 only. Guardrail costs combine all ten repetitions (7,271 matched checks per guard).
- The independent typed-action audit checked 173,967 Maris decisions with no mismatches. This is separate from natural-language guardrail classification.
- A deliberately altered trace was rejected with an integrity error, and an altered stress observation failed the stress audit. Deliberately incorrect paper targets returned exit 1 with exactly the altered cells reported. Original evidence and outputs were restored afterward.
- Known local-path, credential and private-provider-identifier pattern scans found no matches in the export. This is a bounded scan, not a proof of absence of all sensitive information.
- On November 14, a fresh Docker build from `.devcontainer/Dockerfile` (arm64) succeeded. In a clean copy of the tracked files inside that container, `uv sync --frozen --all-extras` and `uv run pytest -q` gave 92 passed, 0 skipped, and all three small policy examples passed against MonPoly 78b74d6 without model calls. In the same container with network disabled, the live stress experiment re-executed all 1,416 history executions and 111 regression checks against the current implementation in 92 seconds, with zero model calls; its audit reported 1,316 distinct histories, 680 permitted, 668 blocked and 0 mismatches, identical to the frozen November 7 run and the paper. The optional paid agent workflows were **not tested**, and offline reproduction was not repeated inside the container.
- The reduced-scale live rerun (E5) was tested without paid calls. In the container, `prepare` rebuilt all 13 default trials; the rebuilt travel database matched the paper's database by row content (the container's SQLite writes different file bytes; the host build matched the file hash `e6fa03cf` as well). `run` and `compare` completed for HospitalGPT, TravelAgent and OptiGuide trials against a scripted local Responses API, producing valid, scored runs. Eight unit tests check request conversion, response mapping, token accounting, HTTP errors and returned-model checks; with them, the container's suite gives 100 passed. The subscription option was tested with the rebuilt image (Node.js 22.19.0) and `npm ci` of the vendored lockfile: without a login file, `run` stops with instructions; with a deliberately expired login, the paper's unchanged bridge rejected it before any network request, and the trial was recorded as an invalid run with that error. Real model behavior, cost, API compatibility and a valid subscription login were **not tested**.

The exported input package is approximately 341 MiB before archive compression; generated results require approximately 203 MiB. No offline reproduction blockers remain. No paper edits, new model experiments, uploads, or submissions were made.

Run `python3 reproduce_artifact.py` to produce `evaluation/results/REPORT.md` and detailed JSON. Recorded latency is aggregated, not remeasured. Maris’s zero policy-check tokens describe its MonPoly-only implementation, not zero workflow tokens.
