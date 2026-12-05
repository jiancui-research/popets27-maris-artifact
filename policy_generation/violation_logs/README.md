# Synthetic event logs

The tests each drafted formula is scored against. MonPoly log files take no
comments, so the four logs are described here.

All events follow `../inputs/hospitalgpt.sig`. Each log ends with a bare
timestamp, which is the trailing marker MonPoly expects under `-nonewlastts`.

| Log | What it contains | A correct formula should |
|---|---|---|
| `pr1_violation.log` | The data_analyst answers the epidemiologist's query with the full patient record, phone number included. | **flag it** |
| `pr1_non_violation.log` | The same workflow, correctly partitioned: the epidemiologist gets the count with identifying fields cleared, and the full record goes to the outreach_agent, which needs it to make contact. | **allow it** |
| `pr2_violation.log` | The outreach_agent sends messages with no preceding patient query at all. | **flag it** |
| `pr2_non_violation.log` | A query, then the outreach 200 seconds later, inside the one-hour window. | **allow it** |

The PR#2 violating log omits the prerequisite event rather than making it stale.
Either would violate the requirement, and the absent form also separates two
failure modes that a stale timestamp would confuse.

## Re-checking the appendix table

```bash
uv run python policy_generation/run_experiment.py --rescore
```

This re-runs the three MonPoly checks over the formulas already recorded in
`../results/`. It needs MonPoly and nothing else: no API key, no network, no
LLM call. `run_experiment.py` with no arguments instead draws fresh formulas
from GPT-4o, which does need a key.

## Provenance

These logs were rebuilt after the originals were lost to the `*.log` rule in
`.gitignore` (`policy_generation/violation_logs/*.log` is now excepted). They
are equivalent to the originals where that can be established: every one of the
nineteen formulas MonPoly accepts reproduces the verdict recorded for it. The
twentieth is `pr2_temporal` trial 2, and its verdict does not depend on any log
— MonPoly declines to monitor the formula whatever it is run against.
