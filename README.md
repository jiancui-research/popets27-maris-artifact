# Maris artifact

Maris checks every typed agent action against MFOTL privacy policies (via MonPoly) before it executes. This repository contains the implementation, three applications, and the evidence for the paper's results.

## Reproduce the paper's results

```bash
python3 reproduce_artifact.py
```

Python 3.11+, standard library only: no API key, network, or installation. It takes about 5 minutes and 2 GB of disk. It exits nonzero on any mismatch. Results: `evaluation/results/REPORT.md`.

| Claim | Paper | Evidence |
|---|---|---|
| C1 Effectiveness | Table 1, §6.3, §6.6, Table 9 | 11,628 recorded agent runs + 2,400 NL-policy runs |
| C2 Baseline comparison | Table 3, Table 11 | 759 turns × 10 repetitions + 173,967 Maris decisions |
| C3 Overhead | Table 2, Fig. 7, Tables 6, 7, 12 | Recorded timings and usage |
| C4 Stress tests | Table 10 | 1,316 synthetic histories (frozen + live re-executable) |

## Optional

- **Docker environment** (MonPoly, unit tests, live stress test): `docker build -f .devcontainer/Dockerfile -t maris-artifact .`
- **Small live rerun** of released agent trials, with an OpenAI API key or a ChatGPT subscription: `evaluation/live/rerun.py`
- **Policy examples** without model calls: [examples/](examples/README.md)

Commands, expected outputs, and limitations: [ARTIFACT-APPENDIX.md](ARTIFACT-APPENDIX.md). Measured validation: [VALIDATION.md](VALIDATION.md).

## Layout

`src/` enforcement implementation · `usecase_*/` applications · `evaluation/` policies, traces, and scripts
