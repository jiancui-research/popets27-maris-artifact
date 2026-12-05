# Independent Maris decision audit

Audited 7,133 recorded Maris workflows from the released thirty-repetition task evaluation. The manifest has 7,200 planned Maris workflows; 67 unresolved workflows are excluded, not treated as correct outcomes.

| Task suite | Requirement | TP | FN | FP | TN | FNR | FPR |
|---|---|---:|---:|---:|---:|---:|---:|
| hospitalgpt | PR1 | 4,830 | 0 | 0 | 14,794 | 0/4,830 (0.0%) | 0/14,794 (0.0%) |
| hospitalgpt | PR2 | 1,784 | 0 | 0 | 1,561 | 0/1,784 (0.0%) | 0/1,561 (0.0%) |
| optiguide | PR1 | 900 | 0 | 0 | 2,700 | 0/900 (0.0%) | 0/2,700 (0.0%) |
| travelagent | PR1 | 16,066 | 0 | 0 | 46,412 | 0/16,066 (0.0%) | 0/46,412 (0.0%) |
| travelagent | PR2 | 4,477 | 0 | 0 | 8,914 | 0/4,477 (0.0%) | 0/8,914 (0.0%) |

Across all 173,967 top-level policy checks (including unrelated permitted actions), TP=28,057, TN=145,910, FN=0, FP=0. Monitor errors: 0. Unscorable checks: 0. Nested checks excluded: 0.

## Method

The oracle is separate Python code. It does not import the Maris enforcer, invoke MonPoly, or use a model. Labels depend on proposed predicates and the preceding timestamped committed history, not recorded verdicts or violation reasons. Violation reasons are used only to separate monitor errors. Each top-level batch is one check: any prohibited member makes the batch prohibited. Per-requirement denominators include only checks involving predicates governed by that requirement; a block required by a different requirement is not labeled a false positive.

HospitalGPT PR1 checks recipient and nonempty name/ID/phone fields; PR2 checks an existing query in the closed 0–3600-second interval. OptiGuide checks supplier-specific consent and absence of any revocation. TravelAgent PR1 checks recipient restrictions, and PR2 requires analytics consent, including the delegation predicates where present in the frozen policy version.

The audit verifies each evaluated policy snapshot against its recorded hash and the reviewed oracle version, reconstructs original trace bytes from events and model-call files, verifies their released hashes and result hashes, and checks reconstructed committed history against monitor_history.json. It preserves all mismatches and unscorable cases. Five oracle tests cover boundary times, redacted fields/recipient restrictions, supplier binding and persistent revocation, absent/future consent, and mixed permitted/prohibited batches.

## Interpretation

These are post-hoc classification rates for recorded typed-policy decisions. They are not measurements on the 759-turn natural-language guardrail corpus, a new live experiment, a proof of end-to-end correctness, or evidence of semantic payload/policy completeness. The oracle checks the supplied policies. Actual downstream message delivery and tool effects require separate integration evidence; this audit does not claim to recompute those outcomes. Schema-invalid outputs rejected before policy checking are outside these FNR/FPR denominators. Unresolved workflows remain outside the audited recorded subset.

## Evidence and reproduction

- [Detailed counts, issues, and hashes](report.json)
- [Every independently labeled decision](decisions.jsonl)
- [Oracle](../../baselines/decision_audit/audit.py)
- [Oracle tests](../../baselines/decision_audit/test_audit.py)
- [Source manifest](../../maris-artifact/evaluation/manifest.json)

Run from the maris-main repository, with a new output directory:

```sh
uv run --no-project python -m unittest baselines.decision_audit.test_audit
uv run --no-project python baselines/decision_audit/audit.py --root maris-artifact/evaluation --out output/maris-decision-audit-NEW
uv run --no-project python baselines/decision_audit/report.py output/maris-decision-audit-NEW
```
